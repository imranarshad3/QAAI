"""Findings, triage, fix prompts and fix verification."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import FindingIn, FindingPatch, FixPromptIn, VerifyIn
from app.audit import record
from app.browser import runner
from app.enums import AgentType, FindingStatus, Severity
from app.errors import ValidationFailed
from app.models import Artifact, Finding, TestResult, VerificationRun
from app.services import verification as verification_service
from app.services.findings import (
    evidence_bundle,
    generate_fix_prompts,
    mark_ready_for_verification,
)

router = APIRouter(tags=["findings"])

OPEN_STATES = {
    FindingStatus.open, FindingStatus.triaged, FindingStatus.in_progress,
    FindingStatus.ready_for_verification, FindingStatus.reopened,
}


@router.get("/projects/{project_id}/findings")
def list_findings(project_id: str, session: SessionDep,
                  status: FindingStatus | None = None,
                  severity: Severity | None = None,
                  open_only: bool = False) -> list[Finding]:
    require_project(session, project_id)
    statement = select(Finding).where(Finding.project_id == project_id)
    if status is not None:
        statement = statement.where(Finding.status == status)
    if severity is not None:
        statement = statement.where(Finding.severity == severity)
    rows = list(session.exec(statement.order_by(Finding.created_at.desc())).all())  # type: ignore[attr-defined]
    return [r for r in rows if r.status in OPEN_STATES] if open_only else rows


@router.post("/projects/{project_id}/findings", status_code=201)
def create_finding(project_id: str, body: FindingIn, session: SessionDep,
                   actor: ActorDep) -> Finding:
    require_project(session, project_id)
    data = body.model_dump()
    # Every linked record must belong to this project.
    from app.models import Environment, Requirement, TestCase, TestRun

    for field, model, label in (
        ("requirement_id", Requirement, "Requirement"),
        ("test_case_id", TestCase, "Test case"),
        ("test_run_id", TestRun, "Run"),
        ("test_result_id", TestResult, "Result"),
        ("environment_id", Environment, "Environment"),
    ):
        if data.get(field):
            require_in_project(session, model, data[field], project_id, label)

    finding = Finding(project_id=project_id, **data)
    session.add(finding)
    session.flush()
    record(session, "finding.created", project_id=project_id, resource_type="finding",
           resource_id=finding.id, actor_id=actor,
           metadata={"severity": str(finding.severity), "title": finding.title})
    return finding


@router.get("/findings/{finding_id}")
def get_finding(finding_id: str, session: SessionDep,
                project_id: str = Query(...)) -> dict[str, Any]:
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    verifications = session.exec(
        select(VerificationRun).where(VerificationRun.finding_id == finding.id)
        .order_by(VerificationRun.created_at.desc())  # type: ignore[attr-defined]
    ).all()
    return {
        "finding": finding,
        "evidence": evidence_bundle(session, finding),
        "verifications": list(verifications),
    }


@router.patch("/findings/{finding_id}")
def patch_finding(finding_id: str, body: FindingPatch, session: SessionDep, actor: ActorDep,
                  project_id: str = Query(...)) -> Finding:
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("status") == FindingStatus.verified:
        raise ValidationFailed(
            "A finding becomes verified only through a verification run, not by editing "
            "its status. Use POST /findings/{id}/verify."
        )
    for key, value in changes.items():
        setattr(finding, key, value)
    finding.updated_at = datetime.now().astimezone()
    session.add(finding)
    record(session, "finding.updated", project_id=project_id, resource_type="finding",
           resource_id=finding.id, actor_id=actor, metadata={"fields": list(changes)})
    return finding


@router.post("/findings/{finding_id}/triage")
async def triage_finding(finding_id: str, session: SessionDep, actor: ActorDep,
                         project_id: str = Query(...)) -> dict[str, Any]:
    """Ask the triage agent for a severity suggestion and duplicate candidates."""
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    candidates = [
        {"index": i, "id": f.id, "title": f.title, "severity": str(f.severity)}
        for i, f in enumerate(session.exec(
            select(Finding).where(Finding.project_id == project_id, Finding.id != finding.id)
            .order_by(Finding.created_at.desc()).limit(25)  # type: ignore[attr-defined]
        ).all())
    ]
    payload = {
        "finding": {
            "title": finding.title, "description": finding.description,
            "expected_result": finding.expected_result,
            "actual_result": finding.actual_result,
            "reproduction_steps": finding.reproduction_steps,
        },
        "evidence": evidence_bundle(session, finding),
        "duplicate_candidates": candidates,
    }
    try:
        result = await run_agent(
            session, AgentType.defect_triage, project_id=project_id,
            run_id=finding.test_run_id,
            input_summary=f"triage finding {finding.id}",
            user_prompt=(
                "Draft this defect report and suggest a severity. If it looks like a "
                "duplicate of one of the candidates, give its index and your confidence. "
                "Never merge anything yourself.\n\n"
                + untrusted("finding-evidence", json.dumps(payload, indent=2))
            ),
        )
    except AgentFailed as exc:
        raise ValidationFailed(f"Triage produced no usable output. ({exc})") from exc

    output = result.output
    duplicate_id = None
    if output.possible_duplicate_index is not None and \
            output.possible_duplicate_index < len(candidates):
        duplicate_id = candidates[output.possible_duplicate_index]["id"]

    # The suggestion is stored; it never overwrites the human-set severity.
    finding.possible_duplicate_of = duplicate_id
    finding.duplicate_confidence = output.duplicate_confidence
    finding.triaged_by_agent = True
    if finding.status is FindingStatus.open:
        finding.status = FindingStatus.triaged
    finding.updated_at = datetime.now().astimezone()
    session.add(finding)
    record(session, "finding.triaged", project_id=project_id, resource_type="finding",
           resource_id=finding.id, actor_id=actor,
           metadata={"execution_id": result.execution_id,
                     "suggested_severity": str(output.suggested_severity)})
    return {
        "finding": finding,
        "suggestion": output.model_dump(),
        "possible_duplicate_of": duplicate_id,
        "execution_id": result.execution_id,
        "note": "Suggestions only. Severity and duplicate status stay yours to set.",
    }


@router.post("/findings/{finding_id}/generate-fix-prompt")
async def fix_prompt(finding_id: str, body: FixPromptIn, session: SessionDep,
                     actor: ActorDep, project_id: str = Query(...)) -> dict[str, Any]:
    """Developer-ready prompts for Claude Code and ChatGPT, free of secrets."""
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    result = await generate_fix_prompts(session, finding, use_ai=body.use_ai)
    record(session, "finding.fix_prompt_generated", project_id=project_id,
           resource_type="finding", resource_id=finding.id, actor_id=actor,
           metadata={"source": result["source"]})
    return result


@router.post("/findings/{finding_id}/ready")
def ready_for_verification(finding_id: str, session: SessionDep, actor: ActorDep,
                           project_id: str = Query(...),
                           build_reference: str = Query("")) -> Finding:
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    finding = mark_ready_for_verification(session, finding, build_reference=build_reference)
    record(session, "finding.ready_for_verification", project_id=project_id,
           resource_type="finding", resource_id=finding.id, actor_id=actor,
           metadata={"build_reference": finding.build_reference})
    return finding


@router.post("/findings/{finding_id}/verify", status_code=202)
def verify_finding(finding_id: str, body: VerifyIn, session: SessionDep, actor: ActorDep,
                   project_id: str = Query(...)) -> dict[str, Any]:
    """Rerun the failing test, its linked tests and an optional regression suite."""
    finding = require_in_project(session, Finding, finding_id, project_id, "Finding")
    verification = verification_service.start(
        session, finding,
        environment_id=body.environment_id or "",
        regression_suite_id=body.regression_suite_id,
        build_reference=body.build_reference, actor_id=actor,
    )
    if verification.test_run_id:
        verification_id = verification.id
        session.info.setdefault("after_commit", []).append(
            lambda: runner.enqueue_verification(verification_id, project_id)
        )
    return {
        "verification": verification,
        "plan": (verification.comparison or {}).get("plan", {}),
        "note": "The verification runs the planned tests, then compares them with the "
                "original run. Application code is never modified.",
    }


@router.get("/verifications/{verification_id}")
def get_verification(verification_id: str, session: SessionDep,
                     project_id: str = Query(...)) -> dict[str, Any]:
    verification = require_in_project(session, VerificationRun, verification_id, project_id,
                                      "Verification")
    artifacts: list[Artifact] = []
    if verification.test_run_id:
        artifacts = list(session.exec(
            select(Artifact).where(Artifact.run_id == verification.test_run_id)
        ).all())
    return {"verification": verification, "artifacts": artifacts}


@router.get("/projects/{project_id}/verifications")
def list_verifications(project_id: str, session: SessionDep) -> list[VerificationRun]:
    require_project(session, project_id)
    return list(session.exec(
        select(VerificationRun).where(VerificationRun.project_id == project_id)
        .order_by(VerificationRun.created_at.desc())  # type: ignore[attr-defined]
    ).all())
