"""The eleven agents: one runner, one registry entry each.

AI_AGENTS.md. An agent is a (system prompt, output contract) pair. The runner
owns validation, one constrained repair attempt, timeouts, retry/fallback and
the AgentExecution audit row, so none of that is duplicated eleven times.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from app.ai import prompts
from app.ai.base import AIError, AIErrorCode
from app.ai.contracts import (
    AccessibilityReportOut,
    ApiTestPlanOut,
    DefectDraftOut,
    ExecutionPlanOut,
    ExplorationAnalysisOut,
    FixPromptOut,
    FixVerificationOut,
    ReportNarrativeOut,
    RequirementsAnalysisOut,
    TestDesignOut,
    TestPlanOut,
    VisualAnalysisOut,
)
from app.ai.jsonx import extract_json
from app.ai.router import call_with_routing, resolve_route
from app.enums import AgentStatus, AgentType
from app.models import AgentExecution
from app.redaction import redact_text

log = logging.getLogger("verity.agents")

T = TypeVar("T", bound=BaseModel)


@dataclass(slots=True)
class AgentSpec[T: BaseModel]:
    agent_type: AgentType
    system_prompt: str
    output_model: type[T]
    description: str


REGISTRY: dict[AgentType, AgentSpec[Any]] = {
    AgentType.requirements_analyst: AgentSpec(
        AgentType.requirements_analyst, prompts.REQUIREMENTS_ANALYST,
        RequirementsAnalysisOut,
        "Extracts atomic requirements and acceptance criteria from documentation.",
    ),
    AgentType.test_planner: AgentSpec(
        AgentType.test_planner, prompts.TEST_PLANNER, TestPlanOut,
        "Produces a risk-prioritised test plan from approved requirements.",
    ),
    AgentType.test_designer: AgentSpec(
        AgentType.test_designer, prompts.TEST_DESIGNER, TestDesignOut,
        "Turns requirements into executable test cases with steps and assertions.",
    ),
    AgentType.website_explorer: AgentSpec(
        AgentType.website_explorer, prompts.WEBSITE_EXPLORER, ExplorationAnalysisOut,
        "Interprets a captured page inventory and suggests tests.",
    ),
    AgentType.browser_execution: AgentSpec(
        AgentType.browser_execution, prompts.BROWSER_EXECUTION, ExecutionPlanOut,
        "Resolves selectors for already-approved steps.",
    ),
    AgentType.accessibility_specialist: AgentSpec(
        AgentType.accessibility_specialist, prompts.ACCESSIBILITY_SPECIALIST,
        AccessibilityReportOut,
        "Reviews captured DOM and accessibility-tree data for common issues.",
    ),
    AgentType.api_specialist: AgentSpec(
        AgentType.api_specialist, prompts.API_SPECIALIST, ApiTestPlanOut,
        "Designs non-destructive API contract and validation tests.",
    ),
    AgentType.visual_qa: AgentSpec(
        AgentType.visual_qa, prompts.VISUAL_QA, VisualAnalysisOut,
        "Classifies a visual difference as meaningful or dynamic noise.",
    ),
    AgentType.defect_triage: AgentSpec(
        AgentType.defect_triage, prompts.DEFECT_TRIAGE, DefectDraftOut,
        "Drafts a defect report from a failed test and its evidence.",
    ),
    AgentType.fix_verification: AgentSpec(
        AgentType.fix_verification, prompts.FIX_VERIFICATION, FixVerificationOut,
        "Compares a re-run against the original failure and returns a verdict.",
    ),
    AgentType.report_writer: AgentSpec(
        AgentType.report_writer, prompts.REPORT_WRITER, ReportNarrativeOut,
        "Writes an accurate report narrative from supplied metrics.",
    ),
}

# Not one of the eleven roles; a small text helper that reuses the same runner.
FIX_PROMPT_SPEC = AgentSpec(
    AgentType.defect_triage, prompts.FIX_PROMPT_WRITER, FixPromptOut,
    "Generates Claude Code and ChatGPT fix prompts for a finding.",
)


@dataclass(slots=True)
class AgentResult[T: BaseModel]:
    output: T
    execution_id: str
    provider: str
    model: str
    needs_review: bool
    warnings: list[str]


class AgentFailed(Exception):
    """Agent could not produce valid output. Carries the audit row id."""

    def __init__(self, message: str, *, code: str = "AGENT_FAILED", execution_id: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.execution_id = execution_id


async def run_agent(
    session: Session,
    agent_type: AgentType,
    *,
    user_prompt: str,
    project_id: str | None = None,
    run_id: str | None = None,
    exploration_id: str | None = None,
    input_summary: str = "",
    spec: AgentSpec[Any] | None = None,
) -> AgentResult[Any]:
    """Call an agent and return validated output, or raise AgentFailed.

    Writes an AgentExecution row either way so the orchestration timeline shows
    failures and retries, not just successes.
    """
    spec = spec or REGISTRY[agent_type]
    route = resolve_route(session, agent_type.value)
    schema = spec.output_model.model_json_schema()

    execution = AgentExecution(
        project_id=project_id,
        run_id=run_id,
        exploration_id=exploration_id,
        agent_type=agent_type,
        provider=route.provider,
        model=route.model,
        prompt_version=prompts.PROMPT_VERSION,
        status=AgentStatus.running,
        input_summary=redact_text(input_summary or "")[:2000],
    )
    session.add(execution)
    session.commit()
    session.refresh(execution)

    started = time.monotonic()
    warnings: list[str] = []

    def _finish(status: AgentStatus, *, output_summary: str = "", error_code: str = "",
                error_message: str = "", provider: str = "", model: str = "",
                attempt: int = 1, used_fallback: bool = False, repaired: bool = False,
                tokens_in: int | None = None, tokens_out: int | None = None) -> None:
        execution.status = status
        execution.output_summary = redact_text(output_summary)[:2000]
        execution.error_code = error_code
        execution.error_message = redact_text(error_message)[:1000]
        execution.provider = provider or execution.provider
        execution.model = model or execution.model
        execution.attempt = attempt
        execution.used_fallback = used_fallback
        execution.repaired_output = repaired
        execution.tokens_input = tokens_in
        execution.tokens_output = tokens_out
        execution.duration_ms = int((time.monotonic() - started) * 1000)
        execution.completed_at = datetime.now(UTC)
        session.add(execution)
        session.commit()

    try:
        outcome = await call_with_routing(
            route, system_prompt=spec.system_prompt, user_prompt=user_prompt, schema=schema
        )
    except AIError as exc:
        _finish(AgentStatus.failed, error_code=exc.code, error_message=exc.message)
        raise AgentFailed(exc.message, code=exc.code, execution_id=execution.id) from exc

    if outcome.response.recovered_json:
        warnings.append("Provider returned JSON wrapped in prose; it was extracted.")

    parsed, validation_error = _validate(spec.output_model, outcome.response.text)

    repaired = False
    if parsed is None:
        # One constrained repair attempt, as AI_PROVIDERS.md permits.
        repaired = True
        warnings.append("First response failed schema validation; a repair was requested.")
        repair_prompt = (
            f"{user_prompt}\n\n"
            "Your previous reply did not satisfy the schema. These validation errors "
            f"must be fixed:\n{validation_error}\n\n"
            "Return the corrected JSON object only."
        )
        try:
            outcome = await call_with_routing(
                route, system_prompt=spec.system_prompt, user_prompt=repair_prompt, schema=schema
            )
        except AIError as exc:
            _finish(AgentStatus.failed, error_code=exc.code, error_message=exc.message,
                    attempt=2, repaired=True)
            raise AgentFailed(exc.message, code=exc.code, execution_id=execution.id) from exc

        parsed, validation_error = _validate(spec.output_model, outcome.response.text)
        if parsed is None:
            _finish(
                AgentStatus.failed, error_code=AIErrorCode.invalid_response,
                error_message=f"Schema validation failed after repair: {validation_error}",
                provider=outcome.provider, model=outcome.model, attempt=2, repaired=True,
            )
            raise AgentFailed(
                "The AI provider did not return output matching the required schema. "
                "Nothing was saved.",
                code=AIErrorCode.invalid_response, execution_id=execution.id,
            )

    # An agent that flagged its own output stops short of being treated as final.
    needs_review = bool(
        getattr(parsed, "needs_human_review", False)
        or getattr(parsed, "verdict", "") == "needs_review"
        or warnings
    )
    _finish(
        AgentStatus.needs_review if needs_review else AgentStatus.succeeded,
        output_summary=_summarize(parsed),
        provider=outcome.provider, model=outcome.model,
        attempt=outcome.attempts, used_fallback=outcome.used_fallback, repaired=repaired,
        tokens_in=outcome.response.usage.input_tokens,
        tokens_out=outcome.response.usage.output_tokens,
    )
    return AgentResult(
        output=parsed, execution_id=execution.id, provider=outcome.provider,
        model=outcome.model, needs_review=needs_review, warnings=warnings,
    )


def _validate[T: BaseModel](model: type[T], text: str) -> tuple[T | None, str]:
    try:
        payload, _ = extract_json(text)
    except ValueError as exc:
        return None, str(exc)
    if not isinstance(payload, dict):
        return None, "Top-level JSON value must be an object."
    try:
        return model.model_validate(payload), ""
    except ValidationError as exc:
        errors = [
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
            for e in exc.errors()[:12]
        ]
        return None, "; ".join(errors)


def _summarize(parsed: BaseModel) -> str:
    """Short, non-sensitive description of what the agent produced."""
    data = parsed.model_dump()
    bits: list[str] = []
    for key, value in data.items():
        if isinstance(value, list):
            bits.append(f"{key}={len(value)}")
        elif isinstance(value, (int, float, bool)) or value is None:
            bits.append(f"{key}={value}")
        elif isinstance(value, str) and len(value) < 60:
            bits.append(f"{key}={value!r}")
    return ", ".join(bits[:12])


def agent_catalogue() -> list[dict[str, Any]]:
    """Exposed so the UI can show the agent roster and their contracts."""
    return [
        {
            "agent_type": spec.agent_type.value,
            "description": spec.description,
            "output_model": spec.output_model.__name__,
            "schema": spec.output_model.model_json_schema(),
        }
        for spec in REGISTRY.values()
    ]
