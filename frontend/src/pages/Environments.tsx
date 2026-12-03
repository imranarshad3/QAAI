import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type {
  ConnectionCheck,
  Environment,
  Exploration,
  TestCase,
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
  label,
} from "../components/ui";

export function Environments() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const envs = useAsync(
    (signal) => api.get<Environment[]>(`/projects/${projectId}/environments`, undefined, signal),
    [projectId],
  );
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const open = (envs.data ?? []).find((e) => e.id === openId);

  return (
    <>
      <Note tone="warn">
        Browser testing runs only against an environment you have authorized, and only on hosts in
        its allowlist. Redirects outside the allowlist are refused mid-run.
      </Note>

      <div className="row-wrap">
        <p className="muted" style={{ margin: 0, maxWidth: "60ch" }}>
          One environment per target: local, staging or another system you are permitted to test.
        </p>
        <div className="spacer" />
        <button className="btn-primary" onClick={() => setCreating(true)}>
          New environment
        </button>
      </div>

      <Panel flush>
        <Loadable
          state={envs}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No environments yet"
                body="Add the URL you are allowed to test. Runs stay inside its allowlist."
                action={
                  <button className="btn-primary" onClick={() => setCreating(true)}>
                    New environment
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
                    <th>Name</th>
                    <th>Base URL</th>
                    <th>Type</th>
                    <th>Authorization</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((env) => (
                    <tr key={env.id}>
                      <td>
                        {env.name}
                        {!env.active && <span className="small muted"> · inactive</span>}
                      </td>
                      <td className="mono truncate" style={{ maxWidth: 280 }}>
                        {env.base_url}
                      </td>
                      <td className="small">{label(env.environment_type)}</td>
                      <td>
                        {env.authorization_confirmed_at ? (
                          <Badge value="authorized" tone="pass" />
                        ) : (
                          <Badge value="not_authorized" tone="warn" />
                        )}
                      </td>
                      <td>
                        <button className="btn-sm" onClick={() => setOpenId(env.id)}>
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

      <Explorations projectId={projectId} environments={envs.data ?? []} />

      {creating && (
        <CreateEnvironment
          projectId={projectId}
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            envs.reload();
          }}
        />
      )}
      {open && (
        <EnvironmentDetail
          env={open}
          projectId={projectId}
          onClose={() => setOpenId(null)}
          onChanged={envs.reload}
        />
      )}
    </>
  );
}

function CreateEnvironment({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("http://localhost:3000");
  const [type, setType] = useState("local");
  const [hosts, setHosts] = useState("");
  const create = useAction(() =>
    api.post<Environment>(`/projects/${projectId}/environments`, {
      name,
      base_url: baseUrl,
      environment_type: type,
      allowed_hosts: hosts
        .split(/[\s,]+/)
        .map((h) => h.trim())
        .filter(Boolean),
    }),
  );
  const fields = create.error instanceof ApiError ? create.error.fieldErrors : {};

  return (
    <Modal
      title="New environment"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={create.pending || !name.trim()}
            onClick={() => create.run().then((env) => env && onCreated())}
          >
            {create.pending ? "Creating…" : "Create"}
          </button>
        </>
      }
    >
      <div className="col">
        {create.error && !Object.keys(fields).length && <ErrorNote error={create.error} />}
        <Field label="Name" error={fields["name"]}>
          <input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        <Field label="Base URL" hint="http:// or https://" error={fields["base_url"]}>
          <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className="mono" />
        </Field>
        <Field label="Environment type" error={fields["environment_type"]}>
          <select value={type} onChange={(e) => setType(e.target.value)}>
            <option value="local">Local</option>
            <option value="staging">Staging</option>
            <option value="production">Production</option>
          </select>
        </Field>
        <Field
          label="Additional allowed hosts"
          hint="Comma or space separated. The base URL host is added automatically."
          error={fields["allowed_hosts"]}
        >
          <input value={hosts} onChange={(e) => setHosts(e.target.value)} className="mono" />
        </Field>
        <Note tone="warn">
          Authorization is a separate, recorded step. A new environment cannot run a browser test
          until you confirm you are permitted to test it.
        </Note>
      </div>
    </Modal>
  );
}

