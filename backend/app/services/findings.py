"""Findings: evidence bundles and developer fix prompts.

Fix prompts are assembled here deterministically and only then, optionally,
polished by an agent. Assembly owns the safety rule: nothing sensitive goes
into a prompt that will be pasted into someone else's assistant.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session, select

from app.ai.agents import FIX_PROMPT_SPEC, AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.enums import AgentType, ArtifactType, FindingStatus, StepStatus
from app.models import (
    Artifact,
    Environment,
    Finding,
    Requirement,
    StepResult,
    TestCase,
    TestResult,
    TestRun,
)
from app.redaction import redact_text, redact_url

log = logging.getLogger("verity.findings")

# Fields of a step that may appear in a prompt. `value` is deliberately absent:
# a filled value can be a real credential even when it was meant to be synthetic.
STEP_SAFE_FIELDS = ("action", "target", "expected")


def evidence_bundle(session: Session, finding: Finding) -> dict[str, Any]:
    """Everything attached to a finding, with URLs and text redacted."""
    artifacts = session.exec(
        select(Artifact).where(Artifact.finding_id == finding.id)
    ).all()
    if finding.test_result_id:
        artifacts = list(artifacts) + list(session.exec(
            select(Artifact).where(Artifact.test_result_id == finding.test_result_id)
        ).all())

    steps: list[dict[str, Any]] = []
    if finding.test_result_id:
        steps = [{
            "index": s.step_index, "action": s.action, "target": s.target,
            "expected": s.expected, "actual": redact_text(s.actual),
            "status": str(s.status), "url": redact_url(s.url_at_step),
            "duration_ms": s.duration_ms,
        } for s in session.exec(
            select(StepResult)
            .where(StepResult.test_result_id == finding.test_result_id)
            .order_by(StepResult.step_index)  # type: ignore[arg-type]
        ).all()]

    return {
        "finding_id": finding.id,
        "title": finding.title,
        "severity": str(finding.severity),
        "status": str(finding.status),
        "browser": finding.browser,
        "viewport": finding.viewport,
        "build_reference": finding.build_reference,
        "steps": steps,
        "artifacts": [{
            "id": a.id, "type": str(a.artifact_type), "label": a.label,
            "content_type": a.content_type, "size_bytes": a.size_bytes,
        } for a in artifacts],
        "failing_step": next((s for s in steps if s["status"] == str(StepStatus.failed)), None),
    }


def fix_context(session: Session, finding: Finding) -> dict[str, Any]:
    """Assemble the facts a developer needs, with nothing sensitive in them.

    Excluded by construction: environment URLs beyond the host, test account
    notes, step input values, request headers, provider keys, file paths
    outside the project.
    """
    case = session.get(TestCase, finding.test_case_id) if finding.test_case_id else None
    run = session.get(TestRun, finding.test_run_id) if finding.test_run_id else None
    env = session.get(Environment, finding.environment_id) if finding.environment_id else None
    requirement = (
        session.get(Requirement, finding.requirement_id) if finding.requirement_id else None
    )
    bundle = evidence_bundle(session, finding)

    steps_for_prompt = [
        {k: step.get(k, "") for k in STEP_SAFE_FIELDS} | {
            "observed": step.get("actual", ""), "status": step.get("status", ""),
        }
        for step in bundle["steps"]
    ]

    return {
        "finding": {
            "title": finding.title,
            "description": redact_text(finding.description),
            "severity": str(finding.severity),
            "priority": str(finding.priority),
            "expected_result": redact_text(finding.expected_result),
            "actual_result": redact_text(finding.actual_result),
            "reproduction_steps": [redact_text(s) for s in (finding.reproduction_steps or [])],
        },
        "test_case": {
            "id": case.id, "title": case.title, "test_type": str(case.test_type),
            "preconditions": case.preconditions,
            # Step values are omitted on purpose; see STEP_SAFE_FIELDS.
            "steps": [{k: s.get(k, "") for k in STEP_SAFE_FIELDS} for s in (case.steps or [])],
            "expected_results": case.expected_results,
        } if case else None,
        "requirement": {
            "external_key": requirement.external_key, "title": requirement.title,
            "acceptance_criteria": requirement.acceptance_criteria,
        } if requirement else None,
        "environment": {
            # Host only: a full internal URL with a token in it must never travel.
            "type": str(env.environment_type), "name": env.name,
        } if env else None,
        "run": {
            "browser": run.browser, "browser_version": run.browser_version,
            "viewport": run.viewport, "build_reference": run.build_reference,
        } if run else None,
        "observed_steps": steps_for_prompt,
        "console_errors": _console_excerpt(session, finding),
        "artifacts": bundle["artifacts"],
    }


def _console_excerpt(session: Session, finding: Finding, limit: int = 15) -> list[str]:
    """Console text from the run's log artifact, if one was captured."""
    import json
    from pathlib import Path

    from app.config import get_settings

    if not finding.test_run_id:
        return []
    artifact = session.exec(
        select(Artifact).where(
            Artifact.run_id == finding.test_run_id,
            Artifact.artifact_type == ArtifactType.console_log,
        )
    ).first()
    if artifact is None:
        return []
    path = Path(artifact.storage_path)
    if not path.is_absolute():
        path = get_settings().data_dir / path
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    lines = [
        f"[{e.get('level', 'error')}] {e.get('text', '')}"
        for e in payload.get("console_errors", [])
    ]
    lines += [f"[pageerror] {t}" for t in payload.get("page_errors", [])]
    return [redact_text(line)[:500] for line in lines[:limit]]


