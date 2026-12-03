import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useAsync } from "../lib/hooks";
import type { CoverageSummary, Finding, RunStats, TestRun } from "../lib/types";
import { useProjects } from "../project";
import { ProjectGate } from "../components/ProjectGate";
import {
  Badge,
  EmptyState,
  Loadable,
  Panel,
  StackBar,
  Stat,
  TrendChart,
  formatDate,
} from "../components/ui";

interface Analytics {
  coverage: CoverageSummary;
  runs: RunStats;
  orphan_test_cases: unknown[];
}

const RANGES = [7, 30, 90];
const SEVERITIES = ["critical", "major", "minor", "trivial"];

export function Overview() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const { project } = useProjects();
  const [range, setRange] = useState(30);

  const analytics = useAsync(
    (signal) => api.get<Analytics>(`/projects/${projectId}/analytics`, { days: range }, signal),
    [projectId, range],
  );
  const runs = useAsync(
    (signal) => api.get<TestRun[]>(`/projects/${projectId}/runs`, { limit: 5 }, signal),
    [projectId],
  );
  const findings = useAsync(
    (signal) => api.get<Finding[]>(`/projects/${projectId}/findings`, { open_only: true }, signal),
    [projectId],
  );

  const open = findings.data ?? [];

  return (
    <>
      <div className="row-wrap">
        <div className="col" style={{ gap: 2 }}>
          <h2>{project?.name ?? "Project"} health</h2>
          <span className="small muted">
            Every figure is counted from stored runs and findings. Nothing here is estimated.
          </span>
        </div>
        <div className="spacer" />
        <div className="row" role="group" aria-label="Date range">
          {RANGES.map((days) => (
            <button
              key={days}
              className={days === range ? "btn-primary btn-sm" : "btn-sm"}
              aria-pressed={days === range}
              onClick={() => setRange(days)}
            >
              {days} days
            </button>
          ))}
        </div>
      </div>

      <div className="row-wrap">
        <Link className="btn btn-primary" to="/runs">
          Create run
        </Link>
        <Link className="btn" to="/requirements">
          Import requirements
        </Link>
        <Link className="btn" to="/projects">
          New project
        </Link>
      </div>

      <Loadable state={analytics}>
        {(data) => (
          <>
            <div className="grid grid-4">
              <Stat
                label="Requirements covered"
                value={
                  data.coverage.coverage_percentage === null
                    ? "—"
                    : `${data.coverage.coverage_percentage}%`
                }
                hint={`${data.coverage.requirements_covered} of ${data.coverage.requirements_total}`}
              />
              <Stat
                label="Runs in range"
                value={data.runs.runs_total ?? 0}
                hint={`${data.runs.results_total ?? 0} test results`}
              />
              <Stat
                label="Pass rate"
                value={
                  data.runs.pass_rate === null || data.runs.pass_rate === undefined
                    ? "—"
                    : `${data.runs.pass_rate}%`
                }
                hint="Of results in this range"
              />
              <Stat
                label="Open findings"
                value={open.length}
                hint={`${open.filter((f) => f.severity === "critical").length} critical`}
              />
            </div>

            <div className="grid grid-2">
              <Panel title="Test trend">
                <TrendChart days={data.runs.daily ?? []} />
              </Panel>
              <Panel title="Requirements coverage">
                <div className="col">
                  <StackBar
                    parts={[
                      { value: data.coverage.by_state?.passing ?? 0, tone: "pass", label: "Passing" },
                      {
                        value: data.coverage.by_state?.partially_verified ?? 0,
                        tone: "info",
                        label: "Partially verified",
                      },
                      { value: data.coverage.by_state?.failing ?? 0, tone: "fail", label: "Failing" },
                      { value: data.coverage.by_state?.blocked ?? 0, tone: "warn", label: "Blocked" },
                      {
                        value: data.coverage.by_state?.covered_not_run ?? 0,
                        tone: "neutral",
                        label: "Not run",
                      },
                      {
                        value: data.coverage.by_state?.uncovered ?? 0,
                        tone: "neutral",
                        label: "Uncovered",
                      },
                    ]}
                  />
                  <Link className="small" to="/reports">
                    Open the traceability matrix
                  </Link>
                </div>
              </Panel>
            </div>
          </>
        )}
      </Loadable>

      <div className="grid grid-2">
        <Panel
          title="Recent runs"
          actions={
            <Link className="btn btn-sm" to="/runs">
              All runs
            </Link>
          }
          flush
        >
          <Loadable
            state={runs}
            empty={
              <EmptyState
                title="No runs yet"
                body="Authorize an environment, then start a run from the Test Runs screen."
              />
            }
          >
            {(rows) => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Status</th>
                      <th>Queued</th>
                      <th>Browser</th>
                      <th>Build</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((run) => (
                      <tr key={run.id}>
                        <td>
                          <Badge value={run.status} />
                        </td>
                        <td className="small muted">{formatDate(run.queued_at)}</td>
                        <td className="small">
                          {run.browser} · {run.viewport}
                        </td>
                        <td className="small mono truncate">{run.build_reference || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Loadable>
        </Panel>

        <Panel
          title="Open findings by severity"
          actions={
            <Link className="btn btn-sm" to="/findings">
              All findings
            </Link>
          }
        >
          <Loadable
            state={findings}
            empty={
              <EmptyState
                title="No open findings"
                body="Findings appear when a run fails or when you record one by hand. An empty list is not proof of correctness."
              />
            }
          >
            {() => (
              <div className="col">
                {SEVERITIES.map((severity) => (
                  <div key={severity} className="row">
                    <Badge value={severity} />
                    <span className="spacer" />
                    <span className="nums">
                      {open.filter((f) => f.severity === severity).length}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Loadable>
        </Panel>
      </div>
    </>
  );
}
