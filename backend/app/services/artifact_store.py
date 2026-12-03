"""Artifact rows and the files behind them.

Paths are stored relative to `data_dir` so the data directory can move between
machines, and resolution is guarded so a stored path can never be used to read
outside it (API_SPECIFICATION.md: do not expose filesystem paths).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlmodel import Session

from app.config import get_settings
from app.enums import ArtifactType
from app.errors import NotFound
from app.models import Artifact

CONTENT_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".json": "application/json", ".txt": "text/plain",
    ".html": "text/html", ".md": "text/markdown", ".csv": "text/csv",
    ".zip": "application/zip", ".webm": "video/webm", ".pdf": "application/pdf",
}


def under_data_dir(path: Path) -> bool:
    try:
        path.resolve().relative_to(get_settings().data_dir.resolve())
        return True
    except ValueError:
        return False


def save_artifact(session: Session, path: Path, *, project_id: str,
                  artifact_type: ArtifactType, run_id: str | None = None,
                  test_result_id: str | None = None, exploration_id: str | None = None,
                  finding_id: str | None = None,
                  label: str = "", meta: dict[str, Any] | None = None) -> Artifact:
    settings = get_settings()
    artifact = Artifact(
        project_id=project_id, run_id=run_id, test_result_id=test_result_id,
        exploration_id=exploration_id, finding_id=finding_id,
        artifact_type=artifact_type,
        storage_path=str(path.resolve().relative_to(settings.data_dir.resolve()))
        if under_data_dir(path) else str(path),
        content_type=CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        size_bytes=path.stat().st_size if path.exists() else 0,
        label=label, meta=meta or {},
    )
    session.add(artifact)
    session.flush()
    return artifact


def resolve_path(artifact: Artifact) -> Path:
    """Absolute path of an artifact's file, or raise if it is gone or out of bounds."""
    root = get_settings().data_dir.resolve()
    stored = Path(artifact.storage_path)
    path = (stored if stored.is_absolute() else root / stored).resolve()
    if not under_data_dir(path):
        # An absolute path outside the data directory is not served: a stored path
        # must never become a way to read arbitrary files.
        raise NotFound("Artifact file", artifact.id)
    if not path.is_file():
        raise NotFound("Artifact file", artifact.id)
    return path
