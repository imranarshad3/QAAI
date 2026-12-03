"""Run lifecycle: queue, execute, persist evidence, cancel.

One worker task drains an in-process queue, so a local machine never has two
browsers fighting for the CPU. Each job owns its own DB session; the API only
enqueues and reads.

shortcut: an asyncio queue, not Redis/Celery. Durable queueing is Phase 8;
a run that is interrupted by a process restart is marked `error` on next start,
not resumed.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from app.audit import record
from app.browser.executor import BrowserSession, RunCancelled, StepOutcome
from app.browser.explorer import explore
from app.browser.scope import BrowserScope
from app.browser.visual import classify, compare_images
from app.config import get_settings
from app.db import session_scope
from app.enums import (
    ArtifactType,
    ExplorationStatus,
    ResultStatus,
    RunStatus,
    StepStatus,
    VerificationStatus,
    VisualResult,
)
from app.models import (
    Artifact,
    Environment,
    Exploration,
    StepResult,
    TestCase,
    TestResult,
    TestRun,
    TestSuiteCase,
    VerificationRun,
    VisualBaseline,
    VisualComparison,
)
from app.redaction import redact
from app.services.artifact_store import save_artifact

log = logging.getLogger("verity.runner")

# Step statuses that make the whole case fail.
FAILING_STEPS = {StepStatus.failed}
# Step statuses that stop the case without blaming the application.
HALTING_STEPS = {StepStatus.blocked, StepStatus.needs_approval}


# --- progress events (consumed by the SSE endpoint) ----------------------

@dataclass(slots=True)
class RunEvent:
    run_id: str
    event: str
    data: dict[str, Any]


class EventBus:
    """Last-N events per run plus live subscribers.

    A late subscriber still gets the backlog, so a page opened mid-run is not
    blank; the buffer is bounded so a long run cannot grow without limit.
    """

    def __init__(self, backlog: int = 200):
        self._backlog = backlog
        self._history: dict[str, deque[RunEvent]] = defaultdict(
            lambda: deque(maxlen=self._backlog)
        )
        self._subs: dict[str, list[asyncio.Queue[RunEvent]]] = defaultdict(list)

    def publish(self, run_id: str, event: str, data: dict[str, Any]) -> None:
        evt = RunEvent(run_id=run_id, event=event, data=redact(data))
        self._history[run_id].append(evt)
        for queue in list(self._subs.get(run_id, [])):
            try:
                queue.put_nowait(evt)
            except asyncio.QueueFull:
                pass  # a slow reader loses detail, never blocks the run

    def subscribe(self, run_id: str) -> tuple[asyncio.Queue[RunEvent], list[RunEvent]]:
        queue: asyncio.Queue[RunEvent] = asyncio.Queue(maxsize=500)
        self._subs[run_id].append(queue)
        return queue, list(self._history.get(run_id, []))

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[RunEvent]) -> None:
        subs = self._subs.get(run_id, [])
        if queue in subs:
            subs.remove(queue)
        if not subs:
            self._subs.pop(run_id, None)

    def forget(self, run_id: str) -> None:
        self._history.pop(run_id, None)


BUS = EventBus()


# --- queue ---------------------------------------------------------------

@dataclass(slots=True)
class Job:
    kind: str          # "run" | "exploration" | "verification"
    id: str
    project_id: str


class Worker:
    """Serial executor for browser jobs."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[Job] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._current: Job | None = None
        self._loop_ref: asyncio.AbstractEventLoop | None = None

    def start(self) -> None:
        """Called on the event loop, at app start and after a restart."""
        self._loop_ref = asyncio.get_running_loop()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="verity-browser-worker")

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None

    def enqueue(self, job: Job) -> int:
        """Safe from any thread: sync FastAPI dependencies run in a threadpool,
        where asyncio.Queue wake-ups and create_task would never reach the loop."""
        loop = self._loop_ref
        if loop is None or loop.is_closed():
            raise RuntimeError("The browser worker is not running; cannot queue a job.")
        try:
            on_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            self._queue.put_nowait(job)
            self.start()
        else:
            loop.call_soon_threadsafe(self._accept, job)
        return self._queue.qsize() + 1

    def _accept(self, job: Job) -> None:
        self._queue.put_nowait(job)
        self.start()

    def status(self) -> dict[str, Any]:
        return {
            "queued": self._queue.qsize(),
            "running": self._current.id if self._current else None,
            "worker_alive": bool(self._task and not self._task.done()),
        }

    async def _loop(self) -> None:
        while True:
            job = await self._queue.get()
            self._current = job
            try:
                if job.kind == "run":
                    await execute_run(job.id)
                elif job.kind == "verification":
                    await execute_verification(job.id)
                else:
                    await execute_exploration(job.id)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad job must not kill the worker
                log.exception("job %s/%s failed outside its own handler", job.kind, job.id)
            finally:
                self._current = None
                self._queue.task_done()


