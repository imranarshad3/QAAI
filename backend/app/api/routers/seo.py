"""SEO insights: connection status, sync, summary, trend, pages, issues.

Every figure comes from stored rows. A sync with no PSI_API_KEY still runs
the self-crawl checks and says so; it never invents PageSpeed scores.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import select

from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import SeoConnectIn, SeoSyncIn
from app.audit import record
from app.config import get_settings
from app.errors import ValidationFailed
from app.models import (
    Environment,
    SeoConnection,
    SeoMetricDaily,
    SeoPageCheck,
    SeoSnapshot,
)
from app.services import seo as seo_service

router = APIRouter(tags=["seo"])

SOURCES = ("pagespeed", "gsc", "ga4", "self_crawl")


def _cutoff(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).date().isoformat()


@router.get("/projects/{project_id}/seo/status")
def seo_status(project_id: str, session: SessionDep) -> dict[str, Any]:
    require_project(session, project_id)
    rows = session.exec(
        select(SeoConnection).where(SeoConnection.project_id == project_id)
    ).all()
    by_source = {row.source: row for row in rows}
    return {
        "psi_configured": get_settings().psi_api_key is not None,
        "ga4_configured": False,  # Step 2: GA4 client not built yet.
        "connections": [
            {
                "source": source,
                "status": by_source[source].status if source in by_source else "not_connected",
                "site_url": by_source[source].site_url if source in by_source else "",
                "property_id": by_source[source].property_id if source in by_source else "",
                "last_sync_at": by_source[source].last_sync_at if source in by_source else None,
                "last_error": by_source[source].last_error if source in by_source else "",
            }
            for source in SOURCES
        ],
    }


@router.post("/projects/{project_id}/seo/connect", status_code=201)
def seo_connect(project_id: str, body: SeoConnectIn, session: SessionDep,
                actor: ActorDep) -> SeoConnection:
    require_project(session, project_id)
    conn = session.exec(
        select(SeoConnection).where(
            SeoConnection.project_id == project_id, SeoConnection.source == body.source)
    ).first()
    if conn is None:
        conn = SeoConnection(project_id=project_id, source=body.source)
        session.add(conn)
    conn.site_url = body.site_url
    conn.property_id = body.property_id
    # Only PageSpeed can be "connected" today: it needs just the env key.
    # GSC/GA4 need OAuth (Step 2/3), so they stay not_connected until then.
    if body.source == "pagespeed":
        conn.status = "connected" if get_settings().psi_api_key else "not_connected"
        if not get_settings().psi_api_key:
            conn.last_error = "PSI_API_KEY is not set in the server environment."
    elif body.source == "self_crawl":
        conn.status = "connected"
    else:
        conn.status = "not_connected"
        conn.last_error = f"{body.source.upper()} is not connected yet (needs OAuth)."
    conn.updated_at = datetime.now(UTC)
    session.flush()
    record(session, "seo.connect", project_id=project_id, resource_type="seo_connection",
           resource_id=conn.id, actor_id=actor, metadata={"source": body.source})
    return conn


@router.post("/projects/{project_id}/seo/sync", status_code=201)
async def seo_sync(project_id: str, body: SeoSyncIn, session: SessionDep,
                   actor: ActorDep) -> SeoSnapshot:
    require_project(session, project_id)
    urls = list(dict.fromkeys(body.urls))
    environment_id = body.environment_id
    if not urls:
        if not environment_id:
            env = session.exec(
                select(Environment).where(
                    Environment.project_id == project_id, Environment.active == True)  # noqa: E712
                .order_by(Environment.created_at)  # type: ignore[attr-defined]
            ).first()
            if env is not None:
                environment_id = env.id
        if environment_id:
            env = require_in_project(session, Environment, environment_id, project_id,
                                     "Environment")
            urls = seo_service.default_sync_urls(env.base_url)
    if not urls:
        raise ValidationFailed(
            "Give urls to check, or an environment_id (or an active environment) "
            "whose base URL supplies the default pages.")
    snapshot = await seo_service.run_seo_sync(
        session, project_id, urls,
        psi_api_key=get_settings().psi_api_key, environment_id=environment_id)
    record(session, "seo.sync", project_id=project_id, resource_type="seo_snapshot",
           resource_id=snapshot.id, actor_id=actor,
           metadata={"pages_checked": snapshot.pages_checked,
                     "pages_with_issues": snapshot.pages_with_issues})
    return snapshot


@router.get("/projects/{project_id}/seo/summary")
def seo_summary(project_id: str, session: SessionDep, days: int = 30) -> dict[str, Any]:
    require_project(session, project_id)
    latest = session.exec(
        select(SeoSnapshot).where(SeoSnapshot.project_id == project_id)
        .order_by(SeoSnapshot.captured_at.desc())  # type: ignore[attr-defined]
    ).first()
    metrics = session.exec(
        select(SeoMetricDaily).where(
            SeoMetricDaily.project_id == project_id,
            SeoMetricDaily.date >= _cutoff(days))
    ).all()
    issues_total = 0
    if latest is not None:
        pages = session.exec(
            select(SeoPageCheck).where(SeoPageCheck.snapshot_id == latest.id)).all()
        issues_total = sum(len(p.issues) for p in pages)
    clicks = sum(m.clicks or 0 for m in metrics)
    impressions = sum(m.impressions or 0 for m in metrics)
    sessions = sum(m.sessions or 0 for m in metrics)
    return {
        "latest_snapshot": latest,
        "days": days,
        "clicks": clicks,
        "impressions": impressions,
        "ctr": round(clicks / impressions * 100, 2) if impressions else None,
        "avg_position": (
            round(sum(m.avg_position or 0 for m in metrics if m.avg_position is not None)
                  / max(1, sum(1 for m in metrics if m.avg_position is not None)), 2)
            if any(m.avg_position is not None for m in metrics) else None),
        "sessions": sessions,
        "avg_mobile_score": latest.avg_mobile_score if latest else None,
        "avg_desktop_score": latest.avg_desktop_score if latest else None,
        "pages_checked": latest.pages_checked if latest else 0,
        "pages_with_issues": latest.pages_with_issues if latest else 0,
        "issues_total": issues_total,
        "gsc_connected": any(m.source == "gsc" for m in metrics),
    }


@router.get("/projects/{project_id}/seo/trend")
def seo_trend(project_id: str, session: SessionDep, days: int = 30) -> list[dict[str, Any]]:
    """Daily rows from SeoMetricDaily merged with snapshot PageSpeed averages.
    A day with no data has no row — never interpolated."""
    require_project(session, project_id)
    cutoff = _cutoff(days)
    metrics = session.exec(
        select(SeoMetricDaily).where(
            SeoMetricDaily.project_id == project_id, SeoMetricDaily.date >= cutoff)
    ).all()
    snapshots = session.exec(
        select(SeoSnapshot).where(
            SeoSnapshot.project_id == project_id,
            SeoSnapshot.captured_at >= datetime.fromisoformat(cutoff).replace(tzinfo=UTC))
    ).all()
    daily: dict[str, dict[str, Any]] = {}
    for m in metrics:
        row = daily.setdefault(m.date, {"date": m.date, "clicks": 0, "impressions": 0,
                                        "sessions": 0, "users": 0, "avg_position": None})
        row["clicks"] += m.clicks or 0
        row["impressions"] += m.impressions or 0
        row["sessions"] += m.sessions or 0
        row["users"] += m.users or 0
        if m.avg_position is not None:
            row["avg_position"] = m.avg_position
    by_day: dict[str, list[SeoSnapshot]] = defaultdict(list)
    for snap in snapshots:
        by_day[str(snap.captured_at.date())].append(snap)
    for date, snaps in by_day.items():
        row = daily.setdefault(date, {"date": date, "clicks": 0, "impressions": 0,
                                      "sessions": 0, "users": 0, "avg_position": None})
        mobiles = [s.avg_mobile_score for s in snaps if s.avg_mobile_score is not None]
        desktops = [s.avg_desktop_score for s in snaps if s.avg_desktop_score is not None]
        row["mobile_score"] = round(sum(mobiles) / len(mobiles), 1) if mobiles else None
        row["desktop_score"] = round(sum(desktops) / len(desktops), 1) if desktops else None
    return [daily[key] for key in sorted(daily)]


@router.get("/projects/{project_id}/seo/pages")
def seo_pages(project_id: str, session: SessionDep,
              snapshot_id: str | None = None, issue: str | None = None,
              limit: int = Query(100, ge=1, le=500)) -> list[SeoPageCheck]:
    require_project(session, project_id)
    if snapshot_id is None:
        latest = session.exec(
            select(SeoSnapshot).where(SeoSnapshot.project_id == project_id)
            .order_by(SeoSnapshot.captured_at.desc())  # type: ignore[attr-defined]
        ).first()
        if latest is None:
            return []
        snapshot_id = latest.id
    else:
        require_in_project(session, SeoSnapshot, snapshot_id, project_id, "SeoSnapshot")
    pages = list(session.exec(
        select(SeoPageCheck).where(SeoPageCheck.snapshot_id == snapshot_id)
        .order_by(SeoPageCheck.url)  # type: ignore[attr-defined]
        .limit(limit)
    ).all())
    if issue:
        pages = [p for p in pages
                 if any(i.get("code") == issue for i in (p.issues or []))]
    return pages


@router.get("/projects/{project_id}/seo/issues")
def seo_issues(project_id: str, session: SessionDep,
               snapshot_id: str | None = None) -> list[dict[str, Any]]:
    """Issues grouped by code, with count and example pages."""
    require_project(session, project_id)
    if snapshot_id is None:
        latest = session.exec(
            select(SeoSnapshot).where(SeoSnapshot.project_id == project_id)
            .order_by(SeoSnapshot.captured_at.desc())  # type: ignore[attr-defined]
        ).first()
        if latest is None:
            return []
        snapshot_id = latest.id
    pages = session.exec(
        select(SeoPageCheck).where(SeoPageCheck.snapshot_id == snapshot_id)).all()
    counts: Counter[str] = Counter()
    examples: dict[str, list[str]] = defaultdict(list)
    severities: dict[str, str] = {}
    messages: dict[str, str] = {}
    for page in pages:
        for item in page.issues or []:
            code = str(item.get("code", "unknown"))
            counts[code] += 1
            severities[code] = str(item.get("severity", "minor"))
            messages[code] = str(item.get("message", ""))
            if len(examples[code]) < 3:
                examples[code].append(page.url)
    return [{"code": code, "count": count, "severity": severities[code],
             "message": messages[code], "example_pages": examples[code]}
            for code, count in counts.most_common()]
