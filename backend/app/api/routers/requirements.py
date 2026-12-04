"""Requirement documents, extraction, approval and traceability."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile
from sqlmodel import select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import ExtractIn, RequirementIn, RequirementPatch
from app.audit import record
from app.config import get_settings
from app.enums import AgentType, ProcessingStatus, RequirementStatus, coerce_priority
from app.errors import Conflict, ValidationFailed
from app.models import Requirement, RequirementDocument
from app.services.docs_extract import (
    check_magic,
    extract_text,
    safe_storage_path,
    sanitize_display_name,
    validate_upload,
)
from app.services.traceability import coverage_matrix, orphan_test_cases, requirement_readiness

router = APIRouter(tags=["requirements"])


@router.get("/projects/{project_id}/documents")
def list_documents(project_id: str, session: SessionDep) -> list[RequirementDocument]:
    require_project(session, project_id)
    return list(session.exec(
        select(RequirementDocument).where(RequirementDocument.project_id == project_id)
        .order_by(RequirementDocument.uploaded_at.desc())  # type: ignore[attr-defined]
    ).all())


@router.post("/projects/{project_id}/documents", status_code=201)
async def upload_document(project_id: str, session: SessionDep, actor: ActorDep,
                          file: UploadFile = File(...)) -> RequirementDocument:
    """Store an uploaded requirements document and extract its text."""
    require_project(session, project_id)
    settings = get_settings()

    payload = await file.read(settings.max_upload_bytes + 1)
    ext = validate_upload(file.filename or "", file.content_type or "", len(payload))
    check_magic(ext, payload)

    path = safe_storage_path(project_id, ext)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)

    document = RequirementDocument(
        project_id=project_id,
        filename=sanitize_display_name(file.filename or "document"),
        mime_type=file.content_type or "",
        size_bytes=len(payload),
        storage_path=str(path.relative_to(settings.data_dir)),
        processing_status=ProcessingStatus.extracting,
    )
    session.add(document)
    session.flush()

    try:
        extracted = extract_text(path, ext)
        document.extracted_text = extracted.text
        document.processing_status = ProcessingStatus.extracted
    except Exception as exc:  # noqa: BLE001 - surface the reason, keep the upload
        document.processing_status = ProcessingStatus.failed
        document.processing_error = f"{type(exc).__name__}: {str(exc)[:300]}"
    session.add(document)

    record(session, "document.uploaded", project_id=project_id,
           resource_type="requirement_document", resource_id=document.id, actor_id=actor,
           metadata={"filename": document.filename, "size_bytes": document.size_bytes,
                     "status": str(document.processing_status)})
    return document


@router.get("/projects/{project_id}/requirements")
def list_requirements(project_id: str, session: SessionDep,
                      status: RequirementStatus | None = None) -> list[Requirement]:
    require_project(session, project_id)
    statement = select(Requirement).where(Requirement.project_id == project_id)
    if status is not None:
        statement = statement.where(Requirement.status == status)
    return list(session.exec(statement.order_by(Requirement.created_at)).all())  # type: ignore[arg-type]


@router.post("/projects/{project_id}/requirements", status_code=201)
def create_requirement(project_id: str, body: RequirementIn, session: SessionDep,
                       actor: ActorDep) -> Requirement:
    require_project(session, project_id)
    requirement = Requirement(project_id=project_id, **body.model_dump())
    session.add(requirement)
    session.flush()
    record(session, "requirement.created", project_id=project_id,
           resource_type="requirement", resource_id=requirement.id, actor_id=actor)
    return requirement


@router.post("/projects/{project_id}/requirements/extract")
async def extract_requirements(project_id: str, body: ExtractIn, session: SessionDep,
                               actor: ActorDep) -> dict[str, Any]:
    """Propose requirements from a document. Everything lands as draft.

    Extraction never approves and never overwrites an approved requirement.
    """
    require_project(session, project_id)
    document = require_in_project(session, RequirementDocument, body.document_id,
                                  project_id, "Document")
    if document.processing_status is not ProcessingStatus.extracted:
        raise Conflict(
            "This document has no extracted text yet "
            f"(status: {document.processing_status})."
        )
    if not document.extracted_text.strip():
        raise ValidationFailed("No text could be read from this document.")

    if body.replace_existing:
        existing = session.exec(
            select(Requirement).where(
                Requirement.project_id == project_id,
                Requirement.document_id == document.id,
                Requirement.status == RequirementStatus.draft,
            )
        ).all()
        for row in existing:
            session.delete(row)

    try:
        result = await run_agent(
            session, AgentType.requirements_analyst, project_id=project_id,
            input_summary=f"document {document.filename} ({document.size_bytes} bytes)",
            user_prompt=(
                "Extract the testable requirements from this document. For each one give "
                "acceptance criteria in Given/When/Then form where the text supports it. "
                "Flag anything ambiguous instead of guessing.\n\n"
                + untrusted(f"requirements-document:{document.filename}",
                            document.extracted_text)
            ),
        )
    except AgentFailed as exc:
        raise ValidationFailed(
            f"Requirement extraction did not produce usable output. Nothing was saved. ({exc})"
        ) from exc

    created: list[Requirement] = []
    for item in result.output.requirements:
        requirement = Requirement(
            project_id=project_id, document_id=document.id,
            external_key=item.external_key, title=item.title,
            description=item.description,
            acceptance_criteria=[c.model_dump() for c in item.acceptance_criteria],
            priority=coerce_priority(item.priority), risk_score=item.risk_score,
            confidence=item.confidence, ambiguities=item.ambiguities,
            # Conflicts are reported for the document as a whole; attach the ones
            # that name this requirement so the UI can show them in place.
            conflicts=[c for c in result.output.conflicts
                       if item.external_key and item.external_key in c],
            status=RequirementStatus.draft,
            source_reference=item.source_reference,
        )
        session.add(requirement)
        created.append(requirement)
    session.flush()

    record(session, "requirement.extracted", project_id=project_id,
           resource_type="requirement_document", resource_id=document.id, actor_id=actor,
           metadata={"created": len(created), "execution_id": result.execution_id,
                     "needs_review": result.needs_review})

    return {
        "document_id": document.id,
        "created": len(created),
        "requirements": created,
        "user_stories": result.output.user_stories,
        "constraints": result.output.constraints,
        "conflicts": result.output.conflicts,
        "missing_acceptance_criteria": result.output.missing_acceptance_criteria,
        "possible_duplicates": result.output.possible_duplicates,
        "notes": result.output.notes,
        "execution_id": result.execution_id,
        "needs_review": result.needs_review,
        "note": "All extracted requirements are drafts. Review and approve each one.",
    }


@router.patch("/requirements/{requirement_id}")
def patch_requirement(requirement_id: str, body: RequirementPatch, session: SessionDep,
                      actor: ActorDep, project_id: str = Query(...)) -> Requirement:
    requirement = require_in_project(session, Requirement, requirement_id, project_id,
                                     "Requirement")
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(requirement, key, value)
    requirement.updated_at = datetime.now().astimezone()
    session.add(requirement)
    record(session, "requirement.updated", project_id=project_id,
           resource_type="requirement", resource_id=requirement.id, actor_id=actor,
           metadata={"fields": list(body.model_dump(exclude_unset=True))})
    return requirement


@router.post("/requirements/{requirement_id}/approve")
def approve_requirement(requirement_id: str, session: SessionDep, actor: ActorDep,
                        project_id: str = Query(...)) -> Requirement:
    requirement = require_in_project(session, Requirement, requirement_id, project_id,
                                     "Requirement")
    if not (requirement.acceptance_criteria or []):
        raise Conflict(
            "This requirement has no acceptance criteria, so there is nothing to verify. "
            "Add at least one before approving."
        )
    requirement.status = RequirementStatus.approved
    requirement.approved_by = actor
    requirement.approved_at = datetime.now().astimezone()
    requirement.updated_at = requirement.approved_at
    session.add(requirement)
    record(session, "requirement.approved", project_id=project_id,
           resource_type="requirement", resource_id=requirement.id, actor_id=actor)
    return requirement


@router.get("/projects/{project_id}/traceability")
def traceability(project_id: str, session: SessionDep,
                 include_orphans: bool = True) -> dict[str, Any]:
    require_project(session, project_id)
    matrix = coverage_matrix(session, project_id)
    matrix["readiness"] = requirement_readiness(session, project_id)
    if include_orphans:
        matrix["orphan_test_cases"] = orphan_test_cases(session, project_id)
    return matrix
