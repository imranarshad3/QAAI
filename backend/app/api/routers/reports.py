"""Reports, analytics and exports. Every figure comes from the database."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query, Response
from sqlmodel import select

from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import ReportIn
from app.audit import record
from app.models import Report, TestRun
from app.services import reports as report_service
from app.services.traceability import (
    coverage_matrix,
    orphan_test_cases,
    requirement_readiness,
    run_stats,
)

router = APIRouter(tags=["reports"])


@router.get("/projects/{project_id}/analytics")
def analytics(project_id: str, session: SessionDep, days: int = 30) -> dict[str, Any]:
    """Dashboard figures. Returns no chart data it cannot back with rows."""
    require_project(session, project_id)
    matrix = coverage_matrix(session, project_id)
    cutoff = datetime.now().astimezone() - timedelta(days=days)
    recent = [run for run in run_stats(session, project_id, limit=200)
              if datetime.fromisoformat(run["queued_at"]) >= cutoff]

    # The trend is bucketed here from real per-run tallies; no interpolation,
    # and a day with no runs simply has no bar.
    daily: dict[str, dict[str, Any]] = {}
    totals: dict[str, int] = {}
    results_total = 0
    for run in recent:
        day = str(run["queued_at"])[:10]
        bucket = daily.setdefault(day, {"date": day, "passed": 0, "failed": 0, "blocked": 0})
        for status, count in dict(run["results"]).items():
            results_total += count
            totals[status] = totals.get(status, 0) + count
            if status in bucket:
                bucket[status] += count

    passed = totals.get("passed", 0)
    return {
        "coverage": matrix["summary"],
        "runs": {
            "runs_total": len(recent),
            "results_total": results_total,
            "by_status": totals,
            "pass_rate": round(passed / results_total * 100, 1) if results_total else None,
            "daily": [daily[key] for key in sorted(daily)],
            "recent": recent[:20],
        },
        "readiness": requirement_readiness(session, project_id),
        "orphan_test_cases": orphan_test_cases(session, project_id),
        "days": days,
    }


@router.get("/projects/{project_id}/reports")
def list_reports(project_id: str, session: SessionDep) -> list[Report]:
    require_project(session, project_id)
    return list(session.exec(
        select(Report).where(Report.project_id == project_id)
        .order_by(Report.created_at.desc())  # type: ignore[attr-defined]
    ).all())


@router.post("/projects/{project_id}/reports", status_code=201)
async def create_report(project_id: str, body: ReportIn, session: SessionDep,
                        actor: ActorDep) -> Report:
    require_project(session, project_id)
    if body.run_id:
        require_in_project(session, TestRun, body.run_id, project_id, "Run")
    report = await report_service.generate(
        session, project_id, run_id=body.run_id, title=body.title, use_ai=body.use_ai
    )
    record(session, "report.created", project_id=project_id, resource_type="report",
           resource_id=report.id, actor_id=actor,
           metadata={"type": report.report_type, "narrative": report.generated_by_agent})
    return report


@router.get("/reports/{report_id}")
def get_report(report_id: str, session: SessionDep, project_id: str = Query(...)) -> Report:
    return require_in_project(session, Report, report_id, project_id, "Report")


@router.get("/reports/{report_id}/export")
def export_report(report_id: str, session: SessionDep, project_id: str = Query(...),
                  format: str = Query("html")) -> Response:
    report = require_in_project(session, Report, report_id, project_id, "Report")
    body, content_type, filename = report_service.render(report, format.lower())
    return Response(
        content=body, media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
