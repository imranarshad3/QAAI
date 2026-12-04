"""SQLModel tables. One definition serves persistence and API serialisation.

Mirrors docs/DATA_MODEL.md. Every project-owned record carries `project_id` so
cross-project access can be rejected in one place (app/api/deps.py).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, Index, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.enums import (
    AgentStatus,
    AgentType,
    ArtifactType,
    AutomationStatus,
    EnvironmentType,
    ExplorationStatus,
    FindingStatus,
    Priority,
    ProcessingStatus,
    ProjectStatus,
    RequirementStatus,
    ResultStatus,
    RunStatus,
    Severity,
    StepStatus,
    TestCaseStatus,
    TestType,
    VerificationStatus,
    VisualResult,
)


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


def _json(default: Any = list) -> Any:
    return Field(default_factory=default, sa_column=Column(JSON, nullable=False))


class Project(SQLModel, table=True):
    __tablename__ = "project"
    id: str = Field(default_factory=new_id, primary_key=True)
    name: str = Field(index=True, max_length=200)
    description: str = ""
    platform: str = ""
    owner: str = ""
    tags: list[str] = _json()
    status: ProjectStatus = ProjectStatus.active
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Environment(SQLModel, table=True):
    __tablename__ = "environment"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    name: str = Field(max_length=120)
    base_url: str
    environment_type: EnvironmentType = EnvironmentType.local
    # Hostnames the runner may visit. Empty means "base_url host only".
    allowed_hosts: list[str] = _json()
    # Browser testing is refused until this is set (SECURITY_AND_SAFETY.md §1).
    authorization_confirmed_at: datetime | None = None
    authorization_confirmed_by: str = ""
    # Free-text, no secrets. UI warns against pasting credentials.
    test_account_notes: str = ""
    active: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def is_authorized(self) -> bool:
        return self.authorization_confirmed_at is not None


class RequirementDocument(SQLModel, table=True):
    __tablename__ = "requirement_document"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    filename: str
    mime_type: str = ""
    size_bytes: int = 0
    # Server-generated path outside any static/public directory.
    storage_path: str = ""
    extracted_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    processing_status: ProcessingStatus = ProcessingStatus.pending
    processing_error: str = ""
    uploaded_at: datetime = Field(default_factory=utcnow)


class Requirement(SQLModel, table=True):
    __tablename__ = "requirement"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    document_id: str | None = Field(default=None, foreign_key="requirement_document.id")
    external_key: str = Field(default="", index=True)
    title: str
    description: str = ""
    # [{"id": "AC-1", "text": "...", "verified_by": [...]}]
    acceptance_criteria: list[dict[str, Any]] = _json()
    priority: Priority = Priority.medium
    risk_score: int = 3
    confidence: float = 1.0
    ambiguities: list[str] = _json()
    conflicts: list[str] = _json()
    status: RequirementStatus = RequirementStatus.draft
    source_reference: str = ""
    approved_by: str = ""
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class TestCase(SQLModel, table=True):
    __tablename__ = "test_case"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    title: str
    description: str = ""
    test_type: TestType = TestType.functional
    priority: Priority = Priority.medium
    risk: str = "medium"
    preconditions: list[str] = _json()
    # [{"action","target","value_ref","expected","optional"}]
    steps: list[dict[str, Any]] = _json()
    expected_results: list[str] = _json()
    # Named synthetic data only; never a real credential.
    test_data: dict[str, Any] = _json(dict)
    tags: list[str] = _json()
    automation_status: AutomationStatus = AutomationStatus.manual
    status: TestCaseStatus = TestCaseStatus.draft
    estimated_duration_s: int = 60
    # Bumped on every mutation so a result can pin the exact revision it ran.
    version: int = 1
    generated_by_agent: bool = False
    approved_by: str = ""
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class RequirementTestLink(SQLModel, table=True):
    __tablename__ = "requirement_test_link"
    __table_args__ = (UniqueConstraint("requirement_id", "test_case_id", name="uq_req_case"),)
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    requirement_id: str = Field(foreign_key="requirement.id", index=True)
    test_case_id: str = Field(foreign_key="test_case.id", index=True)
    relationship_type: str = "verifies"


class TestSuite(SQLModel, table=True):
    __tablename__ = "test_suite"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    name: str
    description: str = ""
    # Marks the suite used by fix verification as the regression set.
    is_regression: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class TestSuiteCase(SQLModel, table=True):
    __tablename__ = "test_suite_case"
    __table_args__ = (UniqueConstraint("suite_id", "test_case_id", name="uq_suite_case"),)
    id: str = Field(default_factory=new_id, primary_key=True)
    suite_id: str = Field(foreign_key="test_suite.id", index=True)
    test_case_id: str = Field(foreign_key="test_case.id", index=True)
    sort_order: int = 0


class TestRun(SQLModel, table=True):
    __tablename__ = "test_run"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    environment_id: str = Field(foreign_key="environment.id")
    suite_id: str | None = Field(default=None, foreign_key="test_suite.id")
    status: RunStatus = RunStatus.queued
    browser: str = "chromium"
    browser_version: str = ""
    viewport: str = "1440x900"
    build_reference: str = ""
    # Frozen copy of the approved scope this run was authorised against.
    scope_snapshot: dict[str, Any] = _json(dict)
    # Set by the cancel endpoint; the worker checks it between steps.
    cancel_requested: bool = False
    # Guards duplicate submits (ARCHITECTURE.md §8).
    idempotency_key: str | None = Field(default=None, index=True)
    initiated_by: str = "local-owner"
    trigger: str = "manual"
    error_summary: str = ""
    queued_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None


class TestResult(SQLModel, table=True):
    __tablename__ = "test_result"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    run_id: str = Field(foreign_key="test_run.id", index=True)
    test_case_id: str = Field(foreign_key="test_case.id", index=True)
    # Immutable snapshot: the case may be edited after the run.
    case_version: int = 1
    case_snapshot: dict[str, Any] = _json(dict)
    attempt_number: int = 1
    # A retry attempt points at the first attempt rather than replacing it.
    original_result_id: str | None = Field(default=None, foreign_key="test_result.id")
    status: ResultStatus = ResultStatus.queued
    duration_ms: int = 0
    actual_result: str = ""
    error_summary: str = ""
    entered_manually: bool = False
    notes: str = ""
    started_at: datetime | None = None
    completed_at: datetime | None = None


class StepResult(SQLModel, table=True):
    __tablename__ = "step_result"
    id: str = Field(default_factory=new_id, primary_key=True)
    test_result_id: str = Field(foreign_key="test_result.id", index=True)
    step_index: int = 0
    action: str = ""
    target: str = ""
    expected: str = ""
    actual: str = ""
    status: StepStatus = StepStatus.passed
    duration_ms: int = 0
    url_at_step: str = ""
    timestamp: datetime = Field(default_factory=utcnow)


class Artifact(SQLModel, table=True):
    __tablename__ = "artifact"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    run_id: str | None = Field(default=None, foreign_key="test_run.id", index=True)
    test_result_id: str | None = Field(default=None, foreign_key="test_result.id", index=True)
    finding_id: str | None = Field(default=None, index=True)
    exploration_id: str | None = Field(default=None, index=True)
    artifact_type: ArtifactType = ArtifactType.screenshot
    # Path relative to settings.artifacts_dir. Never returned raw to a client.
    storage_path: str = ""
    content_type: str = "image/png"
    size_bytes: int = 0
    label: str = ""
    meta: dict[str, Any] = _json(dict)
    created_at: datetime = Field(default_factory=utcnow)


class Finding(SQLModel, table=True):
    __tablename__ = "finding"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    requirement_id: str | None = Field(default=None, foreign_key="requirement.id")
    test_case_id: str | None = Field(default=None, foreign_key="test_case.id")
    test_run_id: str | None = Field(default=None, foreign_key="test_run.id")
    test_result_id: str | None = Field(default=None, foreign_key="test_result.id")
    environment_id: str | None = Field(default=None, foreign_key="environment.id")
    title: str
    description: str = ""
    severity: Severity = Severity.major
    priority: Priority = Priority.medium
    status: FindingStatus = FindingStatus.open
    expected_result: str = ""
    actual_result: str = ""
    reproduction_steps: list[str] = _json()
    browser: str = ""
    viewport: str = ""
    build_reference: str = ""
    # Suggested only. Never merged automatically (AI_AGENTS.md §9).
    possible_duplicate_of: str | None = None
    duplicate_confidence: float = 0.0
    triaged_by_agent: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class VerificationRun(SQLModel, table=True):
    __tablename__ = "verification_run"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    finding_id: str = Field(foreign_key="finding.id", index=True)
    test_run_id: str | None = Field(default=None, foreign_key="test_run.id")
    environment_id: str = Field(foreign_key="environment.id")
    build_reference: str = ""
    status: VerificationStatus = VerificationStatus.running
    summary: str = ""
    # {"original": {...}, "linked": [...], "regression": [...]}
    comparison: dict[str, Any] = _json(dict)
    reopened_finding: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    completed_at: datetime | None = None


class VisualBaseline(SQLModel, table=True):
    __tablename__ = "visual_baseline"
    __table_args__ = (
        Index("ix_baseline_identity", "project_id", "environment_id", "route",
              "browser", "viewport", "device_scale_factor", "color_scheme", "locale"),
    )
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    environment_id: str = Field(foreign_key="environment.id")
    route: str
    browser: str = "chromium"
    viewport: str = "1440x900"
    device_scale_factor: float = 1.0
    color_scheme: str = "light"
    locale: str = "en-US"
    artifact_id: str = Field(foreign_key="artifact.id")
    version: int = 1
    # Only an approved baseline is ever compared against.
    is_approved: bool = False
    is_current: bool = False
    approved_by: str = ""
    approved_at: datetime | None = None
    # Regions excluded from comparison, e.g. timestamps or avatars.
    masked_regions: list[dict[str, Any]] = _json()
    diff_threshold: float = 0.1
    created_at: datetime = Field(default_factory=utcnow)


class VisualComparison(SQLModel, table=True):
    __tablename__ = "visual_comparison"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    baseline_id: str | None = Field(default=None, foreign_key="visual_baseline.id")
    run_id: str | None = Field(default=None, foreign_key="test_run.id")
    route: str = ""
    result: VisualResult = VisualResult.baseline_missing
    diff_percentage: float = 0.0
    diff_pixels: int = 0
    threshold: float = 0.1
    current_artifact_id: str | None = Field(default=None, foreign_key="artifact.id")
    diff_artifact_id: str | None = None
    side_by_side_artifact_id: str | None = None
    overlay_artifact_id: str | None = None
    affected_regions: list[dict[str, Any]] = _json()
    agent_summary: str = ""
    agent_confidence: float = 0.0
    recommendation: str = ""
    meta: dict[str, Any] = _json(dict)
    created_at: datetime = Field(default_factory=utcnow)


class Exploration(SQLModel, table=True):
    __tablename__ = "exploration"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    environment_id: str = Field(foreign_key="environment.id")
    status: ExplorationStatus = ExplorationStatus.queued
    # Frozen approved limits for this exploration.
    scope_snapshot: dict[str, Any] = _json(dict)
    cancel_requested: bool = False
    pages_visited: int = 0
    # [{"url","title","depth","landmarks","links","buttons","inputs","forms",...}]
    page_inventory: list[dict[str, Any]] = _json()
    interaction_inventory: list[dict[str, Any]] = _json()
    # Proposals only; become TestCases after explicit approval.
    suggested_tests: list[dict[str, Any]] = _json()
    blocked_notes: list[str] = _json()
    error_summary: str = ""
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class AIProviderConfig(SQLModel, table=True):
    """Routing for one task type. Holds no secret: only the env var name."""

    __tablename__ = "ai_provider_config"
    __table_args__ = (UniqueConstraint("task_type", name="uq_task_type"),)
    id: str = Field(default_factory=new_id, primary_key=True)
    task_type: str = Field(index=True)
    provider: str = "gemini"
    model: str = ""
    enabled: bool = True
    # Ordered provider names tried after `provider` fails, when configured.
    fallback_order: list[str] = _json()
    # Env var name, e.g. "GEMINI_API_KEY". NEVER the key itself.
    secret_reference: str = ""
    settings: dict[str, Any] = _json(dict)
    last_health_status: str = "unknown"
    last_health_message: str = ""
    last_health_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class AgentExecution(SQLModel, table=True):
    __tablename__ = "agent_execution"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str | None = Field(default=None, foreign_key="project.id", index=True)
    run_id: str | None = Field(default=None, foreign_key="test_run.id", index=True)
    exploration_id: str | None = Field(default=None, index=True)
    agent_type: AgentType
    provider: str = ""
    model: str = ""
    prompt_version: str = "1"
    status: AgentStatus = AgentStatus.running
    # Summaries only, already redacted. Never full prompts with project secrets.
    input_summary: str = ""
    output_summary: str = ""
    attempt: int = 1
    used_fallback: bool = False
    repaired_output: bool = False
    tokens_input: int | None = None
    tokens_output: int | None = None
    duration_ms: int = 0
    error_code: str = ""
    error_message: str = ""
    started_at: datetime = Field(default_factory=utcnow)
    completed_at: datetime | None = None


class AuditEvent(SQLModel, table=True):
    __tablename__ = "audit_event"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str | None = Field(default=None, index=True)
    actor_id: str | None = "local-owner"
    action: str
    resource_type: str = ""
    resource_id: str = ""
    # Passed through app.redaction.redact before it is written.
    metadata_redacted: dict[str, Any] = _json(dict)
    created_at: datetime = Field(default_factory=utcnow)


class Report(SQLModel, table=True):
    __tablename__ = "report"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    title: str = ""
    report_type: str = "project"
    scope: dict[str, Any] = _json(dict)
    # Computed metrics; rendered to html/md/csv/pdf on export.
    content: dict[str, Any] = _json(dict)
    narrative: str = Field(default="", sa_column=Column(Text, nullable=False))
    limitations: list[str] = _json()
    generated_by_agent: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class SeoConnection(SQLModel, table=True):
    """One row per project per SEO source. Config only — never a secret.

    The PageSpeed key, GSC OAuth token and GA4 credential live in environment
    variables only (see config.py); this table stores ids and status.
    """

    __tablename__ = "seo_connection"
    __table_args__ = (UniqueConstraint("project_id", "source", name="uq_seo_conn_source"),)
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    source: str = Field(max_length=40)  # pagespeed | gsc | ga4 | self_crawl
    site_url: str = ""
    property_id: str = ""  # GA4 property id / GSC property, an id not a key
    status: str = "not_connected"  # not_connected | connected | error
    last_sync_at: datetime | None = None
    last_error: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SeoSnapshot(SQLModel, table=True):
    """One row per SEO check run."""

    __tablename__ = "seo_snapshot"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    environment_id: str | None = Field(default=None, foreign_key="environment.id")
    source: str = "self_crawl"  # self_crawl | pagespeed | gsc | all
    captured_at: datetime = Field(default_factory=utcnow)
    pages_checked: int = 0
    pages_with_issues: int = 0
    avg_mobile_score: float | None = None
    avg_desktop_score: float | None = None
    notes: str = ""


class SeoPageCheck(SQLModel, table=True):
    """One row per page per snapshot. Issues are a JSON list of
    {code, severity, message} — e.g. title_missing, meta_too_long, no_h1."""

    __tablename__ = "seo_page_check"
    id: str = Field(default_factory=new_id, primary_key=True)
    snapshot_id: str = Field(foreign_key="seo_snapshot.id", index=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    url: str
    status_code: int | None = None
    title: str = ""
    title_length: int = 0
    meta_description: str = ""
    meta_length: int = 0
    canonical: str = ""
    has_og: bool = False
    h1_count: int = 0
    h1_text: str = ""
    images_total: int = 0
    images_missing_alt: int = 0
    load_ms: int = 0
    mobile_score: float | None = None
    desktop_score: float | None = None
    lcp_ms: float | None = None
    # Named cls_score, not cls: a field called `cls` collides with
    # SQLModel's constructor argument.
    cls_score: float | None = None
    inp_ms: float | None = None
    issues: list[dict[str, Any]] = _json()


class SeoMetricDaily(SQLModel, table=True):
    """One row per day per source — the time series the charts read.
    A day with no data simply has no row; charts never interpolate."""

    __tablename__ = "seo_metric_daily"
    __table_args__ = (
        UniqueConstraint("project_id", "date", "source", name="uq_seo_metric_day"),
    )
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    date: str = Field(index=True)  # YYYY-MM-DD, UTC
    source: str = Field(max_length=40)  # gsc | ga4 | pagespeed
    clicks: int | None = None
    impressions: int | None = None
    ctr: float | None = None
    avg_position: float | None = None
    sessions: int | None = None
    users: int | None = None
    indexed_pages: int | None = None


class FunnelDefinition(SQLModel, table=True):
    """A user-defined funnel. Steps are JSON so any number of steps and any
    paths are possible; nothing about a shop's real paths is hardcoded."""

    __tablename__ = "funnel_definition"
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    environment_id: str | None = Field(default=None, foreign_key="environment.id")
    name: str = Field(max_length=200)
    # [{step_no, label, page_path, match_type}] match_type: exact|prefix|contains
    steps: list[dict[str, Any]] = _json()
    is_default: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class FunnelStepDaily(SQLModel, table=True):
    """One row per funnel, per step, per day. Populated by the GA4 sync
    (Step 2); until then the funnel page shows 'No GA4 data yet'."""

    __tablename__ = "funnel_step_daily"
    __table_args__ = (
        UniqueConstraint("funnel_id", "date", "step_no", name="uq_funnel_step_day"),
    )
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    funnel_id: str = Field(foreign_key="funnel_definition.id", index=True)
    date: str = Field(index=True)  # YYYY-MM-DD, UTC
    step_no: int = 0
    step_label: str = ""
    page_path: str = ""
    users: int = 0
    sessions: int = 0
    conversion_from_previous: float | None = None
    drop_off_count: int = 0
    drop_off_rate: float | None = None


class PageExitDaily(SQLModel, table=True):
    """One row per page, per day — the 'where customers leave' table.
    Aggregate counts only: no IP, client id, user id or query strings."""

    __tablename__ = "page_exit_daily"
    __table_args__ = (
        UniqueConstraint("project_id", "date", "page_path", name="uq_page_exit_day"),
    )
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    date: str = Field(index=True)  # YYYY-MM-DD, UTC
    page_path: str = Field(index=True)
    page_title: str = ""
    sessions: int = 0
    exits: int = 0
    exit_rate: float | None = None
    bounce_rate: float | None = None
    avg_time_on_page_seconds: float | None = None


class WorkspaceSetting(SQLModel, table=True):
    """Single-row-per-key store for Settings screen preferences."""

    __tablename__ = "workspace_setting"
    key: str = Field(primary_key=True)
    value: dict[str, Any] = _json(dict)
    updated_at: datetime = Field(default_factory=utcnow)