WORKER = Worker()


# --- restart recovery ----------------------------------------------------

#: What a restart can strand, and the terminal status each row gets instead.
#: (model, message field, statuses that mean "mid-flight", status to write)
_STRANDED: tuple[tuple[Any, str, tuple[Any, ...], Any], ...] = (
    (TestRun, "error_summary", (RunStatus.queued, RunStatus.running), RunStatus.error),
    (TestResult, "error_summary",
     (ResultStatus.queued, ResultStatus.running), ResultStatus.cancelled),
    (Exploration, "error_summary",
     (ExplorationStatus.queued, ExplorationStatus.running), ExplorationStatus.failed),
    (VerificationRun, "summary",
     (VerificationStatus.running,), VerificationStatus.inconclusive),
)


def reap_abandoned_jobs() -> dict[str, int]:
    """Close out whatever a previous process left mid-flight.

    The queue is in memory and the browser that owned the job is gone, so
    nothing here can be resumed. Without this, a restart leaves rows at
    `queued` or `running` forever and the UI shows work that will never move.
    """
    note = ("The server stopped while this was in progress. The job queue is "
            "held in memory, so it could not be resumed. Start it again.")
    now = datetime.now().astimezone()
    reaped: dict[str, int] = {}
    with session_scope() as session:
        for model, message_field, stranded, final in _STRANDED:
            rows = list(session.exec(
                select(model).where(model.status.in_(stranded))  # type: ignore[attr-defined]
            ).all())
            for row in rows:
                row.status = final
                # Keep a real failure reason if the job managed to write one.
                if not getattr(row, message_field, ""):
                    setattr(row, message_field, note)
                if getattr(row, "completed_at", None) is None:
                    row.completed_at = now
                session.add(row)
            if rows:
                reaped[model.__name__] = len(rows)
    if reaped:
        log.warning("marked abandoned jobs from a previous process: %s", reaped)
    return reaped


# --- helpers -------------------------------------------------------------

def _artifacts_dir(project_id: str, kind: str, ident: str) -> Path:
    base = get_settings().data_dir / "artifacts" / project_id / kind / ident
    base.mkdir(parents=True, exist_ok=True)
    return base


def _scope_for(run_or_exploration: Any, env: Environment) -> BrowserScope:
    """Use the approved snapshot if one was frozen; otherwise the environment."""
    snapshot = run_or_exploration.scope_snapshot or {}
    if snapshot:
        return BrowserScope.from_snapshot(snapshot)
    settings = get_settings()
    return BrowserScope.from_environment(
        env.base_url, env.allowed_hosts,
        max_pages=settings.max_pages, max_depth=settings.max_depth,
        timeout_s=settings.run_timeout_s,
    )


def _cancel_checker(kind: str, ident: str) -> Any:
    """Poll the DB flag so a cancel from the API reaches a running job."""
    table = TestRun if kind == "run" else Exploration

    def check() -> bool:
        with session_scope() as session:
            row = session.get(table, ident)
            return bool(row and row.cancel_requested)

    return check


