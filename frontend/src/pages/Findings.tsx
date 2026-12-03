import { useState } from "react";
import { api, artifactUrl } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type {
  Environment,
  Finding,
  FixPrompts,
  TestSuite,
  VerificationRun,
} from "../lib/types";
import { ProjectGate } from "../components/ProjectGate";
import {
  Badge,
  Drawer,
  EmptyState,
  ErrorNote,
  Field,
  KeyValue,
  Loadable,
  Modal,
  Note,
  Panel,
  Tabs,
  formatDate,
  formatDuration,
  label,
} from "../components/ui";

/** GET /findings/{id} — the finding with its redacted evidence and history. */
interface FindingDetail {
  finding: Finding;
  evidence: {
    steps: Array<Record<string, unknown>>;
    artifacts: Array<{ id: string; type: string; label: string; content_type: string }>;
    failing_step: Record<string, unknown> | null;
  };
  verifications: VerificationRun[];
}

interface TriageResult {
  suggestion: Record<string, unknown>;
  possible_duplicate_of: string | null;
  note: string;
}

interface SuiteBundle {
  suite: TestSuite;
  test_case_ids: string[];
}

const SEVERITIES = ["critical", "major", "minor", "trivial"] as const;
const STATUSES = [
  "open",
  "triaged",
  "in_progress",
  "ready_for_verification",
  "verified",
  "reopened",
  "closed",
  "wont_fix",
] as const;
const DETAIL_TABS = ["detail", "evidence", "fix", "verification"] as const;

export function Findings() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const [openOnly, setOpenOnly] = useState(false);
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  const findings = useAsync(
    (signal) =>
      api.get<Finding[]>(
        `/projects/${projectId}/findings`,
        { severity, status, open_only: openOnly || undefined },
        signal,
      ),
    [projectId, severity, status, openOnly],
  );

  return (
    <>
      <div className="row-wrap">
        <select value={severity} onChange={(e) => setSeverity(e.target.value)} aria-label="Severity">
          <option value="">All severities</option>
          {SEVERITIES.map((value) => (
            <option key={value} value={value}>
              {label(value)}
            </option>
          ))}
        </select>
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="">All statuses</option>
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {label(value)}
            </option>
          ))}
        </select>
        <label className="check">
          <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
          <span>Open only</span>
        </label>
        <div className="spacer" />
        <button className="btn-primary" onClick={() => setCreating(true)}>
          New finding
        </button>
      </div>

      <Panel title="Findings" flush>
        <Loadable
          state={findings}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No findings"
                body="Findings are raised from a failed result, or by hand when a tester sees a defect."
                action={
                  <button className="btn-primary" onClick={() => setCreating(true)}>
                    New finding
                  </button>
                }
              />
            </div>
          }
        >
          {(rows) => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Severity</th>
                    <th>Title</th>
                    <th>Status</th>
                    <th>Build</th>
                    <th>Raised</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        <Badge value={row.severity} />
                      </td>
                      <td className="truncate" style={{ maxWidth: 320 }}>
                        {row.title}
                        {row.possible_duplicate_of && (
                          <span className="small muted"> · possible duplicate</span>
                        )}
                      </td>
                      <td>
                        <Badge value={row.status} />
                      </td>
                      <td className="small mono truncate" style={{ maxWidth: 140 }}>
                        {row.build_reference || "—"}
                      </td>
                      <td className="small muted">{formatDate(row.created_at)}</td>
                      <td>
                        <button className="btn-sm" onClick={() => setOpenId(row.id)}>
                          Open
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Loadable>
      </Panel>

      {creating && (
        <CreateFinding
          projectId={projectId}
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            findings.reload();
          }}
        />
      )}
      {openId && (
        <FindingDrawer
          findingId={openId}
          projectId={projectId}
          onClose={() => setOpenId(null)}
          onChanged={findings.reload}
        />
      )}
    </>
  );
}

