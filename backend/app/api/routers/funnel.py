"""Customer drop-off / funnel (Step 0 foundation).

Definitions can be created, listed, edited and deleted now. Real funnel data
comes from GA4 (Step 2, not built yet): until a GA4 credential is connected,
summary/trend/exits say so plainly instead of inventing numbers.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlmodel import select

from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import FunnelIn, FunnelPatch
from app.audit import record
from app.errors import ValidationFailed
from app.models import FunnelDefinition, FunnelStepDaily, PageExitDaily

router = APIRouter(tags=["funnel"])

GA4_NOT_CONNECTED = {
    "ga4_connected": False,
    "message": "No GA4 data yet. Connect GA4 (Step 2) to see where customers "
               "leave the site. Funnel definitions below are saved and ready.",
}


def _steps(body_steps: list[Any]) -> list[dict[str, Any]]:
    out = []
    for i, step in enumerate(body_steps, start=1):
        out.append({"step_no": i, "label": step.label,
                    "page_path": step.page_path, "match_type": step.match_type})
    return out


@router.get("/projects/{project_id}/funnels")
def list_funnels(project_id: str, session: SessionDep) -> list[FunnelDefinition]:
    require_project(session, project_id)
    return list(session.exec(
        select(FunnelDefinition).where(FunnelDefinition.project_id == project_id)
        .order_by(FunnelDefinition.created_at)  # type: ignore[attr-defined]
    ).all())


@router.post("/projects/{project_id}/funnels", status_code=201)
def create_funnel(project_id: str, body: FunnelIn, session: SessionDep,
                  actor: ActorDep) -> FunnelDefinition:
    require_project(session, project_id)
    if body.environment_id:
        from app.models import Environment
        require_in_project(session, Environment, body.environment_id, project_id,
                           "Environment")
    if body.is_default:
        for other in session.exec(
                select(FunnelDefinition).where(
                    FunnelDefinition.project_id == project_id,
                    FunnelDefinition.is_default == True)).all():  # noqa: E712
            other.is_default = False
    funnel = FunnelDefinition(
        project_id=project_id, environment_id=body.environment_id, name=body.name,
        steps=_steps(body.steps), is_default=body.is_default)
    session.add(funnel)
    session.flush()
    record(session, "funnel.created", project_id=project_id,
           resource_type="funnel_definition", resource_id=funnel.id, actor_id=actor,
           metadata={"name": body.name, "steps": len(body.steps)})
    return funnel


@router.put("/funnels/{funnel_id}")
def update_funnel(funnel_id: str, body: FunnelPatch, session: SessionDep,
                  project_id: str, actor: ActorDep) -> FunnelDefinition:
    funnel = require_in_project(session, FunnelDefinition, funnel_id, project_id,
                                "Funnel")
    if body.name is not None:
        funnel.name = body.name
    if body.steps is not None:
        # Changing steps does not rewrite history: old daily rows stay tied
        # to this funnel id and date, and the new definition applies going
        # forward from the next sync.
        funnel.steps = _steps(body.steps)
    if body.is_default is not None:
        funnel.is_default = body.is_default
    funnel.updated_at = datetime.now(UTC)
    session.flush()
    record(session, "funnel.updated", project_id=project_id,
           resource_type="funnel_definition", resource_id=funnel.id, actor_id=actor,
           metadata={})
    return funnel


@router.delete("/funnels/{funnel_id}", status_code=204)
def delete_funnel(funnel_id: str, session: SessionDep, project_id: str,
                  actor: ActorDep) -> None:
    funnel = require_in_project(session, FunnelDefinition, funnel_id, project_id,
                                "Funnel")
    for row in session.exec(
            select(FunnelStepDaily).where(FunnelStepDaily.funnel_id == funnel.id)).all():
        session.delete(row)
    session.delete(funnel)
    record(session, "funnel.deleted", project_id=project_id,
           resource_type="funnel_definition", resource_id=funnel.id, actor_id=actor,
           metadata={})


@router.get("/projects/{project_id}/funnels/{funnel_id}/summary")
def funnel_summary(project_id: str, funnel_id: str, session: SessionDep,
                   days: int = 30) -> dict[str, Any]:
    funnel = require_in_project(session, FunnelDefinition, funnel_id, project_id,
                                "Funnel")
    rows = session.exec(
        select(FunnelStepDaily).where(FunnelStepDaily.funnel_id == funnel.id)
    ).all()
    if not rows:
        return {"funnel": funnel, "days": days, "steps": [], **GA4_NOT_CONNECTED}
    steps: dict[int, dict[str, Any]] = {}
    for row in rows:
        step = steps.setdefault(row.step_no, {
            "step_no": row.step_no, "step_label": row.step_label,
            "page_path": row.page_path, "users": 0, "sessions": 0,
            "drop_off_count": 0})
        step["users"] += row.users
        step["sessions"] += row.sessions
        step["drop_off_count"] += row.drop_off_count
    ordered = [steps[k] for k in sorted(steps)]
    for i, step in enumerate(ordered):
        if i == 0:
            step["conversion_from_previous"] = None
            step["drop_off_rate"] = None
        else:
            prev = ordered[i - 1]["users"]
            step["conversion_from_previous"] = (
                round(step["users"] / prev * 100, 1) if prev else None)
            step["drop_off_rate"] = (
                round((prev - step["users"]) / prev * 100, 1) if prev else None)
    biggest = None
    if len(ordered) > 1:
        biggest = max(ordered[1:], key=lambda s: s["drop_off_rate"] or 0)
    return {"funnel": funnel, "days": days, "steps": ordered,
            "biggest_drop": biggest, "ga4_connected": True}


@router.get("/projects/{project_id}/funnels/{funnel_id}/trend")
def funnel_trend(project_id: str, funnel_id: str, session: SessionDep,
                 days: int = 30) -> dict[str, Any]:
    require_in_project(session, FunnelDefinition, funnel_id, project_id, "Funnel")
    rows = session.exec(
        select(FunnelStepDaily).where(FunnelStepDaily.funnel_id == funnel_id)).all()
    if not rows:
        return {"days": days, "daily": [], **GA4_NOT_CONNECTED}
    by_day: dict[str, dict[str, int]] = {}
    for row in rows:
        by_day.setdefault(row.date, {})[row.step_no] = row.users
    daily = []
    for date in sorted(by_day):
        steps = by_day[date]
        first = steps.get(1, 0)
        last = steps.get(max(steps), 0)
        daily.append({"date": date, "first_step_users": first,
                      "last_step_users": last,
                      "conversion": round(last / first * 100, 1) if first else None})
    return {"days": days, "daily": daily, "ga4_connected": True}


@router.get("/projects/{project_id}/funnel/exits")
def exit_pages(project_id: str, session: SessionDep, days: int = 30,
               limit: int = 20) -> dict[str, Any]:
    require_project(session, project_id)
    rows = session.exec(
        select(PageExitDaily).where(PageExitDaily.project_id == project_id)
        .order_by(PageExitDaily.exits.desc())  # type: ignore[attr-defined]
        .limit(limit)
    ).all()
    if not rows:
        return {"days": days, "pages": [], **GA4_NOT_CONNECTED}
    return {"days": days, "ga4_connected": True,
            "pages": [{"page_path": r.page_path, "page_title": r.page_title,
                       "sessions": r.sessions, "exits": r.exits,
                       "exit_rate": r.exit_rate, "bounce_rate": r.bounce_rate}
                      for r in rows]}


@router.post("/projects/{project_id}/funnels/{funnel_id}/sync", status_code=202)
def funnel_sync(project_id: str, funnel_id: str, session: SessionDep,
                days: int = 30) -> dict[str, Any]:
    """Placeholder until Step 2. Refuses honestly instead of faking a sync."""
    require_in_project(session, FunnelDefinition, funnel_id, project_id, "Funnel")
    raise ValidationFailed(
        "GA4 is not connected yet. Add a GA4 Data API credential (Step 2) "
        "before syncing funnel data.")