def _cases_for_run(session: Session, run: TestRun, case_ids: list[str]) -> list[TestCase]:
    if case_ids:
        rows = session.exec(
            select(TestCase).where(TestCase.id.in_(case_ids),  # type: ignore[attr-defined]
                                   TestCase.project_id == run.project_id)
        ).all()
        order = {cid: i for i, cid in enumerate(case_ids)}
        return sorted(rows, key=lambda c: order.get(c.id, 0))
    if run.suite_id:
        links = session.exec(
            select(TestSuiteCase).where(TestSuiteCase.suite_id == run.suite_id)
            .order_by(TestSuiteCase.sort_order)  # type: ignore[arg-type]
        ).all()
        rows = {c.id: c for c in session.exec(
            select(TestCase).where(
                TestCase.id.in_([x.test_case_id for x in links])  # type: ignore[attr-defined]
            )
        ).all()}
        return [rows[x.test_case_id] for x in links if x.test_case_id in rows]
    return []


def _case_snapshot(case: TestCase) -> dict[str, Any]:
    return {
        "title": case.title, "test_type": str(case.test_type),
        "priority": str(case.priority), "preconditions": case.preconditions,
        "steps": case.steps, "expected_results": case.expected_results,
        "tags": case.tags, "version": case.version,
    }


# --- test run execution --------------------------------------------------

def enqueue_run(run_id: str, project_id: str) -> int:
    return WORKER.enqueue(Job(kind="run", id=run_id, project_id=project_id))


def enqueue_exploration(exploration_id: str, project_id: str) -> int:
    return WORKER.enqueue(Job(kind="exploration", id=exploration_id, project_id=project_id))


def enqueue_verification(verification_id: str, project_id: str) -> int:
    return WORKER.enqueue(Job(kind="verification", id=verification_id,
                              project_id=project_id))


async def execute_verification(verification_id: str) -> None:
    """Run the planned tests, then write the verdict by comparing with the original.

    The run is executed inline rather than enqueued so the verdict is written in
    the same job: a verification is never left half-finished in the queue.
    """
    from app.models import VerificationRun
    from app.services import verification as verification_service

    with session_scope() as session:
        verification = session.get(VerificationRun, verification_id)
        if verification is None or verification.test_run_id is None:
            return
        run_id = verification.test_run_id

    await execute_run(run_id)

    with session_scope() as session:
        verification = session.get(VerificationRun, verification_id)
        if verification is None:
            return
        verification_service.finalize(session, verification)
        status = str(verification.status)
        summary = verification.summary
    BUS.publish(run_id, "verification_completed",
                {"verification_id": verification_id, "status": status,
                 "summary": summary})


