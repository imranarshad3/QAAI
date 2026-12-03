"""Strict Pydantic contracts for agent output.

AI_AGENTS.md: "Validate all agent output against strict schemas" and "Never
execute an unvalidated agent response." Every agent in app/ai/agents.py names
one of these as its output model. `extra="forbid"` makes a model that invents
fields fail loudly instead of silently dropping data.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Priority = Literal["critical", "high", "medium", "low"]
Severity = Literal["critical", "major", "minor", "trivial"]
Risk = Literal["high", "medium", "low"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- 1. Requirements Analyst -------------------------------------------------

class AcceptanceCriterionOut(Strict):
    id: str = Field(max_length=40)
    text: str = Field(min_length=3, max_length=1000)


class RequirementOut(Strict):
    external_key: str = Field(default="", max_length=60)
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=4000)
    acceptance_criteria: list[AcceptanceCriterionOut] = Field(default_factory=list, max_length=30)
    priority: Priority = "medium"
    risk_score: int = Field(default=3, ge=1, le=5)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    # Quote or locator from the source document, for traceability.
    source_reference: str = Field(default="", max_length=500)
    ambiguities: list[str] = Field(default_factory=list, max_length=20)


class RequirementsAnalysisOut(Strict):
    requirements: list[RequirementOut] = Field(default_factory=list, max_length=200)
    user_stories: list[str] = Field(default_factory=list, max_length=100)
    constraints: list[str] = Field(default_factory=list, max_length=100)
    conflicts: list[str] = Field(default_factory=list, max_length=50)
    # Requirements the model judged to have no testable acceptance criteria.
    missing_acceptance_criteria: list[str] = Field(default_factory=list, max_length=100)
    possible_duplicates: list[str] = Field(default_factory=list, max_length=50)
    notes: str = Field(default="", max_length=3000)


# --- 2. Test Planner --------------------------------------------------------

class PlanItemOut(Strict):
    order: int = Field(ge=0)
    area: str = Field(max_length=200)
    objective: str = Field(max_length=1000)
    test_types: list[str] = Field(default_factory=list, max_length=15)
    requirement_keys: list[str] = Field(default_factory=list, max_length=50)
    priority: Priority = "medium"
    rationale: str = Field(default="", max_length=1500)
    prerequisites: list[str] = Field(default_factory=list, max_length=20)


class TestPlanOut(Strict):
    summary: str = Field(default="", max_length=3000)
    items: list[PlanItemOut] = Field(default_factory=list, max_length=100)
    coverage_goals: list[str] = Field(default_factory=list, max_length=50)
    coverage_gaps: list[str] = Field(default_factory=list, max_length=50)
    out_of_scope: list[str] = Field(default_factory=list, max_length=50)


# --- 3. Test Designer ------------------------------------------------------

# Only actions the executor implements. A model naming anything else fails
# validation rather than reaching Playwright (BROWSER_AUTOMATION.md).
StepAction = Literal[
    "navigate", "click", "fill", "select", "check", "uncheck", "press",
    "hover", "wait_for", "assert_visible", "assert_text", "assert_url",
    "assert_not_visible", "screenshot", "visual_check", "scroll", "manual",
]


class TestStepOut(Strict):
    action: StepAction
    target: str = Field(default="", max_length=500)
    # Key into the case's synthetic test data. Never a literal credential.
    value_ref: str = Field(default="", max_length=120)
    value: str = Field(default="", max_length=500)
    expected: str = Field(default="", max_length=1000)

    @field_validator("value")
    @classmethod
    def _no_literal_secrets(cls, v: str) -> str:
        lowered = v.lower()
        if any(t in lowered for t in ("password=", "bearer ", "api_key", "secret=")):
            raise ValueError("Step values must use value_ref for credentials, not literals.")
        return v


class TestCaseOut(Strict):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=2000)
    type: str = Field(default="functional", max_length=40)
    priority: Priority = "medium"
    risk: Risk = "medium"
    requirement_keys: list[str] = Field(default_factory=list, max_length=20)
    preconditions: list[str] = Field(default_factory=list, max_length=20)
    steps: list[TestStepOut] = Field(default_factory=list, max_length=60)
    expected_results: list[str] = Field(default_factory=list, max_length=20)
    # Named synthetic values, e.g. {"test_user.email": "qa+1@example.test"}.
    test_data: dict[str, str] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=15)
    automation: Literal["manual", "candidate", "automated", "not-automatable"] = "candidate"
    estimated_duration_s: int = Field(default=60, ge=5, le=7200)


class TestDesignOut(Strict):
    test_cases: list[TestCaseOut] = Field(default_factory=list, max_length=100)
    notes: str = Field(default="", max_length=2000)


# --- 4. Website Explorer ---------------------------------------------------

class SuggestedTestOut(Strict):
    title: str = Field(min_length=3, max_length=300)
    rationale: str = Field(default="", max_length=1000)
    type: str = Field(default="functional", max_length=40)
    priority: Priority = "medium"
    route: str = Field(default="", max_length=500)
    steps: list[TestStepOut] = Field(default_factory=list, max_length=40)
    expected_results: list[str] = Field(default_factory=list, max_length=15)
    # True when the test would create/modify data and so needs approval.
    requires_approval: bool = False


class ExplorationAnalysisOut(Strict):
    site_summary: str = Field(default="", max_length=3000)
    key_user_flows: list[str] = Field(default_factory=list, max_length=40)
    risk_areas: list[str] = Field(default_factory=list, max_length=40)
    suggested_tests: list[SuggestedTestOut] = Field(default_factory=list, max_length=60)
    inaccessible_regions: list[str] = Field(default_factory=list, max_length=40)


# --- 5. Browser Execution --------------------------------------------------

class ExecutionPlanOut(Strict):
    """Resolved selectors for approved steps. Actions are never added here."""

    steps: list[TestStepOut] = Field(default_factory=list, max_length=60)
    notes: str = Field(default="", max_length=1500)
    unsupported_steps: list[int] = Field(default_factory=list, max_length=60)


# --- 6. Accessibility Specialist -------------------------------------------

class AccessibilityIssueOut(Strict):
    rule: str = Field(max_length=120)
    severity: Severity = "minor"
    element: str = Field(default="", max_length=400)
    route: str = Field(default="", max_length=500)
    description: str = Field(max_length=1500)
    recommendation: str = Field(default="", max_length=1500)
    wcag_reference: str = Field(default="", max_length=60)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class AccessibilityReportOut(Strict):
    issues: list[AccessibilityIssueOut] = Field(default_factory=list, max_length=200)
    # Required: automated checks never constitute a full a11y review.
    limitations: list[str] = Field(default_factory=list, max_length=30)
    summary: str = Field(default="", max_length=2000)


# --- 7. API Specialist -----------------------------------------------------

class ApiTestOut(Strict):
    name: str = Field(max_length=300)
    method: Literal["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(max_length=500)
    purpose: str = Field(default="", max_length=1000)
    expected_status: list[int] = Field(default_factory=list, max_length=10)
    assertions: list[str] = Field(default_factory=list, max_length=20)
    # Anything not a safe read requires explicit approval before running.
    is_destructive: bool = False
    requires_approval: bool = True


class ApiTestPlanOut(Strict):
    tests: list[ApiTestOut] = Field(default_factory=list, max_length=100)
    notes: str = Field(default="", max_length=2000)


# --- 8. Visual QA ----------------------------------------------------------

class AffectedRegionOut(Strict):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=0)
    height: int = Field(ge=0)
    description: str = Field(default="", max_length=500)


class VisualAnalysisOut(Strict):
    verdict: Literal["likely_meaningful", "likely_dynamic_noise", "needs_review"] = "needs_review"
    summary: str = Field(max_length=2000)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    affected_regions: list[AffectedRegionOut] = Field(default_factory=list, max_length=40)
    # Advice only. Baseline promotion always needs a human (VISUAL_REGRESSION.md).
    recommendation: str = Field(default="", max_length=1000)


# --- 9. Defect Triage ------------------------------------------------------

class DefectDraftOut(Strict):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(max_length=4000)
    suggested_severity: Severity = "major"
    suggested_priority: Priority = "medium"
    reproduction_steps: list[str] = Field(default_factory=list, max_length=40)
    expected_result: str = Field(default="", max_length=2000)
    actual_result: str = Field(default="", max_length=2000)
    probable_area: str = Field(default="", max_length=300)
    # Index into the candidate list given in the prompt; never auto-merged.
    possible_duplicate_index: int | None = Field(default=None, ge=0)
    duplicate_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human_review: bool = True


# --- 10. Fix Verification --------------------------------------------------

class FixVerificationOut(Strict):
    verdict: Literal["verified", "not_verified", "blocked", "inconclusive"]
    summary: str = Field(max_length=3000)
    original_defect_resolved: bool | None = None
    regressions_detected: list[str] = Field(default_factory=list, max_length=50)
    # Named so the summary can never imply coverage that did not run.
    skipped_or_blocked: list[str] = Field(default_factory=list, max_length=50)
    evidence_notes: str = Field(default="", max_length=2000)
    recommend_reopen: bool = False


# --- 11. Report Writer -----------------------------------------------------

class ReportNarrativeOut(Strict):
    executive_summary: str = Field(max_length=4000)
    quality_assessment: str = Field(default="", max_length=4000)
    key_risks: list[str] = Field(default_factory=list, max_length=30)
    recommendations: list[str] = Field(default_factory=list, max_length=30)
    # Required: a report must state what it did not cover.
    limitations: list[str] = Field(default_factory=list, max_length=30)


# --- Fix prompt (text agent, kept typed for consistency) -------------------

class FixPromptOut(Strict):
    claude_code_prompt: str = Field(max_length=16000)
    chatgpt_prompt: str = Field(max_length=16000)
