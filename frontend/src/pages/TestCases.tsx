import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { ProviderSettings, Requirement, TestCase, TestSuite } from "../lib/types";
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

interface GenerateResult {
  created: number;
  test_cases: TestCase[];
  notes: string[];
  needs_review: boolean;
  note: string;
}

const TABS = ["cases", "suites"] as const;
const TYPES = ["", "functional", "regression", "negative", "boundary", "accessibility", "visual"];

export function TestCases() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("cases");
  const [testType, setTestType] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [creating, setCreating] = useState(false);

  const cases = useAsync(
    (signal) =>
      api.get<TestCase[]>(`/projects/${projectId}/test-cases`, { test_type: testType }, signal),
    [projectId, testType],
  );
  const open = (cases.data ?? []).find((c) => c.id === openId);

  return (
    <>
      <Tabs tabs={TABS} active={tab} onChange={setTab} />

      {tab === "cases" && (
        <Panel
          title="Test cases"
          actions={
            <>
              <select
                value={testType}
                onChange={(e) => setTestType(e.target.value)}
                aria-label="Filter by test type"
              >
                {TYPES.map((value) => (
                  <option key={value} value={value}>
                    {value === "" ? "All types" : label(value)}
                  </option>
                ))}
              </select>
              <button className="btn-sm" onClick={() => setCreating(true)}>
                New case
              </button>
              <button className="btn-primary btn-sm" onClick={() => setGenerating(true)}>
                Generate from requirements
              </button>
            </>
          }
          flush
        >
          <Loadable
            state={cases}
            empty={
              <div className="panel-body">
                <EmptyState
                  title="No test cases"
                  body="Generate a draft set from approved requirements, or write one by hand."
                  action={
                    <button className="btn-primary" onClick={() => setGenerating(true)}>
                      Generate from requirements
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
                      <th>Steps</th>
                      <th>Automation</th>
                      <th>Status</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.id}>
                        <td>
                          <button className="btn-ghost btn-sm" onClick={() => setOpenId(row.id)}>
                            {row.title}
                          </button>
                        </td>
                        <td className="small">{label(row.test_type)}</td>
                        <td className="nums">{row.steps.length}</td>
                        <td>
                          <Badge value={row.automation_status} plain />
                        </td>
                        <td>
                          <Badge value={row.status} />
                        </td>
                        <td className="small muted">
                          {row.generated_by_agent ? "AI draft" : "Manual"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Loadable>
        </Panel>
      )}

      {tab === "suites" && <Suites projectId={projectId} cases={cases.data ?? []} />}

      {generating && (
        <GenerateCases
          projectId={projectId}
          onClose={() => setGenerating(false)}
          onDone={() => cases.reload()}
        />
      )}
      {creating && (
        <CreateCase
          projectId={projectId}
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            cases.reload();
          }}
        />
      )}
      {open && (
        <CaseDetail
          testCase={open}
          projectId={projectId}
          onClose={() => setOpenId(null)}
          onChanged={cases.reload}
        />
      )}
    </>
  );
}

