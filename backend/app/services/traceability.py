"""Requirement-to-test traceability and coverage.

All counting is deterministic SQL work. No AI is involved: a coverage number a
model guessed at would be worse than no number.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, select

from app.enums import RequirementStatus, ResultStatus
from app.models import (
    Requirement,
    RequirementTestLink,
    TestCase,
    TestResult,
    TestRun,
)


def _latest_result_per_case(session: Session, project_id: str) -> dict[str, TestResult]:
    """Most recent completed result for each case in the project."""
    rows = session.exec(
        select(TestResult).where(TestResult.project_id == project_id)
        .order_by(TestResult.started_at)  # type: ignore[arg-type]
    ).all()
    latest: dict[str, TestResult] = {}
    for row in rows:
        if row.status in (ResultStatus.queued, ResultStatus.running):
            continue
        latest[row.test_case_id] = row  # ordered ascending, so the last write wins
    return latest


def coverage_matrix(session: Session, project_id: str) -> dict[str, Any]:
    """One row per requirement with its linked cases and their latest verdicts."""
    requirements = session.exec(
        select(Requirement).where(Requirement.project_id == project_id)
        .order_by(Requirement.created_at)  # type: ignore[arg-type]
    ).all()
    links = session.exec(
        select(RequirementTestLink).where(RequirementTestLink.project_id == project_id)
    ).all()
    cases = {c.id: c for c in session.exec(
        select(TestCase).where(TestCase.project_id == project_id)
    ).all()}
    latest = _latest_result_per_case(session, project_id)

    by_requirement: dict[str, list[RequirementTestLink]] = {}
    for link in links:
        by_requirement.setdefault(link.requirement_id, []).append(link)

    rows: list[dict[str, Any]] = []
    for requirement in requirements:
        case_rows: list[dict[str, Any]] = []
        for link in by_requirement.get(requirement.id, []):
            case = cases.get(link.test_case_id)
            if case is None:
                continue
            result = latest.get(case.id)
            case_rows.append({
                "test_case_id": case.id,
                "title": case.title,
                "priority": str(case.priority),
                "automation_status": str(case.automation_status),
                "relationship_type": link.relationship_type,
                "latest_status": str(result.status) if result else "not_run",
                "latest_run_id": result.run_id if result else None,
                "latest_at": result.completed_at.isoformat()
                if result and result.completed_at else None,
            })

        criteria = requirement.acceptance_criteria or []
        verdicts = {row["latest_status"] for row in case_rows}
        rows.append({
            "requirement_id": requirement.id,
            "external_key": requirement.external_key,
            "title": requirement.title,
            "priority": str(requirement.priority),
            "status": str(requirement.status),
            "risk_score": requirement.risk_score,
            "acceptance_criteria_count": len(criteria),
            "ambiguities": len(requirement.ambiguities or []),
            "linked_cases": case_rows,
            "coverage_state": _coverage_state(case_rows, verdicts),
        })

    return {"project_id": project_id, "requirements": rows,
            "summary": summarize_coverage(rows)}


def _coverage_state(case_rows: list[dict[str, Any]], verdicts: set[str]) -> str:
    if not case_rows:
        return "uncovered"
    if verdicts <= {"not_run"}:
        return "covered_not_run"
    if str(ResultStatus.failed) in verdicts:
        return "failing"
    if str(ResultStatus.blocked) in verdicts:
        return "blocked"
    if str(ResultStatus.passed) in verdicts:
        # Partial: some linked cases have never run, so this is not full evidence.
        return "passing" if "not_run" not in verdicts else "partially_verified"
    return "covered_not_run"


def summarize_coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["coverage_state"]] = counts.get(row["coverage_state"], 0) + 1
    covered = total - counts.get("uncovered", 0)
    return {
        "requirements_total": total,
        "requirements_covered": covered,
        # A percentage of zero requirements is undefined, not 100%.
        "coverage_percentage": round(covered / total * 100, 1) if total else None,
        "by_state": counts,
        "unlinked_requirements": counts.get("uncovered", 0),
    }


def orphan_test_cases(session: Session, project_id: str) -> list[dict[str, Any]]:
    """Cases that verify no requirement: not wrong, but worth seeing."""
    linked = {
        link.test_case_id for link in session.exec(
            select(RequirementTestLink).where(RequirementTestLink.project_id == project_id)
        ).all()
    }
    cases = session.exec(select(TestCase).where(TestCase.project_id == project_id)).all()
    return [{"test_case_id": c.id, "title": c.title, "test_type": str(c.test_type)}
            for c in cases if c.id not in linked]


def requirement_readiness(session: Session, project_id: str) -> dict[str, Any]:
    """What still needs a human before the project can be tested with confidence."""
    requirements = session.exec(
        select(Requirement).where(Requirement.project_id == project_id)
    ).all()
    needs_approval = [r for r in requirements if r.status is RequirementStatus.draft]
    ambiguous = [r for r in requirements if r.ambiguities]
    conflicting = [r for r in requirements if r.conflicts]
    no_criteria = [r for r in requirements if not (r.acceptance_criteria or [])]
    return {
        "awaiting_approval": [{"id": r.id, "title": r.title} for r in needs_approval[:100]],
        "ambiguous": [{"id": r.id, "title": r.title, "notes": r.ambiguities}
                      for r in ambiguous[:100]],
        "conflicting": [{"id": r.id, "title": r.title, "notes": r.conflicts}
                        for r in conflicting[:100]],
        "missing_acceptance_criteria": [{"id": r.id, "title": r.title}
                                        for r in no_criteria[:100]],
    }


def run_stats(session: Session, project_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """Recent runs with their verdict mix, for the analytics screen."""
    runs = session.exec(
        select(TestRun).where(TestRun.project_id == project_id)
        .order_by(TestRun.queued_at.desc())  # type: ignore[attr-defined]
        .limit(limit)
    ).all()
    out: list[dict[str, Any]] = []
    for run in runs:
        results = session.exec(
            select(TestResult).where(TestResult.run_id == run.id)
        ).all()
        tally: dict[str, int] = {}
        for result in results:
            tally[str(result.status)] = tally.get(str(result.status), 0) + 1
        duration = (
            int((run.completed_at - run.started_at).total_seconds())
            if run.started_at and run.completed_at else None
        )
        out.append({
            "run_id": run.id, "status": str(run.status), "browser": run.browser,
            "build_reference": run.build_reference, "trigger": run.trigger,
            "queued_at": run.queued_at.isoformat(),
            "duration_s": duration, "results": tally, "total": len(results),
            "pass_rate": round(tally.get(str(ResultStatus.passed), 0) / len(results) * 100, 1)
            if results else None,
        })
    return out