async def execute_run(run_id: str) -> None:
    """Execute every automated case in a run, persisting evidence as it goes."""
    settings = get_settings()
    with session_scope() as session:
        run = session.get(TestRun, run_id)
        if run is None or run.status is not RunStatus.queued:
            return
        env = session.get(Environment, run.environment_id)
        if env is None or not env.is_authorized or not env.active:
            run.status = RunStatus.blocked
            run.error_summary = (
                "The environment is not authorized for browser testing, "
                "or is inactive. Confirm authorization before running."
            )
            run.completed_at = datetime.now().astimezone()
            session.add(run)
            BUS.publish(run_id, "run_blocked", {"reason": run.error_summary})
            return

        case_ids = list((run.scope_snapshot or {}).get("case_ids") or [])
        cases = _cases_for_run(session, run, case_ids)
        # The loop below outlives this session, and commit() would expire these
        # rows; detach them while their columns are still loaded.
        for case in cases:
            session.expunge(case)
        scope = _scope_for(run, env)
        run.status = RunStatus.running
        run.started_at = datetime.now().astimezone()
        session.add(run)
        project_id = run.project_id
        browser = run.browser or settings.browser_engine
        viewport = run.viewport

    if not cases:
        with session_scope() as session:
            run = session.get(TestRun, run_id)
            if run:
                run.status = RunStatus.blocked
                run.error_summary = "No test cases were selected for this run."
                run.completed_at = datetime.now().astimezone()
                session.add(run)
        BUS.publish(run_id, "run_blocked", {"reason": "No test cases selected."})
        return

    BUS.publish(run_id, "run_started", {"cases": len(cases), "browser": browser})
    artifacts = _artifacts_dir(project_id, "runs", run_id)
    cancel = _cancel_checker("run", run_id)
    tallies: dict[str, int] = defaultdict(int)
    final = RunStatus.passed
    error_summary = ""

    try:
        async with BrowserSession(
            scope, artifacts_dir=artifacts, engine=browser,
            headless=settings.browser_headless, viewport=viewport,
            nav_timeout_ms=settings.nav_timeout_ms,
            action_timeout_ms=settings.action_timeout_ms, cancel_check=cancel,
        ) as browser_session:
            with session_scope() as session:
                run = session.get(TestRun, run_id)
                if run:
                    run.browser_version = browser_session.browser_version
                    session.add(run)

            for position, case in enumerate(cases, start=1):
                if cancel():
                    final = RunStatus.cancelled
                    break
                status = await _run_case(
                    browser_session, run_id=run_id, project_id=project_id,
                    case=case, position=position, total=len(cases),
                    artifacts=artifacts,
                )
                tallies[str(status)] += 1
                if status is ResultStatus.failed:
                    final = RunStatus.failed
                elif status is ResultStatus.blocked and final is RunStatus.passed:
                    final = RunStatus.blocked
                elif status is ResultStatus.cancelled:
                    final = RunStatus.cancelled
                    break

            # Console and network evidence belongs to the run as a whole.
            _persist_run_logs(project_id, run_id, artifacts, browser_session)
    except RunCancelled:
        final = RunStatus.cancelled
    except Exception as exc:  # noqa: BLE001 - record, never crash the worker
        log.exception("run %s errored", run_id)
        final = RunStatus.error
        error_summary = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"

    with session_scope() as session:
        run = session.get(TestRun, run_id)
        if run:
            run.status = final
            run.error_summary = error_summary
            run.completed_at = datetime.now().astimezone()
            session.add(run)
            record(session, "run.completed", project_id=project_id,
                   resource_type="test_run", resource_id=run_id,
                   metadata={"status": str(final), "tallies": dict(tallies)})
    BUS.publish(run_id, "run_completed", {"status": str(final), "tallies": dict(tallies)})


