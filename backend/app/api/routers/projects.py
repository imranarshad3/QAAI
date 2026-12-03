"""Projects and environments."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import select

from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import (
    AuthorizeIn,
    EnvironmentIn,
    EnvironmentPatch,
    ProjectIn,
    ProjectPatch,
)
from app.audit import record
from app.browser.scope import host_matches, host_of, normalize_url, resolves_to_private
from app.enums import ProjectStatus
from app.models import Environment, Project

router = APIRouter(tags=["projects"])


def _apply(obj: Any, patch: Any) -> Any:
    for key, value in patch.model_dump(exclude_unset=True).items():
        setattr(obj, key, value)
    if hasattr(obj, "updated_at"):
        obj.updated_at = datetime.now().astimezone()
    return obj


@router.get("/projects")
def list_projects(session: SessionDep, include_archived: bool = False) -> list[Project]:
    statement = select(Project)
    if not include_archived:
        statement = statement.where(Project.status != ProjectStatus.archived)
    return list(session.exec(statement.order_by(Project.created_at.desc())).all())  # type: ignore[attr-defined]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, session: SessionDep, actor: ActorDep) -> Project:
    project = Project(**body.model_dump())
    session.add(project)
    session.flush()
    record(session, "project.created", project_id=project.id, resource_type="project",
           resource_id=project.id, actor_id=actor, metadata={"name": project.name})
    return project


@router.get("/projects/{project_id}")
def get_project(project_id: str, session: SessionDep) -> Project:
    return require_project(session, project_id)


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: ProjectPatch, session: SessionDep,
                  actor: ActorDep) -> Project:
    project = _apply(require_project(session, project_id), body)
    session.add(project)
    record(session, "project.updated", project_id=project.id, resource_type="project",
           resource_id=project.id, actor_id=actor,
           metadata={"fields": list(body.model_dump(exclude_unset=True))})
    return project


@router.delete("/projects/{project_id}", status_code=200)
def archive_project(project_id: str, session: SessionDep, actor: ActorDep) -> dict[str, str]:
    """Archive rather than delete: runs, evidence and findings stay auditable."""
    project = require_project(session, project_id)
    project.status = ProjectStatus.archived
    project.updated_at = datetime.now().astimezone()
    session.add(project)
    record(session, "project.archived", project_id=project.id, resource_type="project",
           resource_id=project.id, actor_id=actor)
    return {"id": project.id, "status": str(project.status),
            "note": "The project is archived. Its history is kept."}


# --- environments ---------------------------------------------------------

@router.get("/projects/{project_id}/environments")
def list_environments(project_id: str, session: SessionDep) -> list[Environment]:
    require_project(session, project_id)
    return list(session.exec(
        select(Environment).where(Environment.project_id == project_id)
        .order_by(Environment.created_at)  # type: ignore[arg-type]
    ).all())


@router.post("/projects/{project_id}/environments", status_code=201)
def create_environment(project_id: str, body: EnvironmentIn, session: SessionDep,
                       actor: ActorDep) -> Environment:
    require_project(session, project_id)
    data = body.model_dump()
    hosts = data.pop("allowed_hosts") or []
    base_host = host_of(data["base_url"])
    if base_host and base_host not in hosts:
        hosts.append(base_host)
    env = Environment(project_id=project_id, allowed_hosts=hosts, **data)
    session.add(env)
    session.flush()
    record(session, "environment.created", project_id=project_id,
           resource_type="environment", resource_id=env.id, actor_id=actor,
           metadata={"host": base_host, "allowed_hosts": hosts})
    return env


@router.patch("/environments/{environment_id}")
def patch_environment(environment_id: str, body: EnvironmentPatch, session: SessionDep,
                      actor: ActorDep, project_id: str = Query(...)) -> Environment:
    env = require_in_project(session, Environment, environment_id, project_id, "Environment")
    changes = body.model_dump(exclude_unset=True)
    env = _apply(env, body)
    # Changing the target invalidates the authorization that was given for it.
    if {"base_url", "allowed_hosts"} & set(changes):
        env.authorization_confirmed_at = None
        env.authorization_confirmed_by = ""
    session.add(env)
    record(session, "environment.updated", project_id=project_id,
           resource_type="environment", resource_id=env.id, actor_id=actor,
           metadata={"fields": list(changes),
                     "authorization_reset": bool({"base_url", "allowed_hosts"} & set(changes))})
    return env


@router.post("/environments/{environment_id}/authorize")
def authorize_environment(environment_id: str, body: AuthorizeIn, session: SessionDep,
                          actor: ActorDep, project_id: str = Query(...)) -> Environment:
    """Record explicit permission to test this target. Required before any run."""
    env = require_in_project(session, Environment, environment_id, project_id, "Environment")
    env.authorization_confirmed_at = datetime.now().astimezone()
    env.authorization_confirmed_by = actor
    env.updated_at = env.authorization_confirmed_at
    session.add(env)
    record(session, "environment.authorized", project_id=project_id,
           resource_type="environment", resource_id=env.id, actor_id=actor,
           metadata={"statement": body.statement, "allowed_hosts": env.allowed_hosts})
    return env


@router.post("/environments/{environment_id}/connection-check")
async def connection_check(environment_id: str, session: SessionDep,
                           project_id: str = Query(...)) -> dict[str, Any]:
    """One HEAD/GET against the base URL, inside the allowlist. No browser."""
    import httpx

    env = require_in_project(session, Environment, environment_id, project_id, "Environment")
    url = normalize_url(env.base_url)
    host = host_of(url)
    allowed = frozenset(h.lower() for h in env.allowed_hosts)

    if not host_matches(host, allowed):
        return {"reachable": False, "host": host,
                "detail": "The base URL host is not in the environment's allowlist."}
    private = resolves_to_private(host)
    if private and env.environment_type not in ("local", "staging"):
        return {"reachable": False, "host": host,
                "detail": "This host resolves to a private address but the environment "
                          "is not marked local or staging."}

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            response = await client.get(url, headers={"Accept": "text/html"})
    except httpx.HTTPError as exc:
        return {"reachable": False, "host": host,
                "detail": f"Could not connect ({type(exc).__name__})."}

    location = response.headers.get("location", "")
    redirect_host = host_of(location) if location else ""
    return {
        "reachable": response.status_code < 500,
        "status_code": response.status_code,
        "host": host,
        "resolves_private": private,
        "redirect_host": redirect_host,
        "redirect_in_scope": host_matches(redirect_host, allowed) if redirect_host else None,
        "authorized": env.is_authorized,
        "detail": "Reachable." if response.status_code < 400
                  else f"Responded with HTTP {response.status_code}.",
    }
