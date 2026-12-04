from __future__ import annotations

from enum import StrEnum


class ProjectStatus(StrEnum):
    active = "active"
    archived = "archived"


class EnvironmentType(StrEnum):
    local = "local"
    development = "development"
    staging = "staging"
    production = "production"


class ProcessingStatus(StrEnum):
    pending = "pending"
    extracting = "extracting"
    extracted = "extracted"
    failed = "failed"


class Priority(StrEnum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


def coerce_priority(value: object) -> Priority:
    """Normalize an AI-output or suggestion priority (a plain string) to the enum.

    SQLModel keeps a plain ``str`` on the model when one is assigned, which then
    trips Pydantic's enum-serializer warning on responses. Unknown values fall
    back to medium instead of failing generation.
    """
    try:
        return Priority(str(value).strip().lower())
    except ValueError:
        return Priority.medium


class RequirementStatus(StrEnum):
    draft = "draft"
    needs_review = "needs_review"
    approved = "approved"
    rejected = "rejected"


class TestType(StrEnum):
    functional = "functional"
    functional_negative = "functional-negative"
    boundary = "boundary"
    validation = "validation"
    responsive = "responsive"
    accessibility = "accessibility"
    api = "api"
    security_checklist = "security-checklist"
    performance = "performance"
    visual = "visual"


class AutomationStatus(StrEnum):
    manual = "manual"
    candidate = "candidate"
    automated = "automated"
    not_automatable = "not-automatable"


class TestCaseStatus(StrEnum):
    draft = "draft"
    needs_review = "needs_review"
    approved = "approved"
    archived = "archived"


class RunStatus(StrEnum):
    queued = "queued"
    running = "running"
    passed = "passed"
    failed = "failed"
    blocked = "blocked"
    cancelled = "cancelled"
    error = "error"


class ResultStatus(StrEnum):
    queued = "queued"
    running = "running"
    passed = "passed"
    failed = "failed"
    blocked = "blocked"
    skipped = "skipped"
    cancelled = "cancelled"
    flaky = "flaky"


class StepStatus(StrEnum):
    passed = "passed"
    failed = "failed"
    skipped = "skipped"
    blocked = "blocked"
    needs_approval = "needs_approval"


class Severity(StrEnum):
    critical = "critical"
    major = "major"
    minor = "minor"
    trivial = "trivial"


class FindingStatus(StrEnum):
    open = "open"
    triaged = "triaged"
    in_progress = "in_progress"
    ready_for_verification = "ready_for_verification"
    fixed = "fixed"
    verified = "verified"
    reopened = "reopened"
    accepted_risk = "accepted_risk"
    closed = "closed"


class VerificationStatus(StrEnum):
    running = "running"
    verified = "verified"
    not_verified = "not_verified"
    blocked = "blocked"
    inconclusive = "inconclusive"


class VisualResult(StrEnum):
    match = "match"
    difference_detected = "difference_detected"
    review_required = "review_required"
    blocked = "blocked"
    baseline_missing = "baseline_missing"


class ArtifactType(StrEnum):
    screenshot = "screenshot"
    baseline = "baseline"
    diff = "diff"
    side_by_side = "side_by_side"
    overlay = "overlay"
    console_log = "console_log"
    network_log = "network_log"
    report = "report"
    upload = "upload"
    dom_snapshot = "dom_snapshot"


class AgentType(StrEnum):
    requirements_analyst = "requirements_analyst"
    test_planner = "test_planner"
    test_designer = "test_designer"
    website_explorer = "website_explorer"
    browser_execution = "browser_execution"
    accessibility_specialist = "accessibility_specialist"
    api_specialist = "api_specialist"
    visual_qa = "visual_qa"
    defect_triage = "defect_triage"
    fix_verification = "fix_verification"
    report_writer = "report_writer"


class AgentStatus(StrEnum):
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    needs_review = "needs_review"
    skipped = "skipped"


class ExplorationStatus(StrEnum):
    queued = "queued"
    running = "running"
    completed = "completed"
    cancelled = "cancelled"
    failed = "failed"
