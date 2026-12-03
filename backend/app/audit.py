"""Audit trail. Metadata is redacted before it is persisted."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from app.models import AuditEvent
from app.redaction import redact


def record(
    session: Session,
    action: str,
    *,
    project_id: str | None = None,
    resource_type: str = "",
    resource_id: str = "",
    actor_id: str | None = "local-owner",
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        project_id=project_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_redacted=redact(metadata or {}),
    )
    session.add(event)
    return event
