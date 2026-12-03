"""Visual baselines and comparisons.

VISUAL_REGRESSION.md. A baseline becomes the one tests compare against only
when a person approves it: nothing here promotes a baseline on its own, and an
approved baseline is never overwritten — a new capture becomes a new version.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import select

from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import BaselineApproveIn, BaselineIn, ComparisonIn
from app.audit import record
from app.browser.visual import classify, compare_images
from app.config import get_settings
from app.enums import ArtifactType
from app.errors import ValidationFailed
from app.models import Artifact, VisualBaseline, VisualComparison
from app.services.artifact_store import resolve_path, save_artifact

router = APIRouter(tags=["visual"])

BASELINE_KEY = ("route", "browser", "viewport", "device_scale_factor", "color_scheme", "locale")

_DIFF_TYPES = {
    "diff": ArtifactType.diff,
    "side_by_side": ArtifactType.side_by_side,
    "overlay": ArtifactType.overlay,
}


def _key_filter(statement: Any, baseline: VisualBaseline | BaselineIn) -> Any:
    """A baseline is identified by what was rendered, not by a name."""
    return statement.where(
        VisualBaseline.route == baseline.route,
        VisualBaseline.browser == baseline.browser,
        VisualBaseline.viewport == baseline.viewport,
        VisualBaseline.device_scale_factor == baseline.device_scale_factor,
        VisualBaseline.color_scheme == baseline.color_scheme,
        VisualBaseline.locale == baseline.locale,
    )


@router.get("/projects/{project_id}/visual-baselines")
def list_baselines(project_id: str, session: SessionDep,
                   environment_id: str | None = None,
                   route: str | None = None,
                   current_only: bool = True) -> list[VisualBaseline]:
    require_project(session, project_id)
    statement = select(VisualBaseline).where(VisualBaseline.project_id == project_id)
    if environment_id:
        statement = statement.where(VisualBaseline.environment_id == environment_id)
    if route:
        statement = statement.where(VisualBaseline.route == route)
    if current_only:
        statement = statement.where(VisualBaseline.is_current == True)  # noqa: E712
    return list(session.exec(
        statement.order_by(VisualBaseline.created_at.desc())  # type: ignore[attr-defined]
    ).all())


@router.post("/visual-baselines", status_code=201)
def create_baseline(body: BaselineIn, session: SessionDep, actor: ActorDep) -> dict[str, Any]:
    """Propose a baseline. It is not approved and not current until someone says so."""
    require_project(session, body.project_id)
    from app.models import Environment

    require_in_project(session, Environment, body.environment_id, body.project_id, "Environment")
    artifact = require_in_project(session, Artifact, body.artifact_id, body.project_id, "Artifact")
    resolve_path(artifact)  # 404 now rather than at comparison time

    previous = list(session.exec(
        _key_filter(
            select(VisualBaseline).where(
                VisualBaseline.project_id == body.project_id,
                VisualBaseline.environment_id == body.environment_id,
            ),
            body,
        ).order_by(VisualBaseline.version.desc())  # type: ignore[attr-defined]
    ).all())

    baseline = VisualBaseline(
        **body.model_dump(),
        version=(previous[0].version + 1) if previous else 1,
        is_approved=False,
        is_current=False,
    )
    session.add(baseline)
    session.flush()
    record(session, "visual.baseline_proposed", project_id=body.project_id,
           resource_type="visual_baseline", resource_id=baseline.id, actor_id=actor,
           metadata={"route": baseline.route, "version": baseline.version})
    return {
        "baseline": baseline,
        "note": "Proposed as version "
                f"{baseline.version}. Approve it to make it the comparison baseline; "
                "the currently approved baseline is untouched until then.",
    }


@router.get("/visual-baselines/{baseline_id}/history")
def baseline_history(baseline_id: str, session: SessionDep,
                     project_id: str = Query(...)) -> dict[str, Any]:
    baseline = require_in_project(session, VisualBaseline, baseline_id, project_id, "Baseline")
    versions = list(session.exec(
        _key_filter(
            select(VisualBaseline).where(
                VisualBaseline.project_id == project_id,
                VisualBaseline.environment_id == baseline.environment_id,
            ),
            baseline,
        ).order_by(VisualBaseline.version.desc())  # type: ignore[attr-defined]
    ).all())
    return {"baseline": baseline, "versions": versions}


@router.post("/visual-baselines/{baseline_id}/approve")
def approve_baseline(baseline_id: str, body: BaselineApproveIn, session: SessionDep,
                     actor: ActorDep, project_id: str = Query(...)) -> dict[str, Any]:
    """The only path by which a baseline becomes current. Old versions are kept."""
    baseline = require_in_project(session, VisualBaseline, baseline_id, project_id, "Baseline")
    if baseline.is_approved and baseline.is_current:
        return {"baseline": baseline, "note": "Already the current approved baseline."}

    superseded = [
        b for b in session.exec(
            _key_filter(
                select(VisualBaseline).where(
                    VisualBaseline.project_id == project_id,
                    VisualBaseline.environment_id == baseline.environment_id,
                    VisualBaseline.is_current == True,  # noqa: E712
                ),
                baseline,
            )
        ).all() if b.id != baseline.id
    ]
    for old in superseded:
        # Demoted, never deleted or overwritten: the history stays reviewable.
        old.is_current = False
        session.add(old)

    baseline.is_approved = True
    baseline.is_current = True
    baseline.approved_by = actor
    baseline.approved_at = datetime.now().astimezone()
    session.add(baseline)
    record(session, "visual.baseline_approved", project_id=project_id,
           resource_type="visual_baseline", resource_id=baseline.id, actor_id=actor,
           metadata={"route": baseline.route, "version": baseline.version,
                     "superseded": [b.id for b in superseded], "note": body.note})
    return {
        "baseline": baseline,
        "superseded": [b.id for b in superseded],
        "note": "Approved. Earlier versions are kept for history.",
    }


@router.post("/visual-comparisons", status_code=201)
def create_comparison(body: ComparisonIn, session: SessionDep,
                      actor: ActorDep) -> dict[str, Any]:
    """Compare a captured screenshot with an approved baseline."""
    require_project(session, body.project_id)
    baseline = require_in_project(session, VisualBaseline, body.baseline_id, body.project_id,
                                  "Baseline")
    if not (baseline.is_approved and baseline.is_current):
        raise ValidationFailed(
            "This baseline is not the approved current one. Approve it first, or compare "
            "against the approved baseline for this route."
        )
    current = require_in_project(session, Artifact, body.current_artifact_id, body.project_id,
                                 "Artifact")
    baseline_artifact = require_in_project(session, Artifact, baseline.artifact_id,
                                           body.project_id, "Baseline image")

    threshold = body.threshold if body.threshold is not None else baseline.diff_threshold
    out_dir: Path = get_settings().artifacts_dir / body.project_id / "visual" / baseline.id
    out_dir.mkdir(parents=True, exist_ok=True)
    result, paths = compare_images(
        resolve_path(baseline_artifact), resolve_path(current),
        masked_regions=baseline.masked_regions or [],
        output_dir=out_dir, artifact_stem=f"v{baseline.version}-{current.id[:8]}",
    )

    stored: dict[str, str] = {}
    for key, path in paths.items():
        artifact = save_artifact(
            session, path, project_id=body.project_id,
            artifact_type=_DIFF_TYPES[key], run_id=current.run_id,
            label=f"{key} {baseline.route}",
            meta={"baseline_id": baseline.id, "kind": key},
        )
        stored[key] = artifact.id

    comparison = VisualComparison(
        project_id=body.project_id, baseline_id=baseline.id, run_id=current.run_id,
        route=baseline.route,
        result=classify(result.diff_percentage, threshold,
                        size_mismatch=result.size_mismatch),
        diff_percentage=result.diff_percentage, diff_pixels=result.diff_pixels,
        threshold=threshold, current_artifact_id=current.id,
        diff_artifact_id=stored.get("diff"),
        side_by_side_artifact_id=stored.get("side_by_side"),
        overlay_artifact_id=stored.get("overlay"),
        affected_regions=result.affected_regions,
        meta={"notes": result.notes, "size_mismatch": result.size_mismatch,
              "baseline_version": baseline.version},
    )
    session.add(comparison)
    session.flush()
    record(session, "visual.compared", project_id=body.project_id,
           resource_type="visual_comparison", resource_id=comparison.id, actor_id=actor,
           metadata={"result": str(comparison.result),
                     "diff_percentage": comparison.diff_percentage})
    return {
        "comparison": comparison,
        "note": "A difference score is a signal, not a verdict. Review the diff before "
                "approving a new baseline.",
    }


@router.get("/projects/{project_id}/visual-comparisons")
def list_comparisons(project_id: str, session: SessionDep,
                     run_id: str | None = None,
                     route: str | None = None) -> list[VisualComparison]:
    require_project(session, project_id)
    statement = select(VisualComparison).where(VisualComparison.project_id == project_id)
    if run_id:
        statement = statement.where(VisualComparison.run_id == run_id)
    if route:
        statement = statement.where(VisualComparison.route == route)
    return list(session.exec(
        statement.order_by(VisualComparison.created_at.desc())  # type: ignore[attr-defined]
    ).all())


@router.get("/visual-comparisons/{comparison_id}")
def get_comparison(comparison_id: str, session: SessionDep,
                   project_id: str = Query(...)) -> dict[str, Any]:
    comparison = require_in_project(session, VisualComparison, comparison_id, project_id,
                                    "Comparison")
    baseline = session.get(VisualBaseline, comparison.baseline_id)
    return {
        "comparison": comparison,
        "baseline": baseline,
        "images": {
            "baseline_artifact_id": baseline.artifact_id if baseline else None,
            "current_artifact_id": comparison.current_artifact_id,
            "diff_artifact_id": comparison.diff_artifact_id,
            "side_by_side_artifact_id": comparison.side_by_side_artifact_id,
            "overlay_artifact_id": comparison.overlay_artifact_id,
        },
    }
