"""Serving stored evidence files.

A client only ever sees artifact ids. The filesystem path is resolved here and
never returned (API_SPECIFICATION.md: do not expose filesystem paths).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from sqlmodel import select

from app.api.deps import SessionDep, require_in_project, require_project
from app.enums import ArtifactType
from app.models import Artifact
from app.services.artifact_store import resolve_path

router = APIRouter(tags=["artifacts"])


def _public(artifact: Artifact) -> dict[str, Any]:
    return {
        "id": artifact.id, "artifact_type": artifact.artifact_type,
        "label": artifact.label, "content_type": artifact.content_type,
        "size_bytes": artifact.size_bytes, "run_id": artifact.run_id,
        "test_result_id": artifact.test_result_id, "finding_id": artifact.finding_id,
        "exploration_id": artifact.exploration_id, "meta": artifact.meta,
        "created_at": artifact.created_at,
        "url": f"/api/v1/artifacts/{artifact.id}/content?project_id={artifact.project_id}",
    }


@router.get("/projects/{project_id}/artifacts")
def list_artifacts(project_id: str, session: SessionDep,
                   run_id: str | None = None,
                   test_result_id: str | None = None,
                   finding_id: str | None = None,
                   exploration_id: str | None = None,
                   artifact_type: ArtifactType | None = None,
                   limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    require_project(session, project_id)
    statement = select(Artifact).where(Artifact.project_id == project_id)
    for field, value in (
        (Artifact.run_id, run_id), (Artifact.test_result_id, test_result_id),
        (Artifact.finding_id, finding_id), (Artifact.exploration_id, exploration_id),
        (Artifact.artifact_type, artifact_type),
    ):
        if value is not None:
            statement = statement.where(field == value)
    rows = session.exec(
        statement.order_by(Artifact.created_at.desc()).limit(limit)  # type: ignore[attr-defined]
    ).all()
    return [_public(a) for a in rows]


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, session: SessionDep,
                 project_id: str = Query(...)) -> dict[str, Any]:
    return _public(require_in_project(session, Artifact, artifact_id, project_id, "Artifact"))


@router.get("/artifacts/{artifact_id}/content")
def get_artifact_content(artifact_id: str, session: SessionDep,
                         project_id: str = Query(...),
                         download: bool = False) -> FileResponse:
    artifact = require_in_project(session, Artifact, artifact_id, project_id, "Artifact")
    path = resolve_path(artifact)
    return FileResponse(
        path, media_type=artifact.content_type or "application/octet-stream",
        # The stored filename is internal; the download name is built from the id.
        filename=f"{artifact.artifact_type}-{artifact.id[:8]}{path.suffix}"
        if download else None,
    )