async def _run_case(browser_session: BrowserSession, *, run_id: str, project_id: str,
                    case: TestCase, position: int, total: int,
                    artifacts: Path) -> ResultStatus:
    """Execute one case's steps and write its result rows."""
    with session_scope() as session:
        result = TestResult(
            project_id=project_id, run_id=run_id, test_case_id=case.id,
            case_version=case.version, case_snapshot=_case_snapshot(case),
            status=ResultStatus.running, started_at=datetime.now().astimezone(),
        )
        session.add(result)
        session.flush()
        result_id = result.id

    BUS.publish(run_id, "case_started", {
        "result_id": result_id, "case_id": case.id, "title": case.title,
        "position": position, "total": total,
    })

    steps: list[dict[str, Any]] = list(case.steps or [])
    outcomes: list[StepOutcome] = []
    status = ResultStatus.passed
    summary = ""
    started = datetime.now().astimezone()

    # Always begin from the approved base URL so a previous case cannot leak state.
    try:
        await browser_session.navigate(browser_session.scope.base_url)
    except RunCancelled:
        status = ResultStatus.cancelled
        summary = "Cancelled before the first step."
    except Exception as exc:  # noqa: BLE001
        status = ResultStatus.blocked
        summary = f"Could not open the base URL: {str(exc).splitlines()[0][:300]}"

    if status is ResultStatus.passed:
        for index, step in enumerate(steps):
            try:
                outcome = await browser_session.run_step(
                    index, step, test_data=case.test_data or {},
                    artifact_prefix=f"{result_id[:8]}-s{index}",
                )
            except RunCancelled:
                status = ResultStatus.cancelled
                summary = f"Cancelled at step {index + 1}."
                break
            outcomes.append(outcome)
            BUS.publish(run_id, "step_finished", {
                "result_id": result_id, "index": index, "action": outcome.action,
                "status": str(outcome.status), "actual": outcome.actual[:300],
            })

            if outcome.action == "visual_check" and outcome.screenshot:
                await _compare_visual(
                    project_id=project_id, run_id=run_id, result_id=result_id,
                    route=str(step.get("target") or outcome.url_at_step),
                    shot=outcome.screenshot, browser_session=browser_session,
                )

            if outcome.status in FAILING_STEPS:
                status = ResultStatus.failed
                summary = f"Step {index + 1} ({outcome.action}) failed: {outcome.actual}"
                break
            if outcome.status in HALTING_STEPS:
                status = ResultStatus.blocked
                summary = f"Step {index + 1} ({outcome.action}) stopped the case: {outcome.actual}"
                break

    with session_scope() as session:
        result = session.get(TestResult, result_id)
        if result is None:
            return status
        for outcome in outcomes:
            session.add(StepResult(
                test_result_id=result_id, step_index=outcome.index,
                action=outcome.action, target=outcome.target,
                expected=outcome.expected, actual=outcome.actual[:4000],
                status=outcome.status, duration_ms=outcome.duration_ms,
                url_at_step=outcome.url_at_step,
            ))
            if outcome.screenshot and outcome.screenshot.exists():
                save_artifact(
                    session, outcome.screenshot, project_id=project_id,
                    artifact_type=ArtifactType.screenshot, run_id=run_id,
                    test_result_id=result_id,
                    label=f"step {outcome.index + 1} {outcome.action}",
                    meta={"step_index": outcome.index, "status": str(outcome.status)},
                )
        completed = datetime.now().astimezone()
        result.status = status
        result.error_summary = summary[:2000] if status is not ResultStatus.passed else ""
        result.actual_result = (
            summary or f"All {len(outcomes)} steps passed."
        )[:4000]
        result.duration_ms = int((completed - started).total_seconds() * 1000)
        result.completed_at = completed
        session.add(result)

    BUS.publish(run_id, "case_finished", {
        "result_id": result_id, "case_id": case.id,
        "status": str(status), "steps": len(outcomes),
    })
    return status


def _persist_run_logs(project_id: str, run_id: str, artifacts: Path,
                      browser_session: BrowserSession) -> None:
    """Write console and network evidence as artifacts (already redacted)."""
    import json

    evidence = browser_session.evidence
    pairs = [
        (ArtifactType.console_log, "console.json",
         {"console_errors": evidence.console_errors, "page_errors": evidence.page_errors}),
        (ArtifactType.network_log, "network.json",
         {"failed_requests": evidence.failed_requests,
          "blocked_navigations": evidence.blocked_navigations}),
    ]
    with session_scope() as session:
        for artifact_type, filename, payload in pairs:
            if not any(payload.values()):
                continue
            path = artifacts / filename
            path.write_text(json.dumps(payload, indent=2))
            artifact = save_artifact(
                session, path, project_id=project_id, artifact_type=artifact_type,
                run_id=run_id, label=filename,
            )
            artifact.content_type = "application/json"
            session.add(artifact)


# --- visual comparison ---------------------------------------------------

