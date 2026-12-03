import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, artifactUrl, subscribeRun, type RunEvent } from "../lib/api";
import { useAction, useAsync, useLocalStorage } from "../lib/hooks";
import type {
  Environment,
  ResultBundle,
  RunDetail,
  TestCase,
  TestRun,
  TestSuite,
  VisualComparison,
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

interface SuiteBundle {
  suite: TestSuite;
  test_case_ids: string[];
}

const APPROVABLE_ACTIONS = [
  { value: "submit_form", text: "Submit forms (creates data in the target system)" },
  { value: "upload_file", text: "Upload a file" },
  { value: "delete", text: "Delete something the test itself created" },
];

const DETAIL_TABS = ["results", "live", "visual"] as const;

export function TestRuns() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const { runId } = useParams();
  const navigate = useNavigate();
  const [starting, setStarting] = useState(false);
  const [manual, setManual] = useState(false);

  const runs = useAsync(
    (signal) => api.get<TestRun[]>(`/projects/${projectId}/runs`, { limit: 50 }, signal),
    [projectId],
  );

  return (
    <>
      <div className="row-wrap">
        <p className="muted" style={{ margin: 0, maxWidth: "58ch" }}>
          Automated runs execute one case at a time in a single browser worker. Manual results are
          recorded by a tester and never carry automated evidence.
        </p>
        <div className="spacer" />
        <button className="btn-sm" onClick={() => setManual(true)}>
          Record manual results
        </button>
        <button className="btn-primary" onClick={() => setStarting(true)}>
          New run
        </button>
      </div>

      <Panel title="Runs" flush>
        <Loadable
          state={runs}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No runs yet"
                body="Authorize an environment, mark cases as automated, then start a run."
                action={
                  <button className="btn-primary" onClick={() => setStarting(true)}>
                    New run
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
                    <th>Status</th>
                    <th>Queued</th>
                    <th>Trigger</th>
                    <th>Browser</th>
                    <th>Build</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((run) => (
                    <tr key={run.id}>
                      <td>
                        <Badge value={run.status} />
                        {run.cancel_requested && run.status === "running" && (
                          <span className="small muted"> stopping…</span>
                        )}
                      </td>
                      <td className="small muted">{formatDate(run.queued_at)}</td>
                      <td className="small">{label(run.trigger)}</td>
                      <td className="small">
                        {run.browser || "—"}
                        {run.viewport && ` · ${run.viewport}`}
                      </td>
                      <td className="small mono truncate" style={{ maxWidth: 160 }}>
                        {run.build_reference || "—"}
                      </td>
                      <td>
                        <button className="btn-sm" onClick={() => navigate(`/runs/${run.id}`)}>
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

      {starting && (
        <StartRun
          projectId={projectId}
          onClose={() => setStarting(false)}
          onStarted={(run) => {
            setStarting(false);
            runs.reload();
            navigate(`/runs/${run.id}`);
          }}
        />
      )}
      {manual && (
        <ManualRun
          projectId={projectId}
          onClose={() => setManual(false)}
          onSaved={() => {
            setManual(false);
            runs.reload();
          }}
        />
      )}
      {runId && (
        <RunDetailDrawer
          runId={runId}
          projectId={projectId}
          onClose={() => navigate("/runs")}
          onChanged={runs.reload}
        />
      )}
    </>
  );
}

function StartRun({
  projectId,
  onClose,
  onStarted,
}: {
  projectId: string;
  onClose: () => void;
  onStarted: (run: TestRun) => void;
}) {
  const envs = useAsync(
    (signal) => api.get<Environment[]>(`/projects/${projectId}/environments`, undefined, signal),
    [projectId],
  );
  const cases = useAsync(
    (signal) =>
      api.get<TestCase[]>(
        `/projects/${projectId}/test-cases`,
        { automation_status: "automated" },
        signal,
      ),
    [projectId],
  );
  const suites = useAsync(
    (signal) => api.get<SuiteBundle[]>(`/projects/${projectId}/suites`, undefined, signal),
    [projectId],
  );

  const authorized = (envs.data ?? []).filter((e) => e.authorization_confirmed_at && e.active);
  const [envId, setEnvId] = useState("");
  const [suiteId, setSuiteId] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  // Prefilled from the defaults stored on the Settings screen.
  const [browser, setBrowser] = useLocalStorage("verity.defaults.browser", "chromium");
  const [viewport, setViewport] = useLocalStorage("verity.defaults.viewport", "1440x900");
  const [build, setBuild] = useState("");
  const [approved, setApproved] = useState<string[]>([]);

  const start = useAction(() =>
    api.post<TestRun>(`/projects/${projectId}/runs`, {
      environment_id: envId || authorized[0]?.id,
      test_case_ids: picked,
      suite_id: suiteId || null,
      browser,
      viewport,
      build_reference: build,
      approved_actions: approved,
    }),
  );

  return (
    <Modal
      title="New run"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={
              start.pending ||
              authorized.length === 0 ||
              (picked.length === 0 && suiteId === "")
            }
            onClick={() => start.run().then((run) => run && onStarted(run))}
          >
            {start.pending ? "Queueing…" : "Queue run"}
          </button>
        </>
      }
    >
      <div className="col">
        {start.error && <ErrorNote error={start.error} />}
        {authorized.length === 0 && (
          <Note tone="warn">
            No authorized, active environment. Authorize one on the Environments screen first — a
            run against an unauthorized target is refused.
          </Note>
        )}
        <Field label="Environment">
          <select
            value={envId || (authorized[0]?.id ?? "")}
            onChange={(e) => setEnvId(e.target.value)}
            disabled={authorized.length === 0}
          >
            {authorized.length === 0 && <option value="">None authorized</option>}
            {authorized.map((env) => (
              <option key={env.id} value={env.id}>
                {env.name} — {env.base_url}
              </option>
            ))}
          </select>
        </Field>

        <Field label="Suite" hint="Optional. Its cases are added to the selection below.">
          <select value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
            <option value="">No suite</option>
            {(suites.data ?? []).map((row) => (
              <option key={row.suite.id} value={row.suite.id}>
                {row.suite.name} ({row.test_case_ids.length})
              </option>
            ))}
          </select>
        </Field>

        <Loadable
          state={cases}
          empty={
            <EmptyState
              title="No automated cases"
              body="Only cases marked automated and holding steps can run in the browser."
            />
          }
        >
          {(rows) => (
            <Field label="Cases" hint={`${picked.length} selected`}>
              <div className="col" style={{ gap: 4, maxHeight: 200, overflow: "auto" }}>
                {rows.map((row) => (
                  <label key={row.id} className="check">
                    <input
                      type="checkbox"
                      checked={picked.includes(row.id)}
                      onChange={(e) =>
                        setPicked((current) =>
                          e.target.checked
                            ? [...current, row.id]
                            : current.filter((id) => id !== row.id),
                        )
                      }
                    />
                    <span>{row.title}</span>
                  </label>
                ))}
              </div>
            </Field>
          )}
        </Loadable>

        <div className="grid grid-3">
          <Field label="Browser">
            <select value={browser} onChange={(e) => setBrowser(e.target.value)}>
              <option value="chromium">Chromium</option>
              <option value="firefox">Firefox</option>
              <option value="webkit">WebKit</option>
            </select>
          </Field>
          <Field label="Viewport">
            <input value={viewport} onChange={(e) => setViewport(e.target.value)} className="mono" />
          </Field>
          <Field label="Build reference" hint="Optional.">
            <input value={build} onChange={(e) => setBuild(e.target.value)} className="mono" />
          </Field>
        </div>

        <Field
          label="Approved state-changing actions"
          hint="Unchecked actions are refused mid-run. Payments, real email and SMS, purchases and publishing can never be approved."
        >
          <div className="col" style={{ gap: 4 }}>
            {APPROVABLE_ACTIONS.map((action) => (
              <label key={action.value} className="check">
                <input
                  type="checkbox"
                  checked={approved.includes(action.value)}
                  onChange={(e) =>
                    setApproved((current) =>
                      e.target.checked
                        ? [...current, action.value]
                        : current.filter((v) => v !== action.value),
                    )
                  }
                />
                <span>{action.text}</span>
              </label>
            ))}
          </div>
        </Field>
      </div>
    </Modal>
  );
}

function ManualRun({
  projectId,
  onClose,
  onSaved,
}: {
  projectId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const envs = useAsync(
    (signal) => api.get<Environment[]>(`/projects/${projectId}/environments`, undefined, signal),
    [projectId],
  );
  const cases = useAsync(
    (signal) => api.get<TestCase[]>(`/projects/${projectId}/test-cases`, undefined, signal),
    [projectId],
  );
  const [envId, setEnvId] = useState("");
  const [build, setBuild] = useState("");
  const [browser, setBrowser] = useState("");
  const [rows, setRows] = useState<Record<string, { status: string; actual: string }>>({});

  const save = useAction(() =>
    api.post<{ run: TestRun; results: number; note: string }>(
      `/projects/${projectId}/manual-runs`,
      {
        environment_id: envId || (envs.data ?? [])[0]?.id,
        build_reference: build,
        browser,
        results: Object.entries(rows).map(([id, row]) => ({
          test_case_id: id,
          status: row.status,
          actual_result: row.actual,
        })),
      },
    ),
  );

  const entered = Object.keys(rows).length;

  return (
    <Modal
      title="Record manual results"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={save.pending || entered === 0}
            onClick={() => save.run().then((result) => result && onSaved())}
          >
            {save.pending ? "Saving…" : `Save ${entered} result${entered === 1 ? "" : "s"}`}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        <Note>
          Nothing is executed here. These results are stored as entered by hand, with no
          screenshots or logs attached.
        </Note>
        <Field label="Environment tested">
          <select value={envId || ((envs.data ?? [])[0]?.id ?? "")} onChange={(e) => setEnvId(e.target.value)}>
            {(envs.data ?? []).length === 0 && <option value="">No environments</option>}
            {(envs.data ?? []).map((env) => (
              <option key={env.id} value={env.id}>
                {env.name}
              </option>
            ))}
          </select>
        </Field>
        <div className="grid grid-2">
          <Field label="Build reference" hint="Optional.">
            <input value={build} onChange={(e) => setBuild(e.target.value)} className="mono" />
          </Field>
          <Field label="Browser used" hint="Optional, free text.">
            <input value={browser} onChange={(e) => setBrowser(e.target.value)} />
          </Field>
        </div>

        <Loadable state={cases} empty={<EmptyState title="No test cases" body="Add a case first." />}>
          {(list) => (
            <div className="col" style={{ gap: 8, maxHeight: 320, overflow: "auto" }}>
              {list.map((row) => {
                const entry = rows[row.id];
                return (
                  <div key={row.id} className="col" style={{ gap: 4 }}>
                    <div className="row">
                      <span className="truncate" style={{ minWidth: 0 }}>
                        {row.title}
                      </span>
                      <div className="spacer" />
                      <select
                        value={entry?.status ?? ""}
                        aria-label={`Result for ${row.title}`}
                        onChange={(e) =>
                          setRows((current) => {
                            const next = { ...current };
                            if (e.target.value === "") delete next[row.id];
                            else
                              next[row.id] = {
                                status: e.target.value,
                                actual: current[row.id]?.actual ?? "",
                              };
                            return next;
                          })
                        }
                      >
                        <option value="">Not recorded</option>
                        <option value="passed">Passed</option>
                        <option value="failed">Failed</option>
                        <option value="blocked">Blocked</option>
                        <option value="skipped">Skipped</option>
                      </select>
                    </div>
                    {entry && entry.status !== "passed" && (
                      <input
                        placeholder="What actually happened"
                        value={entry.actual}
                        onChange={(e) =>
                          setRows((current) => ({
                            ...current,
                            [row.id]: { status: entry.status, actual: e.target.value },
                          }))
                        }
                      />
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </Loadable>
      </div>
    </Modal>
  );
}

function RunDetailDrawer({
  runId,
  projectId,
  onClose,
  onChanged,
}: {
  runId: string;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [tab, setTab] = useState<(typeof DETAIL_TABS)[number]>("results");
  const detail = useAsync(
    (signal) => api.get<RunDetail>(`/runs/${runId}`, { project_id: projectId }, signal),
    [runId, projectId],
  );
  const results = useAsync(
    (signal) =>
      api.get<ResultBundle[]>(
        `/runs/${runId}/results`,
        { project_id: projectId, include_steps: true },
        signal,
      ),
    [runId, projectId],
  );
  const cancel = useAction(() =>
    api.post<unknown>(`/runs/${runId}/cancel`, undefined, { project_id: projectId }),
  );

  const run = detail.data?.run;
  const live = run?.status === "queued" || run?.status === "running";
  const events = useRunEvents(runId, projectId, live, () => {
    detail.reload();
    results.reload();
    onChanged();
  });

  return (
    <Drawer
      title="Run"
      subtitle={runId}
      onClose={onClose}
      footer={
        <>
          <button
            className="btn-sm"
            disabled={!live || cancel.pending || run?.cancel_requested}
            onClick={() => cancel.run().then(() => detail.reload())}
          >
            {run?.cancel_requested ? "Stopping…" : "Stop run"}
          </button>
          <div className="spacer" />
          <span className="small muted">
            {detail.data?.queue.running ? "Worker busy" : "Worker idle"} ·{" "}
            {detail.data?.queue.queued ?? 0} queued
          </span>
        </>
      }
    >
      <Loadable state={detail}>
        {(data) => (
          <div className="col">
            {cancel.error && <ErrorNote error={cancel.error} />}
            <KeyValue
              items={[
                ["Status", <Badge key="s" value={data.run.status} />],
                ["Trigger", label(data.run.trigger)],
                ["Browser", `${data.run.browser || "—"} ${data.run.viewport}`],
                ["Build", data.run.build_reference || "—"],
                ["Queued", formatDate(data.run.queued_at)],
                ["Started", formatDate(data.run.started_at)],
                ["Completed", formatDate(data.run.completed_at)],
                [
                  "Results",
                  Object.entries(data.tally)
                    .map(([status, count]) => `${count} ${status}`)
                    .join(" · ") || "none yet",
                ],
              ]}
            />
            {data.run.error_summary && <Note tone="err">{data.run.error_summary}</Note>}
            {data.skipped.length > 0 && (
              <Note tone="warn">
                {data.skipped.length} selected case(s) were not executed:{" "}
                {data.skipped
                  .map((row) => `${String(row["title"])} (${String(row["reason"])})`)
                  .join("; ")}
              </Note>
            )}

            <Tabs tabs={DETAIL_TABS} active={tab} onChange={setTab} />

            {tab === "results" && (
              <Loadable
                state={results}
                empty={
                  <EmptyState
                    title="No results yet"
                    body={live ? "The run is still working through its cases." : "This run produced no results."}
                  />
                }
              >
                {(bundles) => (
                  <div className="col">
                    {bundles.map((bundle) => (
                      <ResultCard key={bundle.result.id} bundle={bundle} projectId={projectId} />
                    ))}
                  </div>
                )}
              </Loadable>
            )}

            {tab === "live" && (
              <Panel title={live ? "Live progress" : "Event log"}>
                {events.length === 0 ? (
                  <EmptyState
                    title="No events"
                    body={
                      live
                        ? "Waiting for the worker to report its first step."
                        : "The event backlog for this run is no longer in memory."
                    }
                  />
                ) : (
                  <div className="steps">
                    {events.map((event, index) => (
                      <div className="step" key={index}>
                        <span className="step-index">{index + 1}</span>
                        <div className="col" style={{ gap: 2, minWidth: 0 }}>
                          <strong className="small">{label(event.event)}</strong>
                          <span className="small muted truncate">{JSON.stringify(event.data)}</span>
                        </div>
                        <span className="small faint">{event.ts.slice(11, 19)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </Panel>
            )}

            {tab === "visual" && <RunVisual runId={runId} projectId={projectId} />}
          </div>
        )}
      </Loadable>
    </Drawer>
  );
}

/** Keeps the last events of a run. Opens the stream only while it can still move. */
function useRunEvents(
  runId: string,
  projectId: string,
  live: boolean,
  onTerminal: () => void,
): RunEvent[] {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const done = useRef(onTerminal);
  done.current = onTerminal;

  useEffect(() => {
    setEvents([]);
    if (!live) return;
    return subscribeRun(runId, projectId, (event) => {
      setEvents((current) => [...current.slice(-200), event]);
      if (event.event === "run_completed" || event.event === "run_blocked") done.current();
    });
  }, [runId, projectId, live]);

  return events;
}

function ResultCard({ bundle, projectId }: { bundle: ResultBundle; projectId: string }) {
  const { result, steps = [], artifacts } = bundle;
  const title = String(result.case_snapshot["title"] ?? result.test_case_id);
  const images = artifacts.filter((a) => a.content_type.startsWith("image/"));
  const logs = artifacts.filter((a) => !a.content_type.startsWith("image/"));

  return (
    <Panel
      title={
        <div className="col" style={{ gap: 2, minWidth: 0 }}>
          <span className="row">
            <Badge value={result.status} />
            <strong className="truncate">{title}</strong>
          </span>
          <span className="small muted">
            {formatDuration(result.duration_ms)} · attempt {result.attempt_number}
            {result.entered_manually && " · entered by hand"}
          </span>
        </div>
      }
    >
      <div className="col">
        {result.error_summary && <Note tone="err">{result.error_summary}</Note>}
        {result.actual_result && <p className="small">{result.actual_result}</p>}
        {result.notes && <p className="small muted">{result.notes}</p>}

        {steps.length > 0 && (
          <div className="steps">
            {steps.map((step) => (
              <div className="step" key={step.id}>
                <span className="step-index">{step.step_index + 1}</span>
                <div className="col" style={{ gap: 2, minWidth: 0 }}>
                  <span className="small">
                    <strong>{step.action}</strong>
                    {step.target && <span className="mono"> {step.target}</span>}
                  </span>
                  {step.expected && <span className="small muted">Expected: {step.expected}</span>}
                  {step.actual && <span className="small muted">Actual: {step.actual}</span>}
                  {step.url_at_step && (
                    <span className="small faint mono truncate">{step.url_at_step}</span>
                  )}
                </div>
                <div className="col" style={{ gap: 2, alignItems: "flex-end" }}>
                  <Badge value={step.status} />
                  <span className="small faint">{formatDuration(step.duration_ms)}</span>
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
                  <img src={artifactUrl(artifact.id, projectId)} alt={artifact.label} loading="lazy" />
                </a>
                <figcaption>{artifact.label || label(artifact.artifact_type)}</figcaption>
              </figure>
            ))}
          </div>
        )}

        {logs.length > 0 && (
          <div className="row-wrap">
            {logs.map((artifact) => (
              <a
                key={artifact.id}
                className="btn btn-sm"
                href={artifactUrl(artifact.id, projectId)}
                target="_blank"
                rel="noreferrer"
              >
                {artifact.label || label(artifact.artifact_type)}
              </a>
            ))}
          </div>
        )}

        {artifacts.length === 0 && !result.entered_manually && (
          <span className="small muted">No evidence was captured for this case.</span>
        )}
      </div>
    </Panel>
  );
}

function RunVisual({ runId, projectId }: { runId: string; projectId: string }) {
  const comparisons = useAsync(
    (signal) =>
      api.get<VisualComparison[]>(
        `/runs/${runId}/visual-comparisons`,
        { project_id: projectId },
        signal,
      ),
    [runId, projectId],
  );
  const [open, setOpen] = useState<VisualComparison | null>(null);

  return (
    <>
      <Loadable
        state={comparisons}
        empty={
          <EmptyState
            title="No visual comparisons"
            body="A comparison is created when a run captures a route that has an approved baseline."
          />
        }
      >
        {(rows) => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Route</th>
                  <th>Result</th>
                  <th>Difference</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td className="mono small truncate" style={{ maxWidth: 220 }}>
                      {row.route}
                    </td>
                    <td>
                      <Badge value={row.result} />
                    </td>
                    <td className="nums">
                      {row.diff_percentage}% of {row.threshold}% allowed
                    </td>
                    <td>
                      <button className="btn-sm" onClick={() => setOpen(row)}>
                        Compare
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loadable>

      {open && (
        <Modal title={`Visual comparison · ${open.route}`} onClose={() => setOpen(null)}>
          <div className="col">
            <KeyValue
              items={[
                ["Result", <Badge key="r" value={open.result} />],
                ["Difference", `${open.diff_percentage}% (${open.diff_pixels} pixels)`],
                ["Threshold", `${open.threshold}%`],
                ["Affected regions", open.affected_regions.length],
                ["Recommendation", open.recommendation || "—"],
              ]}
            />
            {open.agent_summary && <p className="small">{open.agent_summary}</p>}
            <Note>A difference score is a signal, not a verdict. Look at the images.</Note>
            {open.side_by_side_artifact_id && (
              <img
                src={artifactUrl(open.side_by_side_artifact_id, projectId)}
                alt={`Baseline and current side by side for ${open.route}`}
              />
            )}
            <div className="compare">
              {open.diff_artifact_id && (
                <figure style={{ margin: 0 }}>
                  <img
                    src={artifactUrl(open.diff_artifact_id, projectId)}
                    alt={`Pixel difference for ${open.route}`}
                  />
                  <figcaption className="small muted">Difference</figcaption>
                </figure>
              )}
              {open.overlay_artifact_id && (
                <figure style={{ margin: 0 }}>
                  <img
                    src={artifactUrl(open.overlay_artifact_id, projectId)}
                    alt={`Overlay for ${open.route}`}
                  />
                  <figcaption className="small muted">Overlay</figcaption>
                </figure>
              )}
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
