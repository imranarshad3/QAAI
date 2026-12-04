"""Request bodies. Responses return the SQLModel rows directly.

Writes go through explicit schemas so a client cannot set an id, a timestamp,
an approval field or a project id by sending extra keys.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.enums import (
    AutomationStatus,
    EnvironmentType,
    FindingStatus,
    Priority,
    ProjectStatus,
    RequirementStatus,
    Severity,
    TestCaseStatus,
    TestType,
)


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- projects and environments -------------------------------------------

class ProjectIn(Body):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    status: ProjectStatus = ProjectStatus.active


class ProjectPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: ProjectStatus | None = None


class EnvironmentIn(Body):
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=3, max_length=2000)
    environment_type: EnvironmentType = EnvironmentType.local
    allowed_hosts: list[str] = Field(default_factory=list, max_length=50)
    # Free text for a tester; the UI warns that credentials do not belong here.
    test_account_notes: str = Field(default="", max_length=2000)

    @field_validator("base_url")
    @classmethod
    def _http_only(cls, v: str) -> str:
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v


class EnvironmentPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, min_length=3, max_length=2000)
    environment_type: EnvironmentType | None = None
    allowed_hosts: list[str] | None = Field(default=None, max_length=50)
    test_account_notes: str | None = Field(default=None, max_length=2000)
    active: bool | None = None


class AuthorizeIn(Body):
    """Explicit, recorded authorization to test a target (SECURITY_AND_SAFETY.md)."""

    confirmed: bool
    statement: str = Field(
        default="", max_length=500,
        description="Optional note on who authorized testing this target.",
    )

    @field_validator("confirmed")
    @classmethod
    def _must_confirm(cls, v: bool) -> bool:
        if not v:
            raise ValueError(
                "Authorization requires an explicit confirmation that you are "
                "permitted to test this target."
            )
        return v


# --- requirements ---------------------------------------------------------

class RequirementIn(Body):
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=8000)
    external_key: str = Field(default="", max_length=100)
    priority: Priority = Priority.medium
    risk_score: int = Field(default=3, ge=1, le=5)
    acceptance_criteria: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    source_reference: str = Field(default="", max_length=500)


class RequirementPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=8000)
    external_key: str | None = Field(default=None, max_length=100)
    priority: Priority | None = None
    risk_score: int | None = Field(default=None, ge=1, le=5)
    acceptance_criteria: list[dict[str, Any]] | None = Field(default=None, max_length=100)
    status: RequirementStatus | None = None
    ambiguities: list[str] | None = Field(default=None, max_length=50)
    conflicts: list[str] | None = Field(default=None, max_length=50)


class ExtractIn(Body):
    document_id: str = Field(min_length=1)
    # Extraction proposes; a person approves. Never auto-approve.
    replace_existing: bool = False


# --- test cases and suites ------------------------------------------------

class TestCaseIn(Body):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=4000)
    test_type: TestType = TestType.functional
    priority: Priority = Priority.medium
    risk: Literal["low", "medium", "high"] = "medium"
    preconditions: list[str] = Field(default_factory=list, max_length=30)
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    expected_results: list[str] = Field(default_factory=list, max_length=50)
    test_data: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=30)
    automation_status: AutomationStatus = AutomationStatus.manual
    estimated_duration_s: int = Field(default=60, ge=1, le=7200)
    requirement_ids: list[str] = Field(default_factory=list, max_length=50)


class TestCasePatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    test_type: TestType | None = None
    priority: Priority | None = None
    risk: Literal["low", "medium", "high"] | None = None
    preconditions: list[str] | None = Field(default=None, max_length=30)
    steps: list[dict[str, Any]] | None = Field(default=None, max_length=100)
    expected_results: list[str] | None = Field(default=None, max_length=50)
    test_data: dict[str, Any] | None = None
    tags: list[str] | None = Field(default=None, max_length=30)
    automation_status: AutomationStatus | None = None
    status: TestCaseStatus | None = None
    estimated_duration_s: int | None = Field(default=None, ge=1, le=7200)


class GenerateCasesIn(Body):
    requirement_ids: list[str] = Field(default_factory=list, max_length=20)
    exploration_id: str | None = None
    test_types: list[TestType] = Field(default_factory=list, max_length=10)
    max_cases: int = Field(default=12, ge=1, le=40)
    notes: str = Field(default="", max_length=2000)


class SuiteIn(Body):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    is_regression: bool = False
    test_case_ids: list[str] = Field(default_factory=list, max_length=500)


# --- runs and exploration -------------------------------------------------

class RunIn(Body):
    environment_id: str = Field(min_length=1)
    test_case_ids: list[str] = Field(default_factory=list, max_length=500)
    suite_id: str | None = None
    browser: Literal["chromium", "firefox", "webkit"] = "chromium"
    viewport: str = Field(default="1440x900", pattern=r"^\d{3,5}x\d{3,5}$")
    build_reference: str = Field(default="", max_length=200)
    # Per-run approval for state-changing actions (BROWSER_AUTOMATION.md).
    approved_actions: list[str] = Field(default_factory=list, max_length=40)
    max_pages: int | None = Field(default=None, ge=1, le=500)
    timeout_s: int | None = Field(default=None, ge=30, le=7200)


class ManualResultIn(Body):
    """One case's verdict as a tester observed it by hand."""

    test_case_id: str = Field(min_length=1)
    status: Literal["passed", "failed", "blocked", "skipped"]
    actual_result: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=4000)
    duration_s: int | None = Field(default=None, ge=0, le=86400)


