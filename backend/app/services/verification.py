"""Automatic verification of a developer's fix.

When a finding is marked ready, this reruns the test that failed, every test
linked to the same requirement, and any regression suite the user selected.
It compares the new run with the original and returns a verdict.

It never edits application source code. It only runs tests and reports.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlmodel import Session, select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.audit import record
from app.enums import (
    AgentType,
    FindingStatus,
    ResultStatus,
    RunStatus,
    VerificationStatus,
)
from app.errors import Conflict, ValidationFailed
from app.models import (
    Environment,
    Finding,
    RequirementTestLink,
    TestCase,
    TestResult,
    TestRun,
    TestSuite,
    TestSuiteCase,
    VerificationRun,
)

log = logging.getLogger("verity.verification")

# Statuses that mean the fix was not demonstrated, whatever the reason.
NOT_PASSING = {ResultStatus.failed, ResultStatus.blocked, ResultStatus.cancelled}


def plan_cases(session: Session, finding: Finding, *,
               regression_suite_id: str | None = None) -> dict[str, list[str]]:
    """Decide what to rerun: the original test, its siblings, the regression suite."""
    original: list[str] = [finding.test_case_id] if finding.test_case_id else []

    linked: list[str] = []
    if finding.requirement_id:
        linked = [
            link.test_case_id for link in session.exec(
                select(RequirementTestLink).where(
                    RequirementTestLink.requirement_id == finding.requirement_id
                )
            ).all()
            if link.test_case_id not in original
        ]

    regression: list[str] = []
    if regression_suite_id:
        suite = session.get(TestSuite, regression_suite_id)
        if suite is None or suite.project_id != finding.project_id:
            raise ValidationFailed("The selected regression suite is not in this project.")
        regression = [
            link.test_case_id for link in session.exec(
                select(TestSuiteCase).where(TestSuiteCase.suite_id == regression_suite_id)
                .order_by(TestSuiteCase.sort_order)  # type: ignore[arg-type]
            ).all()
            if link.test_case_id not in original and link.test_case_id not in linked
        ]

    # Only automated cases can be verified without a person at the keyboard.
    automated = _automatable(session, finding.project_id,
                             original + linked + regression)
    return {
        "original": [c for c in original if c in automated],
        "linked": [c for c in linked if c in automated],
        "regression": [c for c in regression if c in automated],
        "manual_only": [c for c in original + linked + regression if c not in automated],
    }


def _automatable(session: Session, project_id: str, case_ids: list[str]) -> set[str]:
    if not case_ids:
        return set()
    from app.enums import AutomationStatus

    rows = session.exec(
        select(TestCase).where(
            TestCase.id.in_(set(case_ids)),  # type: ignore[attr-defined]
            TestCase.project_id == project_id,
        )
    ).all()
    return {
        c.id for c in rows
        if c.automation_status is AutomationStatus.automated and (c.steps or [])
    }


def start(session: Session, finding: Finding, *, environment_id: str = "",
          regression_suite_id: str | None = None, build_reference: str = "",
          actor_id: str = "local-owner") -> VerificationRun:
    """Create the verification and its run, ready for the worker to execute."""
    if finding.status not in (FindingStatus.ready_for_verification, FindingStatus.fixed,
                              FindingStatus.reopened):
        raise Conflict(
            "Mark the finding ready for verification before running it. "
            f"It is currently '{finding.status}'."
        )

    env_id = environment_id or finding.environment_id or ""
    env = session.get(Environment, env_id) if env_id else None
    if env is None or env.project_id != finding.project_id:
        raise ValidationFailed("A valid environment in this project is required.")

    plan = plan_cases(session, finding, regression_suite_id=regression_suite_id)
    case_ids = plan["original"] + plan["linked"] + plan["regression"]

    verification = VerificationRun(
        project_id=finding.project_id, finding_id=finding.id, environment_id=env.id,
        build_reference=build_reference or finding.build_reference,
        status=VerificationStatus.running,
        comparison={"plan": plan},
    )
    session.add(verification)
    session.flush()

    if not case_ids:
        verification.status = VerificationStatus.blocked
        verification.summary = (
            "Nothing could be rerun automatically: the linked tests are manual or have "
            "no steps. Verify this fix by hand and record the result."
        )
        verification.completed_at = datetime.now().astimezone()
        session.add(verification)
        record(session, "verification.blocked", project_id=finding.project_id,
               resource_type="verification_run", resource_id=verification.id,
               actor_id=actor_id, metadata={"reason": "no automatable cases"})
        return verification

    if not env.is_authorized or not env.active:
        verification.status = VerificationStatus.blocked
        verification.summary = (
            "The environment is not authorized for browser testing, or is inactive."
        )
        verification.completed_at = datetime.now().astimezone()
        session.add(verification)
        return verification

    run = TestRun(
        project_id=finding.project_id, environment_id=env.id,
        status=RunStatus.queued, browser=finding.browser or "chromium",
        viewport=finding.viewport or "1440x900",
        build_reference=verification.build_reference,
        trigger="fix_verification", initiated_by=actor_id,
        scope_snapshot={"case_ids": case_ids, "verification_id": verification.id},
    )
    session.add(run)
    session.flush()
    verification.test_run_id = run.id
    session.add(verification)
    record(session, "verification.started", project_id=finding.project_id,
           resource_type="verification_run", resource_id=verification.id,
           actor_id=actor_id,
           metadata={"run_id": run.id, "cases": len(case_ids), "plan": plan})
    return verification


def _results_by_case(session: Session, run_id: str) -> dict[str, TestResult]:
    return {
        r.test_case_id: r for r in session.exec(
            select(TestResult).where(TestResult.run_id == run_id)
            .order_by(TestResult.started_at)  # type: ignore[arg-type]
        ).all()
    }


def compare(session: Session, verification: VerificationRun) -> dict[str, Any]:
    """Diff the verification run against the original failing run."""
    finding = session.get(Finding, verification.finding_id)
    plan = (verification.comparison or {}).get("plan", {})
    new_results = _results_by_case(session, verification.test_run_id or "")
    original_results = (
        _results_by_case(session, finding.test_run_id)
        if finding and finding.test_run_id else {}
    )

    def verdict_for(case_id: str) -> dict[str, Any]:
        new = new_results.get(case_id)
        old = original_results.get(case_id)
        return {
            "test_case_id": case_id,
            "previous_status": str(old.status) if old else "not_run",
            "new_status": str(new.status) if new else "not_run",
            "new_result_id": new.id if new else None,
            "error_summary": (new.error_summary if new else "")[:500],
        }

    original_case = plan.get("original") or []
    rows = {
        key: [verdict_for(cid) for cid in plan.get(key, [])]
        for key in ("original", "linked", "regression")
    }

    original_passing = all(
        r["new_status"] == str(ResultStatus.passed) for r in rows["original"]
    ) and bool(rows["original"])
    newly_broken = [
        r for group in ("linked", "regression") for r in rows[group]
        if r["new_status"] in {str(s) for s in NOT_PASSING}
        and r["previous_status"] in {str(ResultStatus.passed), "not_run"}
    ]
    not_run = [
        r for group in ("original", "linked", "regression") for r in rows[group]
        if r["new_status"] == "not_run"
    ]

    run = session.get(TestRun, verification.test_run_id) if verification.test_run_id else None
    run_status = str(run.status) if run else "unknown"

    if run is None or run.status in (RunStatus.error, RunStatus.cancelled):
        status = VerificationStatus.blocked
        summary = (
            f"The verification run did not finish ({run_status}). "
            "Nothing was verified."
        )
    elif not original_case:
        status = VerificationStatus.inconclusive
        summary = "No automated test covers the original defect, so it could not be rerun."
    elif original_passing and not newly_broken and not not_run:
        status = VerificationStatus.verified
        summary = (
            "The test that found this defect now passes, and no linked or regression "
            "test broke."
        )
    elif not original_passing:
        status = VerificationStatus.not_verified
        summary = (
            "The test that found this defect still does not pass. The defect is not fixed."
        )
    elif newly_broken:
        status = VerificationStatus.not_verified
        summary = (
            f"The original defect no longer reproduces, but {len(newly_broken)} other "
            "test(s) broke. The fix introduced a regression."
        )
    else:
        status = VerificationStatus.inconclusive
        summary = (
            f"The original test passes, but {len(not_run)} planned test(s) did not run, "
            "so coverage is incomplete."
        )

    comparison = {
        "plan": plan,
        "run_status": run_status,
        "original": rows["original"],
        "linked": rows["linked"],
        "regression": rows["regression"],
        "regressions_detected": newly_broken,
        "skipped_or_blocked": not_run + [
            {"test_case_id": cid, "reason": "manual or no steps"}
            for cid in plan.get("manual_only", [])
        ],
    }
    return {"status": status, "summary": summary, "comparison": comparison}


def finalize(session: Session, verification: VerificationRun, *,
             actor_id: str = "local-owner") -> VerificationRun:
    """Write the verdict and move the finding. A failure reopens it."""
    outcome = compare(session, verification)
    verification.status = outcome["status"]
    verification.summary = outcome["summary"]
    verification.comparison = outcome["comparison"]
    verification.completed_at = datetime.now().astimezone()

    finding = session.get(Finding, verification.finding_id)
    if finding is not None:
        if verification.status is VerificationStatus.verified:
            finding.status = FindingStatus.verified
        elif verification.status is VerificationStatus.not_verified:
            finding.status = FindingStatus.reopened
            verification.reopened_finding = True
        # blocked and inconclusive leave the finding where it was: a human decides.
        finding.updated_at = datetime.now().astimezone()
        session.add(finding)

    session.add(verification)
    record(session, "verification.completed", project_id=verification.project_id,
           resource_type="verification_run", resource_id=verification.id,
           actor_id=actor_id,
           metadata={"status": str(verification.status),
                     "reopened": verification.reopened_finding})
    return verification


async def narrate(session: Session, verification: VerificationRun) -> str:
    """Optional agent summary of a finished verification. Never changes the verdict."""
    import json

    try:
        result = await run_agent(
            session, AgentType.fix_verification,
            project_id=verification.project_id, run_id=verification.test_run_id,
            input_summary=f"verification {verification.id}",
            user_prompt=(
                "Summarise this verification for a QA report. The verdict is already "
                f"decided as '{verification.status}' by comparing test results; do not "
                "change it.\n\n"
                + untrusted("verification-comparison",
                            json.dumps(verification.comparison, indent=2)[:40_000])
            ),
        )
    except (AgentFailed, Exception) as exc:  # noqa: BLE001 - narration is optional
        log.info("verification narration unavailable: %s", type(exc).__name__)
        return ""
    return result.output.summary