def render_fix_prompts(context: dict[str, Any]) -> dict[str, str]:
    """Deterministic fix prompts. Always available, no provider required."""
    finding = context["finding"]
    case = context.get("test_case") or {}
    run = context.get("run") or {}
    requirement = context.get("requirement") or {}

    steps = "\n".join(
        f"{i + 1}. {s['action']} {s['target']}".rstrip()
        + (f" — expected: {s['expected']}" if s.get("expected") else "")
        + (f" — observed: {s['observed']}" if s.get("observed") else "")
        for i, s in enumerate(context.get("observed_steps") or [])
    ) or "\n".join(f"{i + 1}. {s}" for i, s in
                   enumerate(finding.get("reproduction_steps") or [])) or "(not recorded)"

    console = "\n".join(context.get("console_errors") or []) or "(none captured)"
    env_line = ", ".join(filter(None, [
        run.get("browser", ""), run.get("browser_version", ""),
        run.get("viewport", ""),
        f"build {run['build_reference']}" if run.get("build_reference") else "",
    ])) or "(not recorded)"
    criteria = "\n".join(
        f"- {c.get('text', c) if isinstance(c, dict) else c}"
        for c in (requirement.get("acceptance_criteria") or [])
    )

    body = f"""## Defect
{finding['title']}
Severity: {finding['severity']} · Priority: {finding['priority']}

{finding['description'] or '(no description)'}

## Expected
{finding['expected_result'] or '(not recorded)'}

## Actual
{finding['actual_result'] or '(not recorded)'}

## Reproduction
{steps}

## Console / page errors
{console}

## Environment
{env_line}

## Covering test
{case.get('title', '(none linked)')}
{criteria and f"\n## Acceptance criteria\n{criteria}" or ''}"""

    claude_prompt = f"""Fix the defect described below in this codebase.

{body}

Work in this order:
1. Reproduce the failure locally and confirm you see the same behaviour.
2. Find the root cause. Read the code paths involved before changing anything.
3. Make the smallest correct fix at the root cause.
4. Add or extend a test that fails before your fix and passes after it.
5. Run the project's lint, type check and test suite.

Constraints:
- Do not change the test above, weaken an assertion, or alter QA configuration
  to make this pass.
- Do not commit or push unless asked.
- If the right fix is larger than it looks, say so and stop before changing code.

This report contains no credentials. Use your own local test data if you need any."""

    chatgpt_prompt = f"""I need help diagnosing and fixing a defect found by QA.

{body}

Please:
1. List the most likely root causes, most likely first, and say what evidence
   points at each.
2. For the top cause, describe the fix and what code would change.
3. Name the test that should exist so this cannot regress.
4. Tell me what extra information you would need to be certain.

I have not included source code or credentials. Ask for the specific files you
need rather than guessing at the implementation."""

    return {"claude_code_prompt": claude_prompt.strip(),
            "chatgpt_prompt": chatgpt_prompt.strip()}


async def generate_fix_prompts(session: Session, finding: Finding, *,
                               use_ai: bool = True) -> dict[str, Any]:
    """Deterministic prompts, optionally improved by an agent.

    If no provider is configured, or the agent fails, the deterministic prompts
    are returned and the response says so. The feature never hard-depends on AI.
    """
    context = fix_context(session, finding)
    prompts = render_fix_prompts(context)
    result: dict[str, Any] = {
        "finding_id": finding.id, "source": "template",
        "note": "Generated locally. No credentials or environment URLs are included.",
        **prompts,
    }
    if not use_ai:
        return result

    try:
        agent_result = await run_agent(
            session, AgentType.report_writer, spec=FIX_PROMPT_SPEC,
            project_id=finding.project_id,
            input_summary=f"fix prompt for finding {finding.id}",
            user_prompt=(
                "Rewrite these two developer prompts so they are clearer and more "
                "specific, keeping every fact and adding none.\n\n"
                + untrusted("draft-prompts", prompts["claude_code_prompt"]
                            + "\n\n---\n\n" + prompts["chatgpt_prompt"])
            ),
        )
    except AgentFailed as exc:
        result["note"] = (
            "Generated locally; the AI polish step did not produce valid output. "
            f"({exc})"
        )
        return result
    except Exception as exc:  # noqa: BLE001 - a missing provider is normal
        result["note"] = f"Generated locally; AI polish unavailable ({type(exc).__name__})."
        return result

    output = agent_result.output
    result.update({
        "claude_code_prompt": output.claude_code_prompt,
        "chatgpt_prompt": output.chatgpt_prompt,
        "source": "ai_polished",
        "execution_id": agent_result.execution_id,
        "note": "Drafted locally, then rewritten by the report agent. No credentials included.",
    })
    return result


def mark_ready_for_verification(session: Session, finding: Finding, *,
                                build_reference: str = "") -> Finding:
    """A developer says it is fixed. Only the status moves; nothing is verified yet."""
    finding.status = FindingStatus.ready_for_verification
    if build_reference:
        finding.build_reference = build_reference
    session.add(finding)
    return finding


def linked_result(session: Session, finding: Finding) -> TestResult | None:
    return session.get(TestResult, finding.test_result_id) if finding.test_result_id else None
