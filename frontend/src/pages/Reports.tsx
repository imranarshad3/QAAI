import { useState } from "react";
import { api, exportUrl } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { CoverageRow, Report, ReportData, TestRun, Traceability } from "../lib/types";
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
  StackBar,
  Stat,
  Tabs,
  TrendChart,
  formatDate,
  label,
} from "../components/ui";

const TABS = ["traceability", "reports"] as const;
/** Formats report_service.render accepts, with the label each one gets. */
const FORMATS = [
  ["html", "HTML"],
  ["markdown", "Markdown"],
  ["csv", "Coverage CSV"],
  ["findings.csv", "Findings CSV"],
  ["json", "JSON"],
] as const;

interface Analytics {
  coverage: ReportData["coverage"];
  runs: {
    runs_total: number;
    results_total: number;
    by_status: Record<string, number>;
    pass_rate: number | null;
    daily: Array<{ date: string; passed: number; failed: number; blocked: number }>;
  };
  days: number;
}

export function Reports() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("traceability");
  return (
    <>
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {tab === "traceability" ? (
        <TraceabilityTab projectId={projectId} />
      ) : (
        <ReportsTab projectId={projectId} />
      )}
    </>
  );
}

function TraceabilityTab({ projectId }: { projectId: string }) {
  const trace = useAsync(
    (signal) =>
      api.get<Traceability>(`/projects/${projectId}/traceability`, undefined, signal),
    [projectId],
  );
  const analytics = useAsync(
    (signal) => api.get<Analytics>(`/projects/${projectId}/analytics`, { days: 30 }, signal),
    [projectId],
  );
  const [state, setState] = useState("");
  const [open, setOpen] = useState<CoverageRow | null>(null);

  return (
    <Loadable state={trace}>
      {(data) => {
        const rows = state
          ? data.requirements.filter((row) => row.coverage_state === state)
          : data.requirements;
        const states = data.summary.by_state ?? {};
        return (
          <div className="col">
            <div className="grid grid-4">
              <Stat label="Requirements" value={data.summary.requirements_total} />
              <Stat
                label="Covered"
                value={data.summary.requirements_covered}
                hint={
                  data.summary.coverage_percentage === null
                    ? "No requirements yet"
                    : `${data.summary.coverage_percentage}% of all requirements`
                }
              />
              <Stat
                label="Unlinked"
                value={data.summary.unlinked_requirements ?? 0}
                hint="No test case points at them"
              />
              <Stat
                label="Orphan cases"
                value={data.orphan_test_cases?.length ?? 0}
                hint="Cases with no requirement"
              />
            </div>

            <Panel title="Coverage by state">
              <StackBar
                parts={[
                  { value: states["passing"] ?? 0, tone: "pass", label: "Passing" },
                  { value: states["failing"] ?? 0, tone: "fail", label: "Failing" },
                  { value: states["blocked"] ?? 0, tone: "warn", label: "Blocked" },
                  { value: states["not_run"] ?? 0, tone: "info", label: "Not run" },
                  { value: states["uncovered"] ?? 0, tone: "neutral", label: "Uncovered" },
                ]}
              />
            </Panel>

            <Panel title="Results per day" actions={<span className="small muted">Last 30 days</span>}>
              <TrendChart days={analytics.data?.runs.daily ?? []} />
            </Panel>

            <Panel
              title="Traceability matrix"
              flush
              actions={
                <select
                  value={state}
                  onChange={(e) => setState(e.target.value)}
                  aria-label="Coverage state"
                >
                  <option value="">All states</option>
                  {Object.keys(states).map((key) => (
                    <option key={key} value={key}>
                      {label(key)}
                    </option>
                  ))}
                </select>
              }
            >
              {rows.length === 0 ? (
                <div className="panel-body">
                  <EmptyState
                    title="Nothing to trace yet"
                    body="Import requirements, then link test cases to them to build the matrix."
                  />
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Key</th>
                        <th>Requirement</th>
                        <th>Priority</th>
                        <th>Criteria</th>
                        <th>Cases</th>
                        <th>Coverage</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row) => (
                        <tr key={row.requirement_id}>
                          <td className="small mono">{row.external_key || "—"}</td>
                          <td className="truncate" style={{ maxWidth: 300 }}>
                            {row.title}
                            {row.ambiguities > 0 && (
                              <span className="small muted"> · {row.ambiguities} ambiguity</span>
                            )}
                          </td>
                          <td>
                            <Badge value={row.priority} plain />
                          </td>
                          <td className="nums">{row.acceptance_criteria_count}</td>
                          <td className="nums">{row.linked_cases.length}</td>
                          <td>
                            <Badge value={row.coverage_state} />
                          </td>
                          <td>
                            <button className="btn-sm" onClick={() => setOpen(row)}>
                              Open
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>

            {data.orphan_test_cases && data.orphan_test_cases.length > 0 && (
              <Panel title="Test cases with no requirement">
                <ul className="small">
                  {data.orphan_test_cases.map((row) => (
                    <li key={row.test_case_id ?? row.id}>{row.title}</li>
                  ))}
                </ul>
              </Panel>
            )}

            {open && (
              <Drawer title={open.title} subtitle={open.external_key} onClose={() => setOpen(null)}>
                <div className="col">
                  <KeyValue
                    items={[
                      ["Coverage", <Badge key="c" value={open.coverage_state} />],
                      ["Requirement status", <Badge key="s" value={open.status} />],
                      ["Priority", label(open.priority)],
                      ["Acceptance criteria", open.acceptance_criteria_count],
                      ["Ambiguities", open.ambiguities],
                    ]}
                  />
                  {open.linked_cases.length === 0 ? (
                    <EmptyState
                      title="No linked test cases"
                      body="This requirement is not covered. Generate or write a case against it."
                    />
                  ) : (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Case</th>
                            <th>Automation</th>
                            <th>Latest result</th>
                          </tr>
                        </thead>
                        <tbody>
                          {open.linked_cases.map((row) => (
                            <tr key={row.test_case_id}>
                              <td className="truncate" style={{ maxWidth: 260 }}>
                                {row.title}
                              </td>
                              <td>
                                <Badge value={row.automation_status} plain />
                              </td>
                              <td>
                                <Badge value={row.latest_status} />
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </Drawer>
            )}
          </div>
        );
      }}
    </Loadable>
  );
}

function ReportsTab({ projectId }: { projectId: string }) {
  const reports = useAsync(
    (signal) => api.get<Report[]>(`/projects/${projectId}/reports`, undefined, signal),
    [projectId],
  );
  const [building, setBuilding] = useState(false);
  const [open, setOpen] = useState<Report | null>(null);

  return (
    <>
      <div className="row-wrap">
        <p className="muted" style={{ margin: 0, maxWidth: "58ch" }}>
          A report is a snapshot of what the stored results say at the moment it is built. Exports
          contain no credentials and no environment URLs.
        </p>
        <div className="spacer" />
        <button className="btn-primary" onClick={() => setBuilding(true)}>
          Build report
        </button>
      </div>

      <Panel title="Reports" flush>
        <Loadable
          state={reports}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No reports yet"
                body="Build one for the whole project, or for a single run."
                action={
                  <button className="btn-primary" onClick={() => setBuilding(true)}>
                    Build report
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
                    <th>Title</th>
                    <th>Type</th>
                    <th>Narrative</th>
                    <th>Built</th>
                    <th>Export</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td className="truncate" style={{ maxWidth: 280 }}>
                        {row.title}
                      </td>
                      <td className="small">{label(row.report_type)}</td>
                      <td className="small muted">
                        {row.generated_by_agent ? "Written by agent" : "Counts only"}
                      </td>
                      <td className="small muted">{formatDate(row.created_at)}</td>
                      <td>
                        <div className="row">
                          {FORMATS.map(([format, name]) => (
                            <a
                              key={format}
                              className="btn btn-sm"
                              href={exportUrl(row.id, projectId, format)}
                              title={`Download ${name}`}
                            >
                              {name}
                            </a>
                          ))}
                        </div>
                      </td>
                      <td>
                        <button className="btn-sm" onClick={() => setOpen(row)}>
                          Preview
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

      {building && (
        <BuildReport
          projectId={projectId}
          onClose={() => setBuilding(false)}
          onBuilt={(report) => {
            setBuilding(false);
            reports.reload();
            setOpen(report);
          }}
        />
      )}
      {open && <ReportPreview report={open} projectId={projectId} onClose={() => setOpen(null)} />}
    </>
  );
}

function BuildReport({
  projectId,
  onClose,
  onBuilt,
}: {
  projectId: string;
  onClose: () => void;
  onBuilt: (report: Report) => void;
}) {
  const runs = useAsync(
    (signal) => api.get<TestRun[]>(`/projects/${projectId}/runs`, { limit: 30 }, signal),
    [projectId],
  );
  const [title, setTitle] = useState("");
  const [runId, setRunId] = useState("");
  const [useAi, setUseAi] = useState(true);
  const build = useAction(() =>
    api.post<Report>(`/projects/${projectId}/reports`, {
      title,
      run_id: runId || null,
      use_ai: useAi,
    }),
  );

  return (
    <Modal
      title="Build report"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={build.pending}
            onClick={() => build.run().then((report) => report && onBuilt(report))}
          >
            {build.pending ? "Building…" : "Build"}
          </button>
        </>
      }
    >
      <div className="col">
        {build.error && <ErrorNote error={build.error} />}
        <Field label="Title" hint="Optional. A default is used when left blank.">
          <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        </Field>
        <Field label="Scope" hint="A run report covers one execution; otherwise the whole project.">
          <select value={runId} onChange={(e) => setRunId(e.target.value)}>
            <option value="">Whole project</option>
            {(runs.data ?? []).map((run) => (
              <option key={run.id} value={run.id}>
                {formatDate(run.queued_at)} — {run.status}
                {run.build_reference && ` — ${run.build_reference}`}
              </option>
            ))}
          </select>
        </Field>
        <label className="check">
          <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
          <span>Let an agent write the narrative</span>
        </label>
        <Note>
          Without a provider key the report is still built; it then carries the counts and no
          narrative.
        </Note>
      </div>
    </Modal>
  );
}

function ReportPreview({
  report,
  projectId,
  onClose,
}: {
  report: Report;
  projectId: string;
  onClose: () => void;
}) {
  const data = report.content.data;
  const coverage = data?.coverage;
  const runs = data?.runs;
  const findings = data?.findings ?? {};

  return (
    <Drawer
      title={report.title}
      subtitle={`${label(report.report_type)} · ${formatDate(report.created_at)}`}
      onClose={onClose}
      footer={
        <div className="row">
          {FORMATS.map(([format, name]) => (
            <a key={format} className="btn btn-sm" href={exportUrl(report.id, projectId, format)}>
              Download {name}
            </a>
          ))}
        </div>
      }
    >
      <div className="col">
        {report.narrative ? (
          <Panel title="Narrative">
            <p className="small" style={{ whiteSpace: "pre-wrap" }}>
              {report.narrative}
            </p>
          </Panel>
        ) : (
          <Note tone="warn">
            No narrative was written for this report. The figures below are the stored counts.
          </Note>
        )}

        {report.limitations.length > 0 && (
          <Panel title="Limitations">
            <ul className="small">
              {report.limitations.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          </Panel>
        )}

        {coverage && (
          <Panel title="Coverage">
            <KeyValue
              items={[
                ["Requirements", coverage.requirements_total],
                ["Covered", coverage.requirements_covered],
                [
                  "Coverage",
                  coverage.coverage_percentage === null
                    ? "No requirements yet"
                    : `${coverage.coverage_percentage}%`,
                ],
              ]}
            />
          </Panel>
        )}

        {runs && (
          <Panel title="Execution">
            <KeyValue
              items={[
                ["Runs", runs.runs_total],
                ["Results", runs.results_total ?? 0],
                [
                  "Pass rate",
                  runs.pass_rate === null || runs.pass_rate === undefined
                    ? "No results yet"
                    : `${runs.pass_rate}%`,
                ],
                [
                  "By status",
                  Object.entries(runs.by_status ?? {})
                    .map(([status, count]) => `${count} ${status}`)
                    .join(" · ") || "—",
                ],
              ]}
            />
          </Panel>
        )}

        {Object.keys(findings).length > 0 && (
          <Panel title="Findings">
            <KeyValue
              items={Object.entries(findings).map(([key, value]) => [label(key), value])}
            />
          </Panel>
        )}
      </div>
    </Drawer>
  );
}
