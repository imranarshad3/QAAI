/** Shapes the UI relies on. Field names mirror the API responses exactly;
 *  optional members are the ones the server may omit. */

export interface Project {
  id: string;
  name: string;
  description: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface Environment {
  id: string;
  project_id: string;
  name: string;
  base_url: string;
  environment_type: string;
  allowed_hosts: string[];
  authorization_confirmed_at: string | null;
  authorization_confirmed_by: string;
  test_account_notes: string;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ConnectionCheck {
  reachable: boolean;
  host: string;
  detail: string;
  status_code?: number;
  resolves_private?: boolean;
  redirect_host?: string;
  redirect_in_scope?: boolean | null;
  authorized?: boolean;
}

export interface AcceptanceCriterion {
  id?: string;
  given?: string;
  when?: string;
  then?: string;
  text?: string;
  testable?: boolean;
}

export interface Requirement {
  id: string;
  project_id: string;
  document_id: string | null;
  external_key: string;
  title: string;
  description: string;
  acceptance_criteria: AcceptanceCriterion[];
  priority: string;
  risk_score: number | null;
  confidence: number | null;
  ambiguities: string[];
  conflicts: string[];
  status: string;
  source_reference: string;
  approved_by: string;
  approved_at: string | null;
  created_at: string;
}

export interface RequirementDocument {
  id: string;
  project_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  processing_status: string;
  processing_error: string;
  uploaded_at: string;
}

export interface ExtractResult {
  document_id: string;
  created: number;
  requirements: Requirement[];
  conflicts: string[];
  missing_acceptance_criteria: string[];
  possible_duplicates: string[];
  notes: string[];
  needs_review: boolean;
  note: string;
}

export interface TestStep {
  action: string;
  target?: string;
  value?: string;
  value_ref?: string;
  expected?: string;
  note?: string;
}

export interface TestCase {
  id: string;
  project_id: string;
  title: string;
  description: string;
  test_type: string;
  priority: string;
  risk: string;
  preconditions: string[];
  steps: TestStep[];
  expected_results: string[];
  test_data: Record<string, unknown>;
  tags: string[];
  automation_status: string;
  status: string;
  estimated_duration_s: number;
  version: number;
  generated_by_agent: boolean;
  approved_by: string;
  approved_at: string | null;
  created_at: string;
}

export interface TestSuite {
  id: string;
  project_id: string;
  name: string;
  description: string;
  is_regression: boolean;
  created_at: string;
}

export interface TestRun {
  id: string;
  project_id: string;
  environment_id: string;
  suite_id: string | null;
  status: string;
  browser: string;
  viewport: string;
  build_reference: string;
  scope_snapshot: Record<string, unknown>;
  cancel_requested: boolean;
  initiated_by: string;
  trigger: string;
  error_summary: string;
  queued_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface RunDetail {
  run: TestRun;
  tally: Record<string, number>;
  total: number;
  skipped: Array<Record<string, unknown>>;
  queue: { running: boolean; queued: number; current: string | null; [key: string]: unknown };
}

export interface StepResult {
  id: string;
  test_result_id: string;
  step_index: number;
  action: string;
  target: string;
  expected: string;
  actual: string;
  status: string;
  duration_ms: number | null;
  url_at_step: string;
  timestamp: string;
}

export interface TestResult {
  id: string;
  project_id: string;
  run_id: string;
  test_case_id: string;
  case_version: number;
  case_snapshot: Record<string, unknown>;
  attempt_number: number;
  status: string;
  duration_ms: number | null;
  actual_result: string;
  error_summary: string;
  entered_manually: boolean;
  notes: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ResultBundle {
  result: TestResult;
  steps?: StepResult[];
  artifacts: Artifact[];
}

export interface Finding {
  id: string;
  project_id: string;
  requirement_id: string | null;
  test_case_id: string | null;
  test_run_id: string | null;
  test_result_id: string | null;
  environment_id: string | null;
  title: string;
  description: string;
  severity: string;
  priority: string;
  status: string;
  expected_result: string;
  actual_result: string;
  reproduction_steps: string[];
  browser: string;
  viewport: string;
  build_reference: string;
  possible_duplicate_of: string | null;
  duplicate_confidence: number;
  triaged_by_agent: boolean;
  created_at: string;
  updated_at: string;
}

export interface VerificationRun {
  id: string;
  project_id: string;
  finding_id: string;
  test_run_id: string | null;
  environment_id: string | null;
  build_reference: string;
  status: string;
  summary: string;
  comparison: Record<string, unknown>;
  reopened_finding: boolean;
  created_at: string;
  completed_at: string | null;
}

export interface Artifact {
  id: string;
  project_id: string;
  run_id: string | null;
  test_result_id: string | null;
  finding_id: string | null;
  exploration_id: string | null;
  artifact_type: string;
  content_type: string;
  size_bytes: number;
  label: string;
  meta: Record<string, unknown>;
  created_at: string;
  url: string;
}

export interface VisualBaseline {
  id: string;
  project_id: string;
  environment_id: string;
  route: string;
  browser: string;
  viewport: string;
  device_scale_factor: number;
  color_scheme: string;
  locale: string;
  artifact_id: string;
  version: number;
  is_approved: boolean;
  is_current: boolean;
  approved_by: string | null;
  approved_at: string | null;
  diff_threshold: number;
  created_at: string;
}

export interface VisualComparison {
  id: string;
  project_id: string;
  baseline_id: string;
  run_id: string | null;
  route: string;
  result: string;
  diff_percentage: number;
  diff_pixels: number;
  threshold: number;
  current_artifact_id: string | null;
  diff_artifact_id: string | null;
  side_by_side_artifact_id: string | null;
  overlay_artifact_id: string | null;
  affected_regions: Array<Record<string, unknown>>;
  agent_summary: string;
  recommendation: string;
  created_at: string;
}

export interface Exploration {
  id: string;
  project_id: string;
  environment_id: string;
  status: string;
  scope_snapshot: Record<string, unknown>;
  cancel_requested: boolean;
  pages_visited: number;
  page_inventory: Array<Record<string, unknown>>;
  interaction_inventory: Array<Record<string, unknown>>;
  suggested_tests: Array<Record<string, unknown>>;
  blocked_notes: string[];
  error_summary: string;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface Report {
  id: string;
  project_id: string;
  title: string;
  report_type: string;
  scope: Record<string, unknown>;
  narrative: string;
  limitations: string[];
  generated_by_agent: boolean;
  content: { data?: ReportData; narrative?: Record<string, unknown> };
  created_at: string;
}

export interface ReportData {
  project?: { name?: string; description?: string };
  generated_at?: string;
  coverage?: CoverageSummary;
  runs?: RunStats;
  findings?: Record<string, number>;
  [key: string]: unknown;
}

export interface CoverageSummary {
  requirements_total: number;
  requirements_covered: number;
  coverage_percentage: number | null;
  by_state?: Record<string, number>;
  unlinked_requirements?: number;
  [key: string]: unknown;
}

export interface RunStats {
  runs_total: number;
  results_total?: number;
  by_status?: Record<string, number>;
  pass_rate?: number | null;
  daily?: Array<{ date: string; passed: number; failed: number; blocked?: number }>;
  [key: string]: unknown;
}

export interface CoverageRow {
  requirement_id: string;
  external_key: string;
  title: string;
  priority: string;
  status: string;
  acceptance_criteria_count: number;
  ambiguities: number;
  coverage_state: string;
  linked_cases: Array<{
    test_case_id: string;
    title: string;
    automation_status: string;
    latest_status: string;
    latest_run_id: string | null;
  }>;
}

export interface Traceability {
  project_id: string;
  summary: CoverageSummary;
  requirements: CoverageRow[];
  readiness?: Record<string, unknown>;
  orphan_test_cases?: Array<{ test_case_id?: string; id?: string; title: string }>;
  [key: string]: unknown;
}

export interface ProviderStatus {
  provider: string;
  key_env_var: string;
  key_present: boolean;
  key_masked: string;
}

export interface ProviderRoute {
  task_type: string;
  provider: string;
  model: string;
  enabled: boolean;
  fallback_order: string[];
  secret_reference: string;
  settings: Record<string, unknown>;
  last_health_status: string;
  last_health_message: string;
  last_health_at: string | null;
}

export interface ProviderSettings {
  providers: ProviderStatus[];
  routes: ProviderRoute[];
  note: string;
}

export interface AgentInfo {
  agent_type: string;
  description: string;
  output_model?: string;
  [key: string]: unknown;
}

export interface SeoConnection {
  source: string;
  status: string;
  site_url: string;
  property_id: string;
  last_sync_at: string | null;
  last_error: string;
}

export interface SeoStatus {
  psi_configured: boolean;
  ga4_configured: boolean;
  connections: SeoConnection[];
}

export interface SeoIssue {
  code: string;
  severity: string;
  message: string;
}

export interface SeoPageCheck {
  id: string;
  snapshot_id: string;
  project_id: string;
  url: string;
  status_code: number | null;
  title: string;
  title_length: number;
  meta_description: string;
  meta_length: number;
  canonical: string;
  has_og: boolean;
  h1_count: number;
  h1_text: string;
  images_total: number;
  images_missing_alt: number;
  load_ms: number;
  mobile_score: number | null;
  desktop_score: number | null;
  lcp_ms: number | null;
  cls_score: number | null;
  inp_ms: number | null;
  issues: SeoIssue[];
}

export interface SeoSyncJob {
  id: string;
  project_id: string;
  snapshot_id: string;
  state: "running" | "done" | "failed";
  pages_checked: number;
  pages_total: number;
  pages_with_issues: number;
  error: string;
}

export interface SeoSnapshot {
  id: string;
  project_id: string;
  environment_id: string | null;
  source: string;
  captured_at: string;
  pages_checked: number;
  pages_with_issues: number;
  avg_mobile_score: number | null;
  avg_desktop_score: number | null;
  notes: string;
}

export interface SeoSummary {
  latest_snapshot: SeoSnapshot | null;
  days: number;
  clicks: number;
  impressions: number;
  ctr: number | null;
  avg_position: number | null;
  sessions: number;
  avg_mobile_score: number | null;
  avg_desktop_score: number | null;
  pages_checked: number;
  pages_with_issues: number;
  issues_total: number;
  gsc_connected: boolean;
}

export interface SeoTrendDay {
  date: string;
  clicks: number;
  impressions: number;
  sessions: number;
  users: number;
  avg_position: number | null;
  mobile_score?: number | null;
  desktop_score?: number | null;
  [key: string]: number | string | null | undefined;
}

export interface SeoIssueGroup {
  code: string;
  count: number;
  severity: string;
  message: string;
  example_pages: string[];
}

export interface FunnelStep {
  step_no: number;
  label: string;
  page_path: string;
  match_type: string;
}

export interface FunnelDefinition {
  id: string;
  project_id: string;
  environment_id: string | null;
  name: string;
  steps: FunnelStep[];
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface FunnelStepSummary {
  step_no: number;
  step_label: string;
  page_path: string;
  users: number;
  sessions: number;
  drop_off_count: number;
  conversion_from_previous: number | null;
  drop_off_rate: number | null;
}

export interface FunnelSummary {
  funnel: FunnelDefinition;
  days: number;
  steps: FunnelStepSummary[];
  biggest_drop?: FunnelStepSummary | null;
  ga4_connected: boolean;
  message?: string;
}

export interface ExitPage {
  page_path: string;
  page_title: string;
  sessions: number;
  exits: number;
  exit_rate: number | null;
  bounce_rate: number | null;
}

export interface FixPrompts {
  source: string;
  note?: string;
  claude_code_prompt: string;
  chatgpt_prompt: string;
  summary?: string;
  [key: string]: unknown;
}
