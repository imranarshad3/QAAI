"""Test cases, AI generation and suites."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlmodel import select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.api.deps import ActorDep, SessionDep, require_in_project, require_project
from app.api.schemas import GenerateCasesIn, SuiteIn, TestCaseIn, TestCasePatch
from app.audit import record
from app.enums import AgentType, AutomationStatus, TestCaseStatus, TestType, coerce_priority
from app.errors import ValidationFailed
from app.models import (
    Environment,
    Exploration,
    Requirement,
    RequirementTestLink,
    TestCase,
    TestSuite,
    TestSuiteCase,
)

router = APIRouter(tags=["test-cases"])

# AI-written automation is a candidate until a person approves it, so a generated
# case can never be executed by a browser without review.
GENERATED_AUTOMATION = AutomationStatus.manual


@router.get("/projects/{project_id}/test-cases")
def list_cases(project_id: str, session: SessionDep,
               test_type: TestType | None = None,
               status: TestCaseStatus | None = None,
               automation_status: AutomationStatus | None = None,
               tag: str | None = None) -> list[TestCase]:
    require_project(session, project_id)
    statement = select(TestCase).where(TestCase.project_id == project_id)
    if test_type is not None:
        statement = statement.where(TestCase.test_type == test_type)
    if status is not None:
        statement = statement.where(TestCase.status == status)
    if automation_status is not None:
        statement = statement.where(TestCase.automation_status == automation_status)
    rows = list(session.exec(statement.order_by(TestCase.created_at.desc())).all())  # type: ignore[attr-defined]
    if tag:
        rows = [r for r in rows if tag in (r.tags or [])]
    return rows


def _link_requirements(session: Any, project_id: str, case_id: str,
                       requirement_ids: list[str]) -> list[str]:
    linked: list[str] = []
    for requirement_id in dict.fromkeys(requirement_ids):
        requirement = session.get(Requirement, requirement_id)
        if requirement is None or requirement.project_id != project_id:
            continue
        session.add(RequirementTestLink(
            project_id=project_id, requirement_id=requirement_id, test_case_id=case_id,
        ))
        linked.append(requirement_id)
    return linked


@router.post("/projects/{project_id}/test-cases", status_code=201)
def create_case(project_id: str, body: TestCaseIn, session: SessionDep,
                actor: ActorDep) -> TestCase:
    require_project(session, project_id)
    data = body.model_dump()
    requirement_ids = data.pop("requirement_ids")
    case = TestCase(project_id=project_id, **data)
    session.add(case)
    session.flush()
    linked = _link_requirements(session, project_id, case.id, requirement_ids)
    record(session, "test_case.created", project_id=project_id, resource_type="test_case",
           resource_id=case.id, actor_id=actor,
           metadata={"steps": len(case.steps or []), "linked_requirements": len(linked)})
    return case


@router.get("/test-cases/{test_case_id}")
def get_case(test_case_id: str, session: SessionDep,
             project_id: str = Query(...)) -> dict[str, Any]:
    case = require_in_project(session, TestCase, test_case_id, project_id, "Test case")
    links = session.exec(
        select(RequirementTestLink).where(RequirementTestLink.test_case_id == case.id)
    ).all()
    return {"test_case": case, "requirement_ids": [link.requirement_id for link in links]}


@router.patch("/test-cases/{test_case_id}")
def patch_case(test_case_id: str, body: TestCasePatch, session: SessionDep, actor: ActorDep,
               project_id: str = Query(...)) -> TestCase:
    case = require_in_project(session, TestCase, test_case_id, project_id, "Test case")
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(case, key, value)
    # A result pins the version it ran, so any edit must advance it.
    case.version += 1
    case.updated_at = datetime.now().astimezone()
    if "steps" in changes or "expected_results" in changes:
        case.approved_by = ""
        case.approved_at = None
    session.add(case)
    record(session, "test_case.updated", project_id=project_id, resource_type="test_case",
           resource_id=case.id, actor_id=actor,
           metadata={"fields": list(changes), "version": case.version})
    return case


@router.post("/projects/{project_id}/test-cases/generate")
async def generate_cases(project_id: str, body: GenerateCasesIn, session: SessionDep,
                         actor: ActorDep) -> dict[str, Any]:
    """Design test cases from approved requirements or an exploration.

    Generated cases are saved as drafts and marked manual. A person approves and
    marks them automated before any browser runs them.
    """
    require_project(session, project_id)

    requirements: list[Requirement] = []
    for requirement_id in body.requirement_ids:
        requirements.append(
            require_in_project(session, Requirement, requirement_id, project_id,
                               "Requirement")
        )
    exploration: Exploration | None = None
    if body.exploration_id:
        exploration = require_in_project(session, Exploration, body.exploration_id,
                                         project_id, "Exploration")
    if not requirements and exploration is None:
        raise ValidationFailed(
            "Give at least one requirement id or an exploration id to design tests from."
        )

    import json

    context: dict[str, Any] = {
        "requirements": [{
            "key": r.external_key, "title": r.title, "description": r.description,
            "acceptance_criteria": r.acceptance_criteria, "priority": str(r.priority),
            "risk_score": r.risk_score,
        } for r in requirements],
        "requested_types": [str(t) for t in body.test_types],
        "max_cases": body.max_cases,
        "notes": body.notes,
    }
    if exploration is not None:
        context["explored_pages"] = exploration.page_inventory[:40]
        context["explored_interactions"] = exploration.interaction_inventory[:40]

    # Generated navigate steps need a real target: the project's authorized
    # environment. Without it the model invents a URL (live: https://example.test),
    # which the runner then refuses as out of scope.
    authorized_env: Environment | None = None
    for env in session.exec(
        select(Environment).where(
            Environment.project_id == project_id,
            Environment.active == True,  # noqa: E712 - SQLAlchemy boolean column
        ).order_by(Environment.created_at)
    ).all():
        if env.is_authorized:
            authorized_env = env
            break
    context["base_url"] = authorized_env.base_url if authorized_env else None
    if authorized_env is not None:
        url_guidance = (
            f"The project's site is at {authorized_env.base_url}. Every navigate step "
            "must use exactly this URL (plus a path if needed); never invent another URL."
        )
    else:
        url_guidance = (
            "No environment is authorized for this project yet, so do not invent a site "
            "URL: use a manual step describing where to start instead of a navigate step "
            "with a made-up URL."
        )

    try:
        result = await run_agent(
            session, AgentType.test_designer, project_id=project_id,
            input_summary=f"{len(requirements)} requirement(s), "
                          f"exploration={bool(exploration)}",
            user_prompt=(
                f"Design at most {body.max_cases} concrete, executable test cases from "
                "this material. Each step must use one of the allowed actions and a "
                "target a tester could find on the page. Use value_ref with synthetic "
                "test data for any input; never write a real credential. "
                f"{url_guidance}\n\n"
                + untrusted("test-design-context", json.dumps(context, indent=2))
            ),
        )
    except AgentFailed as exc:
        raise ValidationFailed(
            f"Test design did not produce usable output. Nothing was saved. ({exc})"
        ) from exc

    key_to_requirement = {r.external_key: r for r in requirements if r.external_key}
    created: list[TestCase] = []
    for item in result.output.test_cases:
        case = TestCase(
            project_id=project_id, title=item.title, description=item.description,
            test_type=_as_test_type(item.type), priority=coerce_priority(item.priority),
            risk=item.risk,
            preconditions=item.preconditions,
            steps=[s.model_dump() for s in item.steps],
            expected_results=item.expected_results,
            test_data=dict(item.test_data), tags=item.tags,
            automation_status=GENERATED_AUTOMATION,
            status=TestCaseStatus.draft,
            estimated_duration_s=item.estimated_duration_s,
            generated_by_agent=True,
        )
        session.add(case)
        session.flush()
        matched = [
            key_to_requirement[key].id for key in item.requirement_keys
            if key in key_to_requirement
        ]
        _link_requirements(session, project_id, case.id, matched)
        created.append(case)

    record(session, "test_case.generated", project_id=project_id, resource_type="test_case",
           resource_id="", actor_id=actor,
           metadata={"created": len(created), "execution_id": result.execution_id,
                     "needs_review": result.needs_review})

    return {
        "created": len(created),
        "test_cases": created,
        "notes": result.output.notes,
        "execution_id": result.execution_id,
        "needs_review": result.needs_review,
        "note": (
            "Generated cases are drafts marked manual. Review each one, then set it to "
            "automated if you want the browser to run it."
        ),
    }


def _as_test_type(value: str) -> TestType:
    try:
        return TestType(value.strip().lower())
    except ValueError:
        return TestType.functional


# --- suites ---------------------------------------------------------------

@router.get("/projects/{project_id}/suites")
def list_suites(project_id: str, session: SessionDep) -> list[dict[str, Any]]:
    require_project(session, project_id)
    suites = session.exec(
        select(TestSuite).where(TestSuite.project_id == project_id)
        .order_by(TestSuite.created_at)  # type: ignore[arg-type]
    ).all()
    out: list[dict[str, Any]] = []
    for suite in suites:
        links = session.exec(
            select(TestSuiteCase).where(TestSuiteCase.suite_id == suite.id)
            .order_by(TestSuiteCase.sort_order)  # type: ignore[arg-type]
        ).all()
        out.append({"suite": suite, "test_case_ids": [link.test_case_id for link in links]})
    return out


@router.post("/projects/{project_id}/suites", status_code=201)
def create_suite(project_id: str, body: SuiteIn, session: SessionDep,
                 actor: ActorDep) -> dict[str, Any]:
    require_project(session, project_id)
    data = body.model_dump()
    case_ids = data.pop("test_case_ids")
    suite = TestSuite(project_id=project_id, **data)
    session.add(suite)
    session.flush()

    added: list[str] = []
    for order, case_id in enumerate(dict.fromkeys(case_ids)):
        case = session.get(TestCase, case_id)
        if case is None or case.project_id != project_id:
            continue
        session.add(TestSuiteCase(suite_id=suite.id, test_case_id=case_id, sort_order=order))
        added.append(case_id)

    record(session, "suite.created", project_id=project_id, resource_type="test_suite",
           resource_id=suite.id, actor_id=actor,
           metadata={"cases": len(added), "is_regression": suite.is_regression})
    return {"suite": suite, "test_case_ids": added,
            "skipped": [c for c in case_ids if c not in added]}


@router.put("/suites/{suite_id}/cases")
def set_suite_cases(suite_id: str, body: SuiteIn, session: SessionDep, actor: ActorDep,
                    project_id: str = Query(...)) -> dict[str, Any]:
    """Replace a suite's membership. Name and flags come along in the same body."""
    suite = require_in_project(session, TestSuite, suite_id, project_id, "Suite")
    suite.name = body.name
    suite.description = body.description
    suite.is_regression = body.is_regression
    session.add(suite)

    for link in session.exec(
        select(TestSuiteCase).where(TestSuiteCase.suite_id == suite.id)
    ).all():
        session.delete(link)

    added: list[str] = []
    for order, case_id in enumerate(dict.fromkeys(body.test_case_ids)):
        case = session.get(TestCase, case_id)
        if case is None or case.project_id != project_id:
            continue
        session.add(TestSuiteCase(suite_id=suite.id, test_case_id=case_id, sort_order=order))
        added.append(case_id)

    record(session, "suite.updated", project_id=project_id, resource_type="test_suite",
           resource_id=suite.id, actor_id=actor, metadata={"cases": len(added)})
    return {"suite": suite, "test_case_ids": added}