async def _compare_visual(*, project_id: str, run_id: str, result_id: str, route: str,
                          shot: Path, browser_session: BrowserSession) -> None:
    """Compare a capture against the current approved baseline, if there is one.

    Never writes or promotes a baseline: approval is a human action
    (VISUAL_REGRESSION.md).
    """
    settings = get_settings()
    with session_scope() as session:
        run = session.get(TestRun, run_id)
        if run is None:
            return
        baseline = session.exec(
            select(VisualBaseline).where(
                VisualBaseline.project_id == project_id,
                VisualBaseline.environment_id == run.environment_id,
                VisualBaseline.route == route,
                VisualBaseline.browser == run.browser,
                VisualBaseline.viewport == run.viewport,
                VisualBaseline.is_current == True,  # noqa: E712 - SQL comparison
                VisualBaseline.is_approved == True,  # noqa: E712
            )
        ).first()

        current = save_artifact(
            session, shot, project_id=project_id, artifact_type=ArtifactType.screenshot,
            run_id=run_id, test_result_id=result_id, label=f"visual {route}",
            meta={"route": route},
        )

        if baseline is None:
            session.add(VisualComparison(
                project_id=project_id, run_id=run_id, route=route,
                result=VisualResult.baseline_missing, current_artifact_id=current.id,
                threshold=settings.visual_diff_threshold,
                recommendation="No approved baseline for this route yet. "
                               "A human must review this capture and approve it.",
            ))
            BUS.publish(run_id, "visual_compared", {
                "route": route, "result": str(VisualResult.baseline_missing),
            })
            return

        baseline_artifact = session.get(Artifact, baseline.artifact_id)
        baseline_path = _resolve_artifact_path(baseline_artifact)
        if baseline_path is None or not baseline_path.exists():
            session.add(VisualComparison(
                project_id=project_id, run_id=run_id, baseline_id=baseline.id,
                route=route, result=VisualResult.blocked,
                current_artifact_id=current.id, threshold=baseline.diff_threshold,
                recommendation="The approved baseline image is missing from storage.",
            ))
            return

        threshold = baseline.diff_threshold or settings.visual_diff_threshold
        try:
            comparison, outputs = compare_images(
                baseline_path, shot, masked_regions=baseline.masked_regions,
                output_dir=shot.parent, artifact_stem=f"{result_id[:8]}-{route[:30] or 'route'}",
            )
        except Exception as exc:  # noqa: BLE001 - a bad image is not a test failure
            log.warning("visual comparison failed for %s: %s", route, type(exc).__name__)
            session.add(VisualComparison(
                project_id=project_id, run_id=run_id, baseline_id=baseline.id,
                route=route, result=VisualResult.blocked, current_artifact_id=current.id,
                threshold=threshold,
                recommendation=f"Comparison could not run ({type(exc).__name__}).",
            ))
            return

        ids: dict[str, str] = {}
        type_map = {
            "diff": ArtifactType.diff, "side_by_side": ArtifactType.side_by_side,
            "overlay": ArtifactType.overlay,
        }
        for key, path in outputs.items():
            artifact = save_artifact(
                session, path, project_id=project_id,
                artifact_type=type_map.get(key, ArtifactType.diff), run_id=run_id,
                test_result_id=result_id, label=f"{key} {route}", meta={"route": route},
            )
            ids[key] = artifact.id

        verdict = classify(comparison.diff_percentage, threshold,
                           size_mismatch=comparison.size_mismatch)
        session.add(VisualComparison(
            project_id=project_id, run_id=run_id, baseline_id=baseline.id, route=route,
            result=VisualResult(verdict), diff_percentage=comparison.diff_percentage,
            diff_pixels=comparison.diff_pixels, threshold=threshold,
            current_artifact_id=current.id, diff_artifact_id=ids.get("diff"),
            side_by_side_artifact_id=ids.get("side_by_side"),
            overlay_artifact_id=ids.get("overlay"),
            affected_regions=comparison.affected_regions,
            meta={"notes": comparison.notes, "baseline_version": baseline.version,
                  "browser_version": browser_session.browser_version},
        ))
        BUS.publish(run_id, "visual_compared", {
            "route": route, "result": verdict,
            "diff_percentage": comparison.diff_percentage,
        })


def _resolve_artifact_path(artifact: Artifact | None) -> Path | None:
    if artifact is None or not artifact.storage_path:
        return None
    path = Path(artifact.storage_path)
    return path if path.is_absolute() else get_settings().data_dir / path


