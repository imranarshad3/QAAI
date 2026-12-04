"""Pure-function checks for the browser layer: no browser needed."""

from __future__ import annotations

import pytest

from app.browser.executor import BrowserSession, _parse_viewport, _slug
from app.browser.explorer import _risky_controls, _should_skip
from app.browser.runner import EventBus


def test_viewport_parsing_falls_back_and_clamps():
    assert _parse_viewport("1280x720") == (1280, 720)
    assert _parse_viewport("nonsense") == (1440, 900)
    assert _parse_viewport("10x10") == (320, 240)


def test_slug_never_escapes_a_directory():
    assert "/" not in _slug("../../etc/passwd")
    assert _slug("") == "artifact"


def test_value_ref_wins_over_literal_and_supports_nesting():
    step = {"value": "literal", "value_ref": "login.password"}
    data = {"login": {"password": "synthetic-pw"}}
    assert BrowserSession._resolve_value(step, data) == "synthetic-pw"
    assert BrowserSession._resolve_value({"value": "abc"}, {}) == "abc"


def test_missing_value_ref_is_an_error_not_an_empty_string():
    with pytest.raises(ValueError):
        BrowserSession._resolve_value({"value_ref": "missing.key"}, {})


def test_event_backlog_is_bounded_and_redacted():
    bus = EventBus(backlog=2)
    for i in range(5):
        bus.publish("r1", "step", {"i": i, "authorization": "Bearer secret-token"})
    _queue, history = bus.subscribe("r1")
    assert len(history) == 2
    assert "secret-token" not in str(history[-1].data)


def test_subscriber_receives_live_events_and_unsubscribes():
    bus = EventBus()
    queue, _ = bus.subscribe("r2")
    bus.publish("r2", "step", {"ok": True})
    assert queue.get_nowait().data == {"ok": True}
    bus.unsubscribe("r2", queue)
    bus.publish("r2", "step", {"ok": False})
    assert queue.empty()


def test_binary_and_non_http_links_are_skipped():
    assert _should_skip("https://x.test/report.pdf")
    assert _should_skip("mailto:qa@x.test")
    assert _should_skip("javascript:void(0)")
    assert not _should_skip("https://x.test/dashboard?tab=1")


def test_risky_controls_are_enumerated_not_clicked():
    inventory = {
        "buttons": [{"text": "Delete project"}, {"text": "View report"}],
        "links": [{"text": "Sign out"}],
        "forms": [{"hasPassword": True, "action": "/login"}],
    }
    found = _risky_controls(inventory)
    labels = {item["label"] for item in found}
    assert "Delete project" in labels
    assert "Sign out" in labels
    assert "View report" not in labels
    assert any(item["kind"] == "form" for item in found)


def test_risky_controls_deduplicate_repeated_navigation():
    inventory = {"links": [{"text": "Log out"}, {"text": "Log out"}], "buttons": [], "forms": []}
    assert len(_risky_controls(inventory)) == 1


def test_worker_accepts_jobs_from_a_threadpool_thread(monkeypatch):
    """Regression: sync FastAPI dependencies enqueue from a threadpool thread.

    There, asyncio.create_task raises and a plain put_nowait never wakes the
    queue, so jobs sat in `queued` forever while worker_alive stayed false.
    """
    import asyncio
    import threading

    from app.browser import runner as runner_module
    from app.browser.runner import Job, Worker

    dispatched: list[str] = []

    async def fake_execute_run(run_id: str) -> None:
        dispatched.append(run_id)

    monkeypatch.setattr(runner_module, "execute_run", fake_execute_run)

    async def scenario() -> list[Exception]:
        worker = Worker()
        with pytest.raises(RuntimeError, match="not running"):
            worker.enqueue(Job(kind="run", id="before-start", project_id="p1"))

        worker.start()          # binds the loop that serves requests
        errors: list[Exception] = []

        def from_thread() -> None:
            try:
                worker.enqueue(Job(kind="run", id="r1", project_id="p1"))
            except Exception as exc:  # noqa: BLE001 - the assertion is that none is raised
                errors.append(exc)

        thread = threading.Thread(target=from_thread)
        thread.start()
        thread.join()
        for _ in range(50):            # let call_soon_threadsafe deliver and dispatch
            if dispatched:
                break
            await asyncio.sleep(0.02)
        assert worker.status()["worker_alive"] is True
        await worker.stop()
        return errors

    errors = asyncio.run(scenario())
    assert errors == []
    assert dispatched == ["r1"]