class ManualRunIn(Body):
    """A run that a person executed. No browser is started and nothing is queued."""

    environment_id: str = Field(min_length=1)
    build_reference: str = Field(default="", max_length=200)
    browser: str = Field(default="", max_length=100)
    viewport: str = Field(default="", max_length=20)
    results: list[ManualResultIn] = Field(min_length=1, max_length=500)


class ExplorationIn(Body):
    start_urls: list[str] = Field(default_factory=list, max_length=20)
    max_pages: int | None = Field(default=None, ge=1, le=500)
    max_depth: int | None = Field(default=None, ge=1, le=10)
    timeout_s: int | None = Field(default=None, ge=30, le=7200)
    capture_screenshots: bool = True


class ApproveExploredTestsIn(Body):
    """Promote agent-suggested tests into real cases, one by one, after review."""

    indexes: list[int] = Field(default_factory=list, max_length=100)
    approve_all: bool = False


# --- findings and verification --------------------------------------------

class FindingIn(Body):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=8000)
    severity: Severity = Severity.major
    priority: Priority = Priority.medium
    expected_result: str = Field(default="", max_length=4000)
    actual_result: str = Field(default="", max_length=4000)
    reproduction_steps: list[str] = Field(default_factory=list, max_length=50)
    requirement_id: str | None = None
    test_case_id: str | None = None
    test_run_id: str | None = None
    test_result_id: str | None = None
    environment_id: str | None = None
    browser: str = Field(default="", max_length=100)
    viewport: str = Field(default="", max_length=20)
    build_reference: str = Field(default="", max_length=200)


class FindingPatch(Body):
    title: str | None = Field(default=None, min_length=3, max_length=300)
    description: str | None = Field(default=None, max_length=8000)
    severity: Severity | None = None
    priority: Priority | None = None
    status: FindingStatus | None = None
    expected_result: str | None = Field(default=None, max_length=4000)
    actual_result: str | None = Field(default=None, max_length=4000)
    reproduction_steps: list[str] | None = Field(default=None, max_length=50)
    build_reference: str | None = Field(default=None, max_length=200)


class VerifyIn(Body):
    environment_id: str | None = None
    regression_suite_id: str | None = None
    build_reference: str = Field(default="", max_length=200)


class FixPromptIn(Body):
    use_ai: bool = True


# --- visual ---------------------------------------------------------------

class BaselineIn(Body):
    project_id: str = Field(min_length=1)
    environment_id: str = Field(min_length=1)
    route: str = Field(min_length=1, max_length=500)
    artifact_id: str = Field(min_length=1)
    browser: str = Field(default="chromium", max_length=40)
    viewport: str = Field(default="1440x900", pattern=r"^\d{3,5}x\d{3,5}$")
    device_scale_factor: float = Field(default=1.0, ge=0.5, le=4.0)
    color_scheme: Literal["light", "dark"] = "light"
    locale: str = Field(default="en-US", max_length=20)
    masked_regions: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    diff_threshold: float = Field(default=0.1, ge=0.0, le=100.0)


class BaselineApproveIn(Body):
    """A baseline becomes current only through this explicit human action."""

    confirmed: bool
    note: str = Field(default="", max_length=500)

    @field_validator("confirmed")
    @classmethod
    def _must_confirm(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Approving a baseline requires explicit confirmation.")
        return v


class ComparisonIn(Body):
    project_id: str = Field(min_length=1)
    baseline_id: str = Field(min_length=1)
    current_artifact_id: str = Field(min_length=1)
    threshold: float | None = Field(default=None, ge=0.0, le=100.0)


# --- reports and settings -------------------------------------------------

class ReportIn(Body):
    title: str = Field(default="", max_length=200)
    run_id: str | None = None
    use_ai: bool = True


class ProviderConfigIn(Body):
    """Routing only. A key is never accepted here: keys live in the environment."""

    model: str = Field(default="", max_length=200)
    enabled: bool = True
    fallback_order: list[str] = Field(default_factory=list, max_length=4)
    task_types: list[str] = Field(default_factory=list, max_length=20)
    base_url: str = Field(default="", max_length=500)
    extra: dict[str, Any] = Field(default_factory=dict)


class SettingIn(Body):
    value: dict[str, Any]


# --- seo ------------------------------------------------------------------

class SeoConnectIn(Body):
    """Connection config only. A key is never accepted here: PSI/GSC/GA4 keys
    live in the server environment, never in the UI or the database."""

    source: Literal["pagespeed", "gsc", "ga4", "self_crawl"]
    site_url: str = Field(default="", max_length=2000)
    property_id: str = Field(default="", max_length=200)


class SeoSyncIn(Body):
    urls: list[str] = Field(default_factory=list, max_length=10)
    environment_id: str | None = None


# --- funnel ---------------------------------------------------------------

class FunnelStepIn(Body):
    label: str = Field(min_length=1, max_length=200)
    page_path: str = Field(min_length=1, max_length=500)
    match_type: Literal["exact", "prefix", "contains"] = "exact"


class FunnelIn(Body):
    name: str = Field(min_length=1, max_length=200)
    environment_id: str | None = None
    steps: list[FunnelStepIn] = Field(min_length=1, max_length=20)
    is_default: bool = False


class FunnelPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    steps: list[FunnelStepIn] | None = Field(default=None, min_length=1, max_length=20)
    is_default: bool | None = None