# --- exploration execution -----------------------------------------------

async def execute_exploration(exploration_id: str) -> None:
    settings = get_settings()
    with session_scope() as session:
        exploration = session.get(Exploration, exploration_id)
        if exploration is None or exploration.status is not ExplorationStatus.queued:
            return
        env = session.get(Environment, exploration.environment_id)
        if env is None or not env.is_authorized or not env.active:
            exploration.status = ExplorationStatus.failed
            exploration.error_summary = (
                "The environment is not authorized for browser exploration, or is inactive."
            )
            exploration.completed_at = datetime.now().astimezone()
            session.add(exploration)
            return
        scope = _scope_for(exploration, env)
        exploration.status = ExplorationStatus.running
        exploration.started_at = datetime.now().astimezone()
        session.add(exploration)
        project_id = exploration.project_id
        start_urls = list((exploration.scope_snapshot or {}).get("start_urls") or [])

    artifacts = _artifacts_dir(project_id, "explorations", exploration_id)
    BUS.publish(exploration_id, "exploration_started", {"base_url": scope.base_url})

    def progress(record_: Any, index: int) -> None:
        BUS.publish(exploration_id, "page_visited", {
            "index": index, "url": record_.url, "title": record_.title,
            "status": record_.status, "depth": record_.depth,
        })

    try:
        output = await explore(
            scope, artifacts_dir=artifacts, start_urls=start_urls or None,
            engine=settings.browser_engine, headless=settings.browser_headless,
            nav_timeout_ms=settings.nav_timeout_ms,
            action_timeout_ms=settings.action_timeout_ms,
            cancel_check=_cancel_checker("exploration", exploration_id),
            on_page=progress,
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("exploration %s errored", exploration_id)
        with session_scope() as session:
            exploration = session.get(Exploration, exploration_id)
            if exploration:
                exploration.status = ExplorationStatus.failed
                exploration.error_summary = (
                    f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
                )
                exploration.completed_at = datetime.now().astimezone()
                session.add(exploration)
        BUS.publish(exploration_id, "exploration_failed", {"error": type(exc).__name__})
        return

    with session_scope() as session:
        exploration = session.get(Exploration, exploration_id)
        if exploration is None:
            return
        visited = [p for p in output.pages if p.status == "visited"]
        exploration.pages_visited = len(visited)
        exploration.page_inventory = [{
            "url": p.url, "title": p.title, "depth": p.depth, "status": p.status,
            "reason": p.reason, "load_ms": p.load_ms,
            "counts": p.inventory.get("counts", {}),
            "headings": p.inventory.get("headings", [])[:10],
            "landmarks": p.inventory.get("landmarks", []),
        } for p in output.pages]
        exploration.interaction_inventory = [{
            "url": p.url,
            "buttons": p.inventory.get("buttons", []),
            "inputs": p.inventory.get("inputs", []),
            "forms": p.inventory.get("forms", []),
            "risky_controls": p.risky_controls,
        } for p in visited]
        exploration.blocked_notes = [
            f"{s['reason']} ({s['url']})" for s in output.skipped[:100]
        ]
        exploration.status = (
            ExplorationStatus.cancelled if "Cancelled" in output.stop_reason
            else ExplorationStatus.completed
        )
        exploration.error_summary = ""
        exploration.completed_at = datetime.now().astimezone()
        session.add(exploration)

        for page in output.pages:
            if page.screenshot and page.screenshot.exists():
                save_artifact(
                    session, page.screenshot, project_id=project_id,
                    artifact_type=ArtifactType.screenshot,
                    exploration_id=exploration_id,
                    label=page.title or page.url, meta={"url": page.url, "depth": page.depth},
                )
        record(session, "exploration.completed", project_id=project_id,
               resource_type="exploration", resource_id=exploration_id,
               metadata=output.summary())

    BUS.publish(exploration_id, "exploration_completed", output.summary())