function CreateFinding({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [form, setForm] = useState({
    title: "",
    description: "",
    severity: "major",
    priority: "medium",
    expected_result: "",
    actual_result: "",
    build_reference: "",
  });
  const [steps, setSteps] = useState("");
  const create = useAction(() =>
    api.post<Finding>(`/projects/${projectId}/findings`, {
      ...form,
      reproduction_steps: steps
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
    }),
  );
  const fieldErrors = create.error && "fieldErrors" in create.error ? create.error.fieldErrors : {};

  return (
    <Modal
      title="New finding"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={create.pending || form.title.trim().length < 3}
            onClick={() => create.run().then((row) => row && onCreated())}
          >
            {create.pending ? "Saving…" : "Create finding"}
          </button>
        </>
      }
    >
      <div className="col">
        {create.error && <ErrorNote error={create.error} />}
        <Field label="Title" error={fieldErrors["title"]}>
          <input
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
            autoFocus
          />
        </Field>
        <Field label="Description" error={fieldErrors["description"]}>
          <textarea
            rows={3}
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
          />
        </Field>
        <div className="grid grid-3">
          <Field label="Severity">
            <select
              value={form.severity}
              onChange={(e) => setForm({ ...form, severity: e.target.value })}
            >
              {SEVERITIES.map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Priority">
            <select
              value={form.priority}
              onChange={(e) => setForm({ ...form, priority: e.target.value })}
            >
              {["critical", "high", "medium", "low"].map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Build reference">
            <input
              className="mono"
              value={form.build_reference}
              onChange={(e) => setForm({ ...form, build_reference: e.target.value })}
            />
          </Field>
        </div>
        <div className="grid grid-2">
          <Field label="Expected">
            <textarea
              rows={2}
              value={form.expected_result}
              onChange={(e) => setForm({ ...form, expected_result: e.target.value })}
            />
          </Field>
          <Field label="Actual">
            <textarea
              rows={2}
              value={form.actual_result}
              onChange={(e) => setForm({ ...form, actual_result: e.target.value })}
            />
          </Field>
        </div>
        <Field label="Reproduction steps" hint="One per line. No real credentials.">
          <textarea rows={4} value={steps} onChange={(e) => setSteps(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}

function FindingDrawer({
  findingId,
  projectId,
  onClose,
  onChanged,
}: {
  findingId: string;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [tab, setTab] = useState<(typeof DETAIL_TABS)[number]>("detail");
  const detail = useAsync(
    (signal) =>
      api.get<FindingDetail>(`/findings/${findingId}`, { project_id: projectId }, signal),
    [findingId, projectId],
  );

  return (
    <Drawer title="Finding" subtitle={findingId} onClose={onClose}>
      <Loadable state={detail}>
        {(data) => (
          <div className="col">
            <Tabs tabs={DETAIL_TABS} active={tab} onChange={setTab} />
            {tab === "detail" && (
              <DetailTab
                data={data}
                projectId={projectId}
                onChanged={() => {
                  detail.reload();
                  onChanged();
                }}
              />
            )}
            {tab === "evidence" && <EvidenceTab data={data} projectId={projectId} />}
            {tab === "fix" && <FixTab findingId={findingId} projectId={projectId} />}
            {tab === "verification" && (
              <VerificationTab
                data={data}
                projectId={projectId}
                onChanged={() => {
                  detail.reload();
                  onChanged();
                }}
              />
            )}
          </div>
        )}
      </Loadable>
    </Drawer>
  );
}

function DetailTab({
  data,
  projectId,
  onChanged,
}: {
  data: FindingDetail;
  projectId: string;
  onChanged: () => void;
}) {
  const finding = data.finding;
  const [severity, setSeverity] = useState(finding.severity);
  const [status, setStatus] = useState(finding.status);
  const [triage, setTriage] = useState<TriageResult | null>(null);

  const save = useAction(() =>
    api.patch<Finding>(`/findings/${finding.id}`, { severity, status }, { project_id: projectId }),
  );
  const runTriage = useAction(() =>
    api.post<TriageResult>(`/findings/${finding.id}/triage`, undefined, {
      project_id: projectId,
    }),
  );

  const dirty = severity !== finding.severity || status !== finding.status;

  return (
    <div className="col">
      {save.error && <ErrorNote error={save.error} />}
      {runTriage.error && <ErrorNote error={runTriage.error} />}
      <h3 style={{ margin: 0 }}>{finding.title}</h3>
      {finding.description && <p className="small">{finding.description}</p>}
      <KeyValue
        items={[
          ["Raised", formatDate(finding.created_at)],
          ["Updated", formatDate(finding.updated_at)],
          ["Browser", `${finding.browser || "—"} ${finding.viewport}`],
          ["Build", finding.build_reference || "—"],
          ["Expected", finding.expected_result || "—"],
          ["Actual", finding.actual_result || "—"],
        ]}
      />
      {finding.reproduction_steps.length > 0 && (
        <Panel title="Reproduction steps">
          <ol className="small">
            {finding.reproduction_steps.map((step, index) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
        </Panel>
      )}

      <div className="grid grid-2">
        <Field label="Severity">
          <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
            {SEVERITIES.map((value) => (
              <option key={value} value={value}>
                {label(value)}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="Status"
          hint="Verified is reached only through a verification run, never by editing."
        >
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.filter((value) => value !== "verified" || status === "verified").map(
              (value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ),
            )}
          </select>
        </Field>
      </div>
      <div className="row">
        <button
          className="btn-primary btn-sm"
          disabled={!dirty || save.pending}
          onClick={() => save.run().then((row) => row && onChanged())}
        >
          {save.pending ? "Saving…" : "Save"}
        </button>
        <div className="spacer" />
        <button
          className="btn-sm"
          disabled={runTriage.pending}
          onClick={() =>
            runTriage.run().then((result) => {
              if (result) {
                setTriage(result);
                onChanged();
              }
            })
          }
        >
          {runTriage.pending ? "Asking the triage agent…" : "Suggest severity and duplicates"}
        </button>
      </div>

      {finding.possible_duplicate_of && (
        <Note tone="warn">
          Flagged as a possible duplicate of {finding.possible_duplicate_of} with confidence{" "}
          {Math.round(finding.duplicate_confidence * 100)}%. Nothing was merged — that stays your
          call.
        </Note>
      )}
      {triage && (
        <Panel title="Triage suggestion">
          <div className="col">
            <Note>{triage.note}</Note>
            <KeyValue
              items={Object.entries(triage.suggestion).map(([key, value]) => [
                label(key),
                typeof value === "object" ? JSON.stringify(value) : String(value ?? "—"),
              ])}
            />
          </div>
        </Panel>
      )}
    </div>
  );
}

function EvidenceTab({ data, projectId }: { data: FindingDetail; projectId: string }) {
  const { steps, artifacts, failing_step } = data.evidence;
  const images = artifacts.filter((a) => a.content_type.startsWith("image/"));
  const files = artifacts.filter((a) => !a.content_type.startsWith("image/"));

  if (artifacts.length === 0 && steps.length === 0) {
    return (
      <EmptyState
        title="No evidence attached"
        body="Evidence arrives with a finding raised from an automated result. Manually raised findings start empty."
      />
    );
  }

  return (
    <div className="col">
      <Note>URLs and step text are redacted before they leave the server.</Note>
      {failing_step && (
        <Note tone="err">
          Failed at step {Number(failing_step["index"]) + 1}: {String(failing_step["action"])}{" "}
          {String(failing_step["target"] ?? "")} — {String(failing_step["actual"] ?? "")}
        </Note>
      )}
      {steps.length > 0 && (
        <div className="steps">
          {steps.map((step, index) => (
            <div className="step" key={index}>
              <span className="step-index">{Number(step["index"]) + 1}</span>
              <div className="col" style={{ gap: 2, minWidth: 0 }}>
                <span className="small">
                  <strong>{String(step["action"])}</strong>{" "}
                  <span className="mono">{String(step["target"] ?? "")}</span>
                </span>
                {step["expected"] ? (
                  <span className="small muted">Expected: {String(step["expected"])}</span>
                ) : null}
                {step["actual"] ? (
                  <span className="small muted">Actual: {String(step["actual"])}</span>
                ) : null}
                {step["url"] ? (
                  <span className="small faint mono truncate">{String(step["url"])}</span>
                ) : null}
              </div>
              <div className="col" style={{ gap: 2, alignItems: "flex-end" }}>
                <Badge value={String(step["status"])} />
                <span className="small faint">
                  {formatDuration(step["duration_ms"] as number | null)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
      {images.length > 0 && (
        <div className="gallery">
          {images.map((artifact) => (
            <figure key={artifact.id}>
              <a href={artifactUrl(artifact.id, projectId)} target="_blank" rel="noreferrer">
                <img
                  src={artifactUrl(artifact.id, projectId)}
                  alt={artifact.label || artifact.type}
                  loading="lazy"
                />
              </a>
              <figcaption>{artifact.label || label(artifact.type)}</figcaption>
            </figure>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="row-wrap">
          {files.map((artifact) => (
            <a
              key={artifact.id}
              className="btn btn-sm"
              href={artifactUrl(artifact.id, projectId)}
              target="_blank"
              rel="noreferrer"
            >
              {artifact.label || label(artifact.type)}
            </a>
          ))}
        </div>
      )}
    </div>
  );
}

function FixTab({ findingId, projectId }: { findingId: string; projectId: string }) {
  const [useAi, setUseAi] = useState(true);
  const [prompts, setPrompts] = useState<FixPrompts | null>(null);
  const [copied, setCopied] = useState("");
  const generate = useAction(() =>
    api.post<FixPrompts>(
      `/findings/${findingId}/generate-fix-prompt`,
      { use_ai: useAi },
      { project_id: projectId },
    ),
  );

  const copy = (name: string, text: string) => {
    void navigator.clipboard?.writeText(text).then(
      () => setCopied(name),
      () => setCopied(""),
    );
  };

  return (
    <div className="col">
      {generate.error && <ErrorNote error={generate.error} />}
      <Note>
        A prompt for the developer, not an automatic edit. Verity QA never changes application
        source code. Credentials, environment URLs and test account notes are left out by
        construction.
      </Note>
      <div className="row">
        <label className="check">
          <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
          <span>Let an agent polish the wording</span>
        </label>
        <div className="spacer" />
        <button
          className="btn-primary btn-sm"
          disabled={generate.pending}
          onClick={() => generate.run().then((result) => result && setPrompts(result))}
        >
          {generate.pending ? "Writing…" : prompts ? "Regenerate" : "Generate fix prompts"}
        </button>
      </div>

      {prompts && (
        <>
          <Note tone={prompts.source === "ai_polished" ? "info" : "warn"}>
            {prompts.note ?? `Source: ${label(prompts.source)}`}
          </Note>
          {(
            [
              ["Claude Code", prompts.claude_code_prompt],
              ["ChatGPT", prompts.chatgpt_prompt],
            ] as const
          ).map(([name, text]) => (
            <Panel
              key={name}
              title={name}
              actions={
                <button className="btn-sm" onClick={() => copy(name, text)}>
                  {copied === name ? "Copied" : "Copy"}
                </button>
              }
            >
              <pre className="log">{text}</pre>
            </Panel>
          ))}
        </>
      )}
    </div>
  );
}

function VerificationTab({
  data,
  projectId,
  onChanged,
}: {
  data: FindingDetail;
  projectId: string;
  onChanged: () => void;
}) {
  const finding = data.finding;
  const envs = useAsync(
    (signal) =>
      api.get<Environment[]>(`/projects/${projectId}/environments`, undefined, signal),
    [projectId],
  );
  const suites = useAsync(
    (signal) => api.get<SuiteBundle[]>(`/projects/${projectId}/suites`, undefined, signal),
    [projectId],
  );
  const [envId, setEnvId] = useState(finding.environment_id ?? "");
  const [suiteId, setSuiteId] = useState("");
  const [build, setBuild] = useState(finding.build_reference);

  const ready = useAction(() =>
    api.post<Finding>(`/findings/${finding.id}/ready`, undefined, {
      project_id: projectId,
      build_reference: build,
    }),
  );
  const verify = useAction(() =>
    api.post<{ verification: VerificationRun; plan: Record<string, unknown>; note: string }>(
      `/findings/${finding.id}/verify`,
      { environment_id: envId || null, regression_suite_id: suiteId || null, build_reference: build },
      { project_id: projectId },
    ),
  );

  const authorized = (envs.data ?? []).filter((e) => e.authorization_confirmed_at && e.active);
  const regression = (suites.data ?? []).filter((row) => row.suite.is_regression);

  return (
    <div className="col">
      {ready.error && <ErrorNote error={ready.error} />}
      {verify.error && <ErrorNote error={verify.error} />}
      <Note>
        Verification reruns the failing test, the tests linked to the same requirement and an
        optional regression suite, then compares the new run with the original. It never edits
        application code; a still-failing test reopens the finding.
      </Note>

      <div className="grid grid-2">
        <Field label="Build reference" hint="The build the developer says contains the fix.">
          <input className="mono" value={build} onChange={(e) => setBuild(e.target.value)} />
        </Field>
        <Field label="Environment" hint="Must be authorized and active.">
          <select value={envId} onChange={(e) => setEnvId(e.target.value)}>
            <option value="">Use the environment from the original run</option>
            {authorized.map((env) => (
              <option key={env.id} value={env.id}>
                {env.name}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="Regression suite" hint="Optional. Only suites marked as regression are listed.">
        <select value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
          <option value="">No regression suite</option>
          {regression.map((row) => (
            <option key={row.suite.id} value={row.suite.id}>
              {row.suite.name} ({row.test_case_ids.length})
            </option>
          ))}
        </select>
      </Field>

      <div className="row">
        <button
          className="btn-sm"
          disabled={ready.pending || finding.status === "ready_for_verification"}
          onClick={() => ready.run().then((row) => row && onChanged())}
        >
          {finding.status === "ready_for_verification"
            ? "Marked ready"
            : ready.pending
              ? "Marking…"
              : "Mark fix ready"}
        </button>
        <div className="spacer" />
        <button
          className="btn-primary btn-sm"
          disabled={verify.pending}
          onClick={() => verify.run().then((result) => result && onChanged())}
        >
          {verify.pending ? "Queueing…" : "Verify the fix"}
        </button>
      </div>

      <Panel title="Verification history" flush>
        {data.verifications.length === 0 ? (
          <div className="panel-body">
            <EmptyState
              title="Not verified yet"
              body="Each attempt is kept here with its comparison against the original run."
            />
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Build</th>
                  <th>Summary</th>
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {data.verifications.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <Badge value={row.status} />
                      {row.reopened_finding && <span className="small muted"> reopened</span>}
                    </td>
                    <td className="small mono truncate" style={{ maxWidth: 120 }}>
                      {row.build_reference || "—"}
                    </td>
                    <td className="small">{row.summary || "—"}</td>
                    <td className="small muted">{formatDate(row.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
