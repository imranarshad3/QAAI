"""Shared request dependencies.

Project ownership is enforced here so every project-scoped route gets the same
check. MVP runs single-user and local; `current_actor` is the seam where real
authentication plugs in (ACCEPTANCE_CRITERIA.md, production readiness).
"""

from __future__ import annotations

from typing import Annotated, TypeVar

from fastapi import Depends
from sqlmodel import Session, SQLModel

from app.db import get_session
from app.errors import NotFound
from app.models import Environment, Finding, Project

SessionDep = Annotated[Session, Depends(get_session)]

T = TypeVar("T", bound=SQLModel)

LOCAL_ACTOR = "local-owner"


def current_actor() -> str:
    """Single local owner for the MVP. Replace with real auth before exposing."""
    return LOCAL_ACTOR


ActorDep = Annotated[str, Depends(current_actor)]


def get_or_404[T: SQLModel](session: Session, model: type[T], obj_id: str,
                            label: str | None = None) -> T:
    obj = session.get(model, obj_id)
    if obj is None:
        raise NotFound(label or model.__name__, obj_id)
    return obj


def require_project(session: Session, project_id: str) -> Project:
    return get_or_404(session, Project, project_id, "Project")


def require_in_project[T: SQLModel](
    session: Session, model: type[T], obj_id: str, project_id: str, label: str | None = None
) -> T:
    """Fetch a record and reject it if it belongs to a different project.

    Returns 404 rather than 403 so a wrong project id cannot be used to probe
    which record ids exist (DATA_MODEL.md: prevent cross-project access).
    """
    obj = get_or_404(session, model, obj_id, label)
    if getattr(obj, "project_id", None) != project_id:
        raise NotFound(label or model.__name__, obj_id)
    return obj


def require_authorized_environment(session: Session, environment_id: str,
                                   project_id: str | None = None) -> Environment:
    """Browser work is refused unless the environment is explicitly authorized."""
    from app.errors import ApprovalRequired

    env = get_or_404(session, Environment, environment_id, "Environment")
    if project_id is not None and env.project_id != project_id:
        raise NotFound("Environment", environment_id)
    if env.authorization_confirmed_at is None:
        raise ApprovalRequired(
            "This environment has not been authorized for testing. Confirm authorization "
            "before running browser tests.",
            details=[{"environment_id": env.id, "base_url": env.base_url}],
        )
    if not env.active:
        raise ApprovalRequired("This environment is inactive.")
    return env


def require_finding(session: Session, finding_id: str) -> Finding:
    return get_or_404(session, Finding, finding_id, "Finding")