function GenerateCases({
  projectId,
  onClose,
  onDone,
}: {
  projectId: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const reqs = useAsync(
    (signal) =>
      api.get<Requirement[]>(
        `/projects/${projectId}/requirements`,
        { status: "approved" },
        signal,
      ),
    [projectId],
  );
  // The old static warning showed even when keys were configured, which
  // misled users into thinking generation could not work. Ask the server
  // which providers are actually configured and warn only when none are.
  const providers = useAsync(
    (signal) => api.get<ProviderSettings>("/settings/ai-providers", undefined, signal),
    [],
  );
  const configured = (providers.data?.providers ?? [])
    .filter((p) => p.key_present)
    .map((p) => p.provider);
  const [picked, setPicked] = useState<string[]>([]);
  const [maxCases, setMaxCases] = useState("12");
  const [notes, setNotes] = useState("");
  const [result, setResult] = useState<GenerateResult | null>(null);

  const generate = useAction(() =>
    api.post<GenerateResult>(`/projects/${projectId}/test-cases/generate`, {
      requirement_ids: picked,
      max_cases: Number(maxCases),
      notes,
    }),
  );

  if (result) {
    return (
      <Modal
        title="Generation finished"
        onClose={() => {
          setResult(null);
          onClose();
        }}
        footer={
          <>
            <div className="spacer" />
            <button
              className="btn-primary"
              onClick={() => {
                setResult(null);
                onClose();
              }}
            >
              Review the drafts
            </button>
          </>
        }
      >
        <div className="col">
          <Note tone={result.needs_review ? "warn" : "info"}>{result.note}</Note>
          <KeyValue items={[["Cases created", result.created]]} />
          {result.notes.map((text, i) => (
            <span key={i} className="small muted">
              · {text}
            </span>
          ))}
        </div>
      </Modal>
    );
  }

  return (
    <Modal
      title="Generate test cases"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={generate.pending || picked.length === 0}
            onClick={() =>
              generate.run().then((payload) => {
                if (payload) {
                  setResult(payload);
                  onDone();
                }
              })
            }
          >
            {generate.pending ? "Generating…" : "Generate drafts"}
          </button>
        </>
      }
    >
      <div className="col">
        {generate.error && <ErrorNote error={generate.error} />}
        {/*
          Provider status has three distinct states and they must never be
          conflated: while the check is loading we know nothing; if the check
          itself fails (server asleep, token mismatch, network error) the
          failure is the news — rendering "no key configured" then is a lie
          that has recurred after every deploy. Only a successful fetch that
          reports zero configured providers means no key is set.
        */}
        {providers.loading ? (
          <Note tone="info">Checking AI provider status…</Note>
        ) : providers.error ? (
          <ErrorNote error={providers.error} onRetry={providers.reload} />
        ) : configured.length > 0 ? (
          <Note tone="info">
            AI generation is ready — configured provider{configured.length > 1 ? "s" : ""}:{" "}
            {configured.join(", ")}. The first available model is used when no model is
            selected under AI Providers.
          </Note>
        ) : (
          <Note>
            Generation needs an AI provider key in the server environment. Without one, write
            cases by hand — every manual feature keeps working.
          </Note>
        )}
        <Loadable
          state={reqs}
          empty={
            <EmptyState
              title="No approved requirements"
              body="Approve at least one requirement first: generation works from approved text only."
            />
          }
        >
          {(rows) => (
            <Field label="Requirements to cover" hint={`${picked.length} selected`}>
              <div className="col" style={{ gap: 4, maxHeight: 220, overflow: "auto" }}>
                {rows.map((req) => (
                  <label key={req.id} className="check">
                    <input
                      type="checkbox"
                      checked={picked.includes(req.id)}
                      onChange={(e) =>
                        setPicked((current) =>
                          e.target.checked
                            ? [...current, req.id]
                            : current.filter((id) => id !== req.id),
                        )
                      }
                    />
                    <span>
                      {req.external_key && <span className="mono small">{req.external_key} </span>}
                      {req.title}
                    </span>
                  </label>
                ))}
              </div>
            </Field>
          )}
        </Loadable>
        <Field label="Maximum cases" hint="1 to 40.">
          <input value={maxCases} onChange={(e) => setMaxCases(e.target.value)} />
        </Field>
        <Field label="Notes for the generator" hint="Optional focus, e.g. only the checkout flow.">
          <textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}

function CreateCase({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [title, setTitle] = useState("");
  const [testType, setTestType] = useState("functional");
  const [stepsText, setStepsText] = useState("");
  const [expected, setExpected] = useState("");

  const create = useAction(() =>
    api.post<TestCase>(`/projects/${projectId}/test-cases`, {
      title,
      test_type: testType,
      steps: stepsText
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line) => ({ action: line })),
      expected_results: expected
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean),
    }),
  );
  const fields = create.error instanceof ApiError ? create.error.fieldErrors : {};

  return (
    <Modal
      title="New test case"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={create.pending || !title.trim()}
            onClick={() => create.run().then((row) => row && onCreated())}
          >
            {create.pending ? "Saving…" : "Create case"}
          </button>
        </>
      }
    >
      <div className="col">
        {create.error && !Object.keys(fields).length && <ErrorNote error={create.error} />}
        <Field label="Title" error={fields["title"]}>
          <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        </Field>
        <Field label="Test type">
          <select value={testType} onChange={(e) => setTestType(e.target.value)}>
            {TYPES.filter(Boolean).map((value) => (
              <option key={value} value={value}>
                {label(value)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Steps" hint="One per line. Plain language is fine for a manual case.">
          <textarea rows={5} value={stepsText} onChange={(e) => setStepsText(e.target.value)} />
        </Field>
        <Field label="Expected results" hint="One per line.">
          <textarea rows={3} value={expected} onChange={(e) => setExpected(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}

function CaseDetail({
  testCase,
  projectId,
  onClose,
  onChanged,
}: {
  testCase: TestCase;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [status, setStatus] = useState(testCase.status);
  const [automation, setAutomation] = useState(testCase.automation_status);

  const detail = useAsync(
    (signal) =>
      api.get<{ test_case: TestCase; requirement_ids: string[] }>(
        `/test-cases/${testCase.id}`,
        { project_id: projectId },
        signal,
      ),
    [testCase.id, projectId],
  );
  const save = useAction(() =>
    api.patch<TestCase>(
      `/test-cases/${testCase.id}`,
      { status, automation_status: automation },
      { project_id: projectId },
    ),
  );

  return (
    <Drawer
      title={testCase.title}
      subtitle={`${label(testCase.test_type)} · version ${testCase.version}`}
      onClose={onClose}
      footer={
        <>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={save.pending}
            onClick={() => save.run().then(() => onChanged())}
          >
            {save.pending ? "Saving…" : "Save changes"}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        <KeyValue
          items={[
            ["Priority", <Badge key="p" value={testCase.priority} plain />],
            ["Risk", label(testCase.risk)],
            ["Estimated duration", formatDuration(testCase.estimated_duration_s * 1000)],
            ["Created", formatDate(testCase.created_at)],
            ["Origin", testCase.generated_by_agent ? "AI draft" : "Written by hand"],
            [
              "Linked requirements",
              detail.data ? detail.data.requirement_ids.length : "—",
            ],
          ]}
        />

        <Field label="Status">
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="draft">Draft</option>
            <option value="approved">Approved</option>
            <option value="archived">Archived</option>
          </select>
        </Field>
        <Field
          label="Automation"
          hint="Only automated cases are executed by the browser worker; manual cases are recorded by a tester."
        >
          <select value={automation} onChange={(e) => setAutomation(e.target.value)}>
            <option value="manual">Manual</option>
            <option value="automated">Automated</option>
            <option value="not_automatable">Not automatable</option>
          </select>
        </Field>

        {testCase.preconditions.length > 0 && (
          <Panel title="Preconditions">
            <ul className="small">
              {testCase.preconditions.map((text, i) => (
                <li key={i}>{text}</li>
              ))}
            </ul>
          </Panel>
        )}

        <Panel title={`Steps (${testCase.steps.length})`}>
          {testCase.steps.length === 0 ? (
            <EmptyState title="No steps" body="A case without steps cannot be executed." />
          ) : (
            <div className="steps">
              {testCase.steps.map((step, index) => (
                <div className="step" key={index}>
                  <span className="step-index">{index + 1}</span>
                  <div className="col" style={{ gap: 2, minWidth: 0 }}>
                    <span>
                      <strong>{step.action}</strong>
                      {step.target && <span className="mono small"> {step.target}</span>}
                    </span>
                    {step.value_ref && (
                      <span className="small muted">
                        value from test data: <span className="mono">{step.value_ref}</span>
                      </span>
                    )}
                    {step.expected && <span className="small muted">Expect: {step.expected}</span>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title="Expected results">
          {testCase.expected_results.length === 0 ? (
            <span className="small muted">None recorded.</span>
          ) : (
            <ul className="small">
              {testCase.expected_results.map((text, i) => (
                <li key={i}>{text}</li>
              ))}
            </ul>
          )}
        </Panel>

        {Object.keys(testCase.test_data).length > 0 && (
          <Panel title="Test data">
            <Note tone="warn">
              Synthetic values only. Real credentials and customer data do not belong here.
            </Note>
            <pre className="mono">{JSON.stringify(testCase.test_data, null, 2)}</pre>
          </Panel>
        )}
      </div>
    </Drawer>
  );
}

function Suites({ projectId, cases }: { projectId: string; cases: TestCase[] }) {
  const suites = useAsync(
    (signal) => api.get<SuiteBundle[]>(`/projects/${projectId}/suites`, undefined, signal),
    [projectId],
  );
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<SuiteBundle | null>(null);

  return (
    <>
      <Panel
        title="Suites"
        actions={
          <button className="btn-primary btn-sm" onClick={() => setCreating(true)}>
            New suite
          </button>
        }
        flush
      >
        <Loadable
          state={suites}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No suites"
                body="A suite groups cases you run together. Mark one as the regression suite to use it in fix verification."
              />
            </div>
          }
        >
          {(rows) => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Cases</th>
                    <th>Regression</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.suite.id}>
                      <td>{row.suite.name}</td>
                      <td className="nums">{row.test_case_ids.length}</td>
                      <td>{row.suite.is_regression ? <Badge value="active" /> : "—"}</td>
                      <td>
                        <button className="btn-sm" onClick={() => setEditing(row)}>
                          Edit cases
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

      {(creating || editing) && (
        <SuiteEditor
          projectId={projectId}
          cases={cases}
          existing={editing}
          onClose={() => {
            setCreating(false);
            setEditing(null);
          }}
          onSaved={() => {
            setCreating(false);
            setEditing(null);
            suites.reload();
          }}
        />
      )}
    </>
  );
}

function SuiteEditor({
  projectId,
  cases,
  existing,
  onClose,
  onSaved,
}: {
  projectId: string;
  cases: TestCase[];
  existing: SuiteBundle | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(existing?.suite.name ?? "");
  const [isRegression, setIsRegression] = useState(existing?.suite.is_regression ?? false);
  const [picked, setPicked] = useState<string[]>(existing?.test_case_ids ?? []);

  const save = useAction(() => {
    const body = {
      name,
      description: existing?.suite.description ?? "",
      is_regression: isRegression,
      test_case_ids: picked,
    };
    return existing
      ? api.put<unknown>(`/suites/${existing.suite.id}/cases`, body, { project_id: projectId })
      : api.post<unknown>(`/projects/${projectId}/suites`, body);
  });

  return (
    <Modal
      title={existing ? `Edit ${existing.suite.name}` : "New suite"}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={save.pending || !name.trim()}
            onClick={() => save.run().then((row) => row && onSaved())}
          >
            {save.pending ? "Saving…" : "Save suite"}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        <label className="check">
          <input
            type="checkbox"
            checked={isRegression}
            onChange={(e) => setIsRegression(e.target.checked)}
          />
          <span>Regression suite — offered by default when verifying a fix</span>
        </label>
        <Field label="Cases" hint={`${picked.length} selected`}>
          <div className="col" style={{ gap: 4, maxHeight: 260, overflow: "auto" }}>
            {cases.length === 0 && <span className="small muted">No cases to add yet.</span>}
            {cases.map((row) => (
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
      </div>
    </Modal>
  );
}