function EnvironmentDetail({
  env,
  projectId,
  onClose,
  onChanged,
}: {
  env: Environment;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [hosts, setHosts] = useState(env.allowed_hosts.join(", "));
  const [notes, setNotes] = useState(env.test_account_notes);
  const [active, setActive] = useState(env.active);
  const [authorizing, setAuthorizing] = useState(false);
  const [statement, setStatement] = useState("");
  const [check, setCheck] = useState<ConnectionCheck | null>(null);

  const save = useAction(() =>
    api.patch<Environment>(
      `/environments/${env.id}`,
      {
        allowed_hosts: hosts
          .split(/[\s,]+/)
          .map((h) => h.trim())
          .filter(Boolean),
        test_account_notes: notes,
        active,
      },
      { project_id: projectId },
    ),
  );
  const authorize = useAction(() =>
    api.post<Environment>(
      `/environments/${env.id}/authorize`,
      { confirmed: true, statement },
      { project_id: projectId },
    ),
  );
  const connection = useAction(() =>
    api.post<ConnectionCheck>(`/environments/${env.id}/connection-check`, undefined, {
      project_id: projectId,
    }),
  );

  return (
    <Drawer
      title={env.name}
      subtitle={env.base_url}
      onClose={onClose}
      footer={
        <>
          <button
            className="btn-sm"
            disabled={connection.pending}
            onClick={() => connection.run().then((result) => result && setCheck(result))}
          >
            {connection.pending ? "Checking…" : "Check connection"}
          </button>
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
        {connection.error && <ErrorNote error={connection.error} />}

        <Panel title="Authorization">
          {env.authorization_confirmed_at ? (
            <KeyValue
              items={[
                ["Status", <Badge key="s" value="authorized" tone="pass" />],
                ["Confirmed", formatDate(env.authorization_confirmed_at)],
                ["Confirmed by", env.authorization_confirmed_by || "—"],
              ]}
            />
          ) : (
            <div className="col">
              <Note tone="warn">
                No run or exploration will start against this target until authorization is
                recorded.
              </Note>
              <button className="btn-primary" onClick={() => setAuthorizing(true)}>
                Authorize this target
              </button>
            </div>
          )}
          <p className="small muted">
            Changing the base URL or allowlist clears this authorization, so it is always tied to
            the exact target that was approved.
          </p>
        </Panel>

        <Field
          label="Allowed hosts"
          hint="The runner refuses navigation, redirects and requests to any other host."
        >
          <input value={hosts} onChange={(e) => setHosts(e.target.value)} className="mono" />
        </Field>
        <Field
          label="Test account notes"
          hint="Never paste passwords, tokens or API keys here. Reference where they live instead."
        >
          <textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
        <label className="check">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          <span>Active — available for new runs</span>
        </label>

        {check && (
          <Panel title="Connection check">
            <KeyValue
              items={[
                [
                  "Reachable",
                  <Badge key="r" value={check.reachable ? "ok" : "failed"} />,
                ],
                ["Host", check.host || "—"],
                ["HTTP status", check.status_code ?? "—"],
                ["Resolves to private address", check.resolves_private ? "Yes" : "No"],
                [
                  "Redirect",
                  check.redirect_host
                    ? `${check.redirect_host} · ${check.redirect_in_scope ? "in scope" : "out of scope"}`
                    : "None",
                ],
                ["Detail", check.detail],
              ]}
            />
            <p className="small muted">
              One plain HTTP request, no browser and no login. It proves reachability, not that the
              application works.
            </p>
          </Panel>
        )}
      </div>

      {authorizing && (
        <Modal
          title="Authorize browser testing"
          onClose={() => setAuthorizing(false)}
          footer={
            <>
              <button onClick={() => setAuthorizing(false)}>Cancel</button>
              <div className="spacer" />
              <button
                className="btn-primary"
                disabled={authorize.pending}
                onClick={() =>
                  authorize.run().then((result) => {
                    if (result) {
                      setAuthorizing(false);
                      onChanged();
                      onClose();
                    }
                  })
                }
              >
                {authorize.pending ? "Recording…" : "I am permitted — authorize"}
              </button>
            </>
          }
        >
          <div className="col">
            {authorize.error && <ErrorNote error={authorize.error} />}
            <p>
              You are confirming that you are permitted to run automated tests against{" "}
              <strong className="mono">{env.base_url}</strong> and the hosts in its allowlist. This
              confirmation is recorded with a timestamp in the audit log.
            </p>
            <Field label="Who authorized this (optional)" hint="Kept for your own audit trail.">
              <input
                value={statement}
                onChange={(e) => setStatement(e.target.value)}
                placeholder="e.g. my own local build / approved by the platform team"
              />
            </Field>
            <Note tone="warn">
              Payments, real email and SMS, purchases, publishing and destructive actions stay
              blocked regardless of this authorization.
            </Note>
          </div>
        </Modal>
      )}
    </Drawer>
  );
}

const EXPLORATION_TABS = ["pages", "interactions", "suggested_tests", "blocked"] as const;

function Explorations({
  projectId,
  environments,
}: {
  projectId: string;
  environments: Environment[];
}) {
  const list = useAsync(
    (signal) => api.get<Exploration[]>(`/projects/${projectId}/explorations`, undefined, signal),
    [projectId],
  );
  const authorized = environments.filter((e) => e.authorization_confirmed_at && e.active);
  const [envId, setEnvId] = useState("");
  const [maxPages, setMaxPages] = useState("15");
  const [maxDepth, setMaxDepth] = useState("3");
  const [openId, setOpenId] = useState<string | null>(null);

  const start = useAction(() =>
    api.post<Exploration>(
      `/environments/${envId || authorized[0]?.id}/explorations`,
      {
        max_pages: Number(maxPages),
        max_depth: Number(maxDepth),
        capture_screenshots: true,
      },
      { project_id: projectId },
    ),
  );

  return (
    <>
      <Panel
        title="Website exploration"
        actions={
          <>
            <select
              value={envId || (authorized[0]?.id ?? "")}
              onChange={(e) => setEnvId(e.target.value)}
              disabled={authorized.length === 0}
              aria-label="Environment to explore"
            >
              {authorized.length === 0 && <option value="">No authorized environment</option>}
              {authorized.map((env) => (
                <option key={env.id} value={env.id}>
                  {env.name}
                </option>
              ))}
            </select>
            <input
              style={{ width: 72 }}
              value={maxPages}
              onChange={(e) => setMaxPages(e.target.value)}
              aria-label="Maximum pages"
            />
            <input
              style={{ width: 64 }}
              value={maxDepth}
              onChange={(e) => setMaxDepth(e.target.value)}
              aria-label="Maximum depth"
            />
            <button
              className="btn-primary btn-sm"
              disabled={start.pending || authorized.length === 0}
              onClick={() => start.run().then((row) => row && list.reload())}
            >
              {start.pending ? "Queueing…" : "Explore"}
            </button>
          </>
        }
      >
        <div className="col">
          {start.error && <ErrorNote error={start.error} />}
          <p className="small muted" style={{ margin: 0 }}>
            Exploration only looks: it reads pages, records what it finds and screenshots them. It
            never submits a form or clicks a risky control. Page and depth limits are frozen when
            the job is queued.
          </p>
          <Loadable
            state={list}
            empty={
              <EmptyState
                title="No explorations yet"
                body="Run one to get a page inventory and suggested tests you can review."
              />
            }
          >
            {(rows) => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Status</th>
                      <th>Pages</th>
                      <th>Suggested tests</th>
                      <th>Started</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.id}>
                        <td>
                          <Badge value={row.status} />
                        </td>
                        <td className="nums">{row.pages_visited}</td>
                        <td className="nums">{row.suggested_tests.length}</td>
                        <td className="small muted">{formatDate(row.started_at ?? row.created_at)}</td>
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
        </div>
      </Panel>

      {openId && (
        <ExplorationDetail
          explorationId={openId}
          projectId={projectId}
          onClose={() => setOpenId(null)}
          onChanged={list.reload}
        />
      )}
    </>
  );
}

function ExplorationDetail({
  explorationId,
  projectId,
  onClose,
  onChanged,
}: {
  explorationId: string;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const state = useAsync(
    (signal) =>
      api.get<Exploration>(`/explorations/${explorationId}`, { project_id: projectId }, signal),
    [explorationId, projectId],
  );
  const [tab, setTab] = useState<(typeof EXPLORATION_TABS)[number]>("pages");
  const [picked, setPicked] = useState<number[]>([]);

  const analyze = useAction(() =>
    api.post<unknown>(`/explorations/${explorationId}/analyze`, undefined, {
      project_id: projectId,
    }),
  );
  const cancel = useAction(() =>
    api.post<unknown>(`/explorations/${explorationId}/cancel`, undefined, {
      project_id: projectId,
    }),
  );
  const approve = useAction(() =>
    api.post<{ created: TestCase[] }>(
      `/explorations/${explorationId}/approve-tests`,
      { indexes: picked, approve_all: false },
      { project_id: projectId },
    ),
  );

  return (
    <Drawer
      title="Exploration"
      subtitle={explorationId}
      onClose={onClose}
      footer={
        <>
          <button
            className="btn-sm"
            disabled={cancel.pending}
            onClick={() => cancel.run().then(() => state.reload())}
          >
            Stop
          </button>
          <button
            className="btn-sm"
            disabled={analyze.pending}
            onClick={() => analyze.run().then(() => state.reload())}
          >
            {analyze.pending ? "Analyzing…" : "Analyze with AI"}
          </button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={approve.pending || picked.length === 0}
            onClick={() =>
              approve.run().then((result) => {
                if (result) {
                  setPicked([]);
                  state.reload();
                  onChanged();
                }
              })
            }
          >
            {approve.pending ? "Creating…" : `Approve ${picked.length} as test cases`}
          </button>
        </>
      }
    >
      <Loadable state={state}>
        {(row) => (
          <div className="col">
            {analyze.error && <ErrorNote error={analyze.error} />}
            {approve.error && <ErrorNote error={approve.error} />}
            {cancel.error && <ErrorNote error={cancel.error} />}
            <KeyValue
              items={[
                ["Status", <Badge key="s" value={row.status} />],
                ["Pages visited", row.pages_visited],
                ["Stop reason", row.error_summary || "—"],
                ["Started", formatDate(row.started_at)],
                ["Completed", formatDate(row.completed_at)],
                [
                  "Scope",
                  <span key="scope" className="small mono">
                    {JSON.stringify(row.scope_snapshot)}
                  </span>,
                ],
              ]}
            />
            <Tabs tabs={EXPLORATION_TABS} active={tab} onChange={setTab} />

            {tab === "pages" && (
              <InventoryList rows={row.page_inventory} emptyBody="No pages were recorded." />
            )}
            {tab === "interactions" && (
              <InventoryList
                rows={row.interaction_inventory}
                emptyBody="No interactive controls were recorded."
              />
            )}
            {tab === "blocked" && (
              <div className="col">
                {row.blocked_notes.length === 0 ? (
                  <EmptyState
                    title="Nothing was blocked"
                    body="No out-of-scope navigation or risky control was encountered."
                  />
                ) : (
                  row.blocked_notes.map((note, i) => (
                    <Note key={i} tone="warn">
                      {note}
                    </Note>
                  ))
                )}
              </div>
            )}
            {tab === "suggested_tests" && (
              <div className="col">
                <p className="small muted" style={{ margin: 0 }}>
                  Suggestions only. Nothing becomes a test case until you approve it here.
                </p>
                {row.suggested_tests.length === 0 ? (
                  <EmptyState
                    title="No suggested tests"
                    body="Run the AI analysis step, or add test cases by hand."
                  />
                ) : (
                  row.suggested_tests.map((test, index) => (
                    <label key={index} className="check">
                      <input
                        type="checkbox"
                        checked={picked.includes(index)}
                        onChange={(e) =>
                          setPicked((current) =>
                            e.target.checked
                              ? [...current, index]
                              : current.filter((i) => i !== index),
                          )
                        }
                      />
                      <span className="col" style={{ gap: 2 }}>
                        <strong>{String(test["title"] ?? `Suggestion ${index + 1}`)}</strong>
                        <span className="small muted">
                          {String(test["description"] ?? test["rationale"] ?? "")}
                        </span>
                      </span>
                    </label>
                  ))
                )}
              </div>
            )}
          </div>
        )}
      </Loadable>
    </Drawer>
  );
}

function InventoryList({
  rows,
  emptyBody,
}: {
  rows: Array<Record<string, unknown>>;
  emptyBody: string;
}) {
  if (rows.length === 0) return <EmptyState title="Nothing recorded" body={emptyBody} />;
  return (
    <div className="steps">
      {rows.map((row, index) => (
        <div className="step" key={index}>
          <span className="step-index">{index + 1}</span>
          <div className="col" style={{ gap: 2, minWidth: 0 }}>
            <span className="mono truncate">
              {String(row["url"] ?? row["selector"] ?? row["label"] ?? "—")}
            </span>
            <span className="small muted truncate">
              {String(row["title"] ?? row["role"] ?? row["kind"] ?? "")}
            </span>
          </div>
          <span className="small faint">
            {row["depth"] !== undefined ? `depth ${String(row["depth"])}` : ""}
          </span>
        </div>
      ))}
    </div>
  );
}
