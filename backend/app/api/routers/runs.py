"""Test runs, live progress and website exploration."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlmodel import select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.api.deps import (
    ActorDep,
    SessionDep,
    require_authorized_environment,
    require_in_project,
    require_project,
)
from app.api.schemas import (
    ApproveExploredTestsIn,
    ExplorationIn,
    ManualRunIn,
    RunIn,
)
from app.audit import record
from app.browser import runner
from app.browser.scope import APPROVAL_REQUIRED_ACTIONS, SAFE_ACTIONS, BrowserScope
from app.config import get_settings
from app.enums import (
    AgentType,
    AutomationStatus,
    ExplorationStatus,
    RunStatus,
    TestCaseStatus,
    coerce_priority,
)
from app.errors import Conflict, ValidationFailed
from app.models import (
    Artifact,
    Environment,
    Exploration,
    StepResult,
    TestCase,
    TestResult,
    TestRun,
    TestSuite,
    TestSuiteCase,
    VisualComparison,
)

router = APIRouter(tags=["runs"])

# Actions a user may pre-approve for a run. Payments are never in this set.
APPROVABLE = APPROVAL_REQUIRED_ACTIONS


def _build_scope(env: Environment, *, approved_actions: list[str],
                 max_pages: int | None = None, max_depth: int | None = None,
                 timeout_s: int | None = None, extra: dict[str, Any] | None = None,
                 ) -> dict[str, Any]:
    """Freeze the approved scope onto the run so later edits cannot widen it."""
    settings = get_settings()
    unknown = [a for a in approved_actions if a not in APPROVABLE | SAFE_ACTIONS]
    if unknown:
        raise ValidationFailed(
            "These actions cannot be approved for a run: " + ", ".join(sorted(unknown)),
            details=[{"approvable": sorted(APPROVABLE)}],
        )
    scope = BrowserScope.from_environment(
        env.base_url, env.allowed_hosts,
        max_pages=max_pages or settings.max_pages,
        max_depth=max_depth or settings.max_depth,
        timeout_s=timeout_s or settings.run_timeout_s,
        approved_actions=frozenset(approved_actions),
        allow_private_targets=str(env.environment_type) in ("local", "staging"),
    )
    snapshot = scope.to_snapshot()
    snapshot.update(extra or {})
    return snapshot


@router.post("/projects/{project_id}/runs", status_code=201)
def create_run(project_id: str, body: RunIn, session: SessionDep, actor: ActorDep,
               idempotency_key: str | None = Header(default=None,
                                                    alias="Idempotency-Key")) -> TestRun:
    """Queue a run. Refuses an unauthorized environment and non-automated cases."""
    require_project(session, project_id)
    env = require_authorized_environment(session, body.environment_id, project_id)

    if idempotency_key:
        existing = session.exec(
            select(TestRun).where(
                TestRun.project_id == project_id,
                TestRun.idempotency_key == idempotency_key,
            )
        ).first()
        if existing is not None:
            return existing

    case_ids = list(dict.fromkeys(body.test_case_ids))
    if body.suite_id:
        suite = require_in_project(session, TestSuite, body.suite_id, project_id, "Suite")
        case_ids += [
            link.test_case_id for link in session.exec(
                select(TestSuiteCase).where(TestSuiteCase.suite_id == suite.id)
                .order_by(TestSuiteCase.sort_order)  # type: ignore[arg-type]
            ).all()
            if link.test_case_id not in case_ids
        ]
    if not case_ids:
        raise ValidationFailed("Select at least one test case, or a suite that has cases.")

    cases = session.exec(
        select(TestCase).where(
            TestCase.id.in_(case_ids),  # type: ignore[attr-defined]
            TestCase.project_id == project_id,
        )
    ).all()
    found = {c.id: c for c in cases}
    missing = [c for c in case_ids if c not in found]
    if missing:
        raise ValidationFailed("Some test cases are not in this project.",
                               details=[{"missing": missing}])

    runnable = [
        cid for cid in case_ids
        if found[cid].automation_status is AutomationStatus.automated and found[cid].steps
    ]
    skipped = [
        {"test_case_id": cid, "title": found[cid].title,
         "reason": "not marked automated" if found[cid].automation_status
                   is not AutomationStatus.automated else "no steps"}
        for cid in case_ids if cid not in runnable
    ]
    if not runnable:
        raise Conflict(
            "None of the selected cases can run automatically. Mark a case as automated "
            "and give it steps, or record its result manually.",
            details=skipped,
        )

    snapshot = _build_scope(
        env, approved_actions=body.approved_actions,
        max_pages=body.max_pages, timeout_s=body.timeout_s,
        extra={"case_ids": runnable, "skipped": skipped},
    )
    run = TestRun(
        project_id=project_id, environment_id=env.id, suite_id=body.suite_id,
        status=RunStatus.queued, browser=body.browser, viewport=body.viewport,
        build_reference=body.build_reference, scope_snapshot=snapshot,
        idempotency_key=idempotency_key, initiated_by=actor, trigger="manual",
    )
    session.add(run)
    session.flush()
    record(session, "run.queued", project_id=project_id, resource_type="test_run",
           resource_id=run.id, actor_id=actor,
           metadata={"cases": len(runnable), "skipped": len(skipped),
                     "approved_actions": body.approved_actions, "browser": body.browser})
    # Enqueue after the transaction commits so the worker can read the row.
    session.info.setdefault("after_commit", []).append(
        lambda: runner.enqueue_run(run.id, project_id)
    )
    return run


@router.post("/projects/{project_id}/manual-runs", status_code=201)
def create_manual_run(project_id: str, body: ManualRunIn, session: SessionDep,
                      actor: ActorDep) -> dict[str, Any]:
    """Record results a tester produced by hand. No browser, no queue, no authorization
    gate: nothing here touches the target system."""
    require_project(session, project_id)
    env = require_in_project(session, Environment, body.environment_id, project_id,
                             "Environment")
    case_ids = [item.test_case_id for item in body.results]
    cases = {
        case.id: case for case in session.exec(
            select(TestCase).where(
                TestCase.id.in_(case_ids),  # type: ignore[attr-defined]
                TestCase.project_id == project_id,
            )
        ).all()
    }
    missing = [cid for cid in case_ids if cid not in cases]
    if missing:
        raise ValidationFailed("Some test cases are not in this project.",
                               details=[{"missing": missing}])

    verdicts = {item.status for item in body.results}
    status = (RunStatus.failed if "failed" in verdicts
              else RunStatus.blocked if "blocked" in verdicts
              else RunStatus.passed)

    now = datetime.now().astimezone()
    run = TestRun(
        project_id=project_id, environment_id=env.id, status=status,
        browser=body.browser, viewport=body.viewport, build_reference=body.build_reference,
        scope_snapshot={"manual": True, "case_ids": case_ids, "skipped": []},
        initiated_by=actor, trigger="manual_entry",
        started_at=now, completed_at=now,
    )
    session.add(run)
    session.flush()

    for item in body.results:
        case = cases[item.test_case_id]
        session.add(TestResult(
            project_id=project_id, run_id=run.id, test_case_id=case.id,
            case_version=case.version,
            case_snapshot={"title": case.title, "steps": case.steps,
                           "expected_results": case.expected_results},
            status=item.status, actual_result=item.actual_result, notes=item.notes,
            duration_ms=item.duration_s * 1000 if item.duration_s is not None else None,
            entered_manually=True, started_at=now, completed_at=now,
        ))
    session.flush()

    record(session, "run.manual_recorded", project_id=project_id, resource_type="test_run",
           resource_id=run.id, actor_id=actor, metadata={"results": len(body.results)})
    return {"run": run, "results": len(body.results),
            "note": "Recorded as entered by hand. These results carry no automated evidence."}


@router.get("/projects/{project_id}/runs")
def list_runs(project_id: str, session: SessionDep, limit: int = Query(50, ge=1, le=200),
              status: RunStatus | None = None) -> list[TestRun]:
    require_project(session, project_id)
    statement = select(TestRun).where(TestRun.project_id == project_id)
    if status is not None:
        statement = statement.where(TestRun.status == status)
    return list(session.exec(
        statement.order_by(TestRun.queued_at.desc()).limit(limit)  # type: ignore[attr-defined]
    ).all())


@router.get("/runs/{run_id}")
def get_run(run_id: str, session: SessionDep, project_id: str = Query(...)) -> dict[str, Any]:
    run = require_in_project(session, TestRun, run_id, project_id, "Run")
    results = session.exec(select(TestResult).where(TestResult.run_id == run.id)).all()
    tally: dict[str, int] = {}
    for result in results:
        tally[str(result.status)] = tally.get(str(result.status), 0) + 1
    return {
        "run": run,
        "tally": tally,
        "total": len(results),
        "skipped": (run.scope_snapshot or {}).get("skipped", []),
        "queue": runner.WORKER.status(),
    }


@router.get("/runs/{run_id}/results")
def run_results(run_id: str, session: SessionDep, project_id: str = Query(...),
                include_steps: bool = True) -> list[dict[str, Any]]:
    run = require_in_project(session, TestRun, run_id, project_id, "Run")
    results = session.exec(
        select(TestResult).where(TestResult.run_id == run.id)
        .order_by(TestResult.started_at)  # type: ignore[arg-type]
    ).all()
    out: list[dict[str, Any]] = []
    for result in results:
        entry: dict[str, Any] = {"result": result}
        if include_steps:
            entry["steps"] = list(session.exec(
                select(StepResult).where(StepResult.test_result_id == result.id)
                .order_by(StepResult.step_index)  # type: ignore[arg-type]
            ).all())
        entry["artifacts"] = list(session.exec(
            select(Artifact).where(Artifact.test_result_id == result.id)
        ).all())
        out.append(entry)
    return out


@router.get("/runs/{run_id}/visual-comparisons")
def run_visual_comparisons(run_id: str, session: SessionDep,
                           project_id: str = Query(...)) -> list[VisualComparison]:
    require_in_project(session, TestRun, run_id, project_id, "Run")
    return list(session.exec(
        select(VisualComparison).where(VisualComparison.run_id == run_id)
    ).all())


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, session: SessionDep, actor: ActorDep,
               project_id: str = Query(...)) -> dict[str, Any]:
    """Ask the worker to stop. It checks between steps, so this is not instant."""
    run = require_in_project(session, TestRun, run_id, project_id, "Run")
    if run.status in (RunStatus.passed, RunStatus.failed, RunStatus.cancelled,
                      RunStatus.error, RunStatus.blocked):
        raise Conflict(f"This run has already finished ({run.status}).")
    run.cancel_requested = True
    session.add(run)
    record(session, "run.cancel_requested", project_id=project_id,
           resource_type="test_run", resource_id=run.id, actor_id=actor)
    return {"run_id": run.id, "cancel_requested": True,
            "note": "The run stops after the current step finishes."}


TERMINAL_EVENTS = {"run_completed", "run_blocked", "exploration_completed",
                   "exploration_failed", "verification_completed"}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, session: SessionDep,
                     project_id: str = Query(...)) -> StreamingResponse:
    """Server-sent events for a run. The backlog replays first, then live steps."""
    require_in_project(session, TestRun, run_id, project_id, "Run")
    queue, backlog = runner.BUS.subscribe(run_id)

    async def stream() -> Any:
        try:
            for event in backlog:
                yield _sse(event)
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield _sse(event)
                if event.event in TERMINAL_EVENTS:
                    break
        finally:
            runner.BUS.unsubscribe(run_id, queue)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
    })


def _sse(event: Any) -> str:
    payload = json.dumps({
        "run_id": event.run_id, "event": event.event, "data": event.data,
        "ts": datetime.now().astimezone().isoformat(),
    })
    # No "event:" name: the browser's EventSource default handler receives every
    # frame, and the type travels inside the payload.
    return f"data: {payload}\n\n"


# --- exploration ----------------------------------------------------------

@router.post("/environments/{environment_id}/explorations", status_code=201)
def create_exploration(environment_id: str, body: ExplorationIn, session: SessionDep,
                       actor: ActorDep, project_id: str = Query(...)) -> Exploration:
    """Queue a read-only crawl. No state-changing action is ever approved here."""
    require_project(session, project_id)
    env = require_authorized_environment(session, environment_id, project_id)
    snapshot = _build_scope(
        env, approved_actions=[],  # exploration only looks
        max_pages=body.max_pages, max_depth=body.max_depth, timeout_s=body.timeout_s,
        extra={"start_urls": body.start_urls,
               "capture_screenshots": body.capture_screenshots},
    )
    exploration = Exploration(
        project_id=project_id, environment_id=env.id,
        status=ExplorationStatus.queued, scope_snapshot=snapshot,
    )
    session.add(exploration)
    session.flush()
    record(session, "exploration.queued", project_id=project_id,
           resource_type="exploration", resource_id=exploration.id, actor_id=actor,
           metadata={"max_pages": snapshot.get("max_pages"),
                     "max_depth": snapshot.get("max_depth")})
    session.info.setdefault("after_commit", []).append(
        lambda: runner.enqueue_exploration(exploration.id, project_id)
    )
    return exploration


@router.get("/projects/{project_id}/explorations")
def list_explorations(project_id: str, session: SessionDep) -> list[Exploration]:
    require_project(session, project_id)
    return list(session.exec(
        select(Exploration).where(Exploration.project_id == project_id)
        .order_by(Exploration.created_at.desc())  # type: ignore[attr-defined]
    ).all())


@router.get("/explorations/{exploration_id}")
def get_exploration(exploration_id: str, session: SessionDep,
                    project_id: str = Query(...)) -> dict[str, Any]:
    exploration = require_in_project(session, Exploration, exploration_id, project_id,
                                     "Exploration")
    artifacts = session.exec(
        select(Artifact).where(Artifact.exploration_id == exploration.id)
    ).all()
    return {"exploration": exploration, "artifacts": list(artifacts),
            "queue": runner.WORKER.status()}


@router.post("/explorations/{exploration_id}/cancel")
def cancel_exploration(exploration_id: str, session: SessionDep, actor: ActorDep,
                       project_id: str = Query(...)) -> dict[str, Any]:
    exploration = require_in_project(session, Exploration, exploration_id, project_id,
                                     "Exploration")
    if exploration.status not in (ExplorationStatus.queued, ExplorationStatus.running):
        raise Conflict(f"This exploration has already finished ({exploration.status}).")
    exploration.cancel_requested = True
    session.add(exploration)
    record(session, "exploration.cancel_requested", project_id=project_id,
           resource_type="exploration", resource_id=exploration.id, actor_id=actor)
    return {"exploration_id": exploration.id, "cancel_requested": True,
            "note": "The crawl stops after the current page finishes."}


@router.post("/explorations/{exploration_id}/analyze")
async def analyze_exploration(exploration_id: str, session: SessionDep, actor: ActorDep,
                              project_id: str = Query(...)) -> dict[str, Any]:
    """Ask the explorer agent to suggest tests from what the crawl found."""
    exploration = require_in_project(session, Exploration, exploration_id, project_id,
                                     "Exploration")
    if exploration.status is not ExplorationStatus.completed:
        raise Conflict(
            f"Wait until the exploration finishes (status: {exploration.status})."
        )
    if not exploration.page_inventory:
        raise ValidationFailed("This exploration found no pages to analyse.")

    payload = {
        "pages": exploration.page_inventory[:40],
        "interactions": exploration.interaction_inventory[:40],
        "blocked_notes": exploration.blocked_notes[:40],
    }
    try:
        result = await run_agent(
            session, AgentType.website_explorer, project_id=project_id,
            exploration_id=exploration.id,
            input_summary=f"{exploration.pages_visited} page(s) explored",
            user_prompt=(
                "From this inventory of a site, describe the key user flows and risk "
                "areas, then suggest test cases. Mark any test that would change data "
                "as requiring approval.\n\n"
                + untrusted("exploration-inventory", json.dumps(payload, indent=2))
            ),
        )
    except AgentFailed as exc:
        raise ValidationFailed(f"Exploration analysis produced no usable output. ({exc})") \
            from exc

    exploration.suggested_tests = [t.model_dump() for t in result.output.suggested_tests]
    session.add(exploration)
    record(session, "exploration.analyzed", project_id=project_id,
           resource_type="exploration", resource_id=exploration.id, actor_id=actor,
           metadata={"suggested": len(exploration.suggested_tests),
                     "execution_id": result.execution_id})
    return {
        "exploration_id": exploration.id,
        "site_summary": result.output.site_summary,
        "key_user_flows": result.output.key_user_flows,
        "risk_areas": result.output.risk_areas,
        "suggested_tests": exploration.suggested_tests,
        "execution_id": result.execution_id,
        "note": "Suggestions only. Approve the ones you want as test cases.",
    }


@router.post("/explorations/{exploration_id}/approve-tests")
def approve_explored_tests(exploration_id: str, body: ApproveExploredTestsIn,
                           session: SessionDep, actor: ActorDep,
                           project_id: str = Query(...)) -> dict[str, Any]:
    """Turn chosen suggestions into draft test cases. Nothing is auto-automated."""
    exploration = require_in_project(session, Exploration, exploration_id, project_id,
                                     "Exploration")
    suggestions = exploration.suggested_tests or []
    if not suggestions:
        raise Conflict("Run the analysis step first: there are no suggestions to approve.")

    chosen = range(len(suggestions)) if body.approve_all else [
        i for i in body.indexes if 0 <= i < len(suggestions)
    ]
    if not chosen:
        raise ValidationFailed("No valid suggestion index was given.")

    created: list[TestCase] = []
    for index in chosen:
        item = suggestions[index]
        case = TestCase(
            project_id=project_id, title=item.get("title", "Untitled"),
            description=item.get("rationale", ""),
            preconditions=[], steps=item.get("steps", []),
            expected_results=item.get("expected_results", []),
            priority=coerce_priority(item.get("priority", "medium")),
            # Approval gating lives on the run; the tag keeps the warning visible.
            tags=["from-exploration"] + (
                ["needs-approval"] if item.get("requires_approval") else []
            ),
            automation_status=AutomationStatus.manual,
            status=TestCaseStatus.draft, generated_by_agent=True,
        )
        session.add(case)
        created.append(case)
    session.flush()

    record(session, "exploration.tests_approved", project_id=project_id,
           resource_type="exploration", resource_id=exploration.id, actor_id=actor,
           metadata={"created": len(created)})
    return {"created": len(created), "test_cases": created,
            "note": "Created as drafts marked manual. Mark one automated to run it."}