def test_reaper_closes_jobs_stranded_by_a_restart(client):
    """A restart orphans the in-memory queue; nothing may stay queued/running."""
    from app.browser.runner import reap_abandoned_jobs
    from app.db import session_scope
    from app.enums import ExplorationStatus, ResultStatus, RunStatus, VerificationStatus
    from app.models import (
        Environment,
        Exploration,
        Finding,
        Project,
        TestCase,
        TestResult,
        TestRun,
        VerificationRun,
    )

    with session_scope() as session:
        project = Project(name="Reaper")
        session.add(project)
        session.flush()
        env = Environment(project_id=project.id, name="env",
                          base_url="http://127.0.0.1:9")
        case = TestCase(project_id=project.id, title="case")
        session.add(env)
        session.add(case)
        session.flush()

        run = TestRun(project_id=project.id, environment_id=env.id,
                      status=RunStatus.running)
        done = TestRun(project_id=project.id, environment_id=env.id,
                       status=RunStatus.passed)
        session.add(run)
        session.add(done)
        session.flush()

        result = TestResult(project_id=project.id, run_id=run.id,
                            test_case_id=case.id, status=ResultStatus.queued)
        exploration = Exploration(project_id=project.id, environment_id=env.id,
                                  status=ExplorationStatus.queued)
        finding = Finding(project_id=project.id, title="stranded")
        session.add(result)
        session.add(exploration)
        session.add(finding)
        session.flush()

        verification = VerificationRun(project_id=project.id, finding_id=finding.id,
                                       environment_id=env.id,
                                       status=VerificationStatus.running)
        session.add(verification)
        session.flush()
        ids = {"run": run.id, "done": done.id, "result": result.id,
               "exploration": exploration.id, "verification": verification.id}

    reap_abandoned_jobs()

    with session_scope() as session:
        assert session.get(TestRun, ids["run"]).status is RunStatus.error
        assert session.get(TestResult, ids["result"]).status is ResultStatus.cancelled
        assert session.get(Exploration, ids["exploration"]).status is ExplorationStatus.failed
        assert (session.get(VerificationRun, ids["verification"]).status
                is VerificationStatus.inconclusive)
        # A finished run is left exactly as it was.
        assert session.get(TestRun, ids["done"]).status is RunStatus.passed

        reaped_run = session.get(TestRun, ids["run"])
        assert "could not be resumed" in reaped_run.error_summary
        assert reaped_run.completed_at is not None

    # Running it again finds nothing left to close.
    assert reap_abandoned_jobs() == {}


async def test_missing_browser_reports_unavailable_not_driver_error(monkeypatch, tmp_path):
    """Live, Dec 4: a browser run on a server without Chromium ended with
    "Exception: Connection closed while reading from the driver". The session
    must instead raise BrowserUnavailable with a plain message."""
    import playwright.async_api as pw_api

    from app.browser.executor import BrowserUnavailable
    from app.browser.scope import BrowserScope

    def _no_driver():
        raise RuntimeError(
            "Executable doesn't exist at "
            "/root/.cache/ms-playwright/chromium-1/chrome-linux/chrome"
        )

    monkeypatch.setattr(pw_api, "async_playwright", _no_driver)
    scope = BrowserScope.from_environment("https://shop.test")
    session = BrowserSession(scope, artifacts_dir=tmp_path)
    with pytest.raises(BrowserUnavailable, match="not available on this server"):
        async with session:
            pass
