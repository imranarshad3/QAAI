import { useState } from "react";
import { api } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { AgentInfo, ProviderRoute, ProviderSettings } from "../lib/types";
import {
  Badge,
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

const TABS = ["providers", "routing", "agents"] as const;

interface TestResult {
  provider: string;
  ok: boolean;
  message: string;
  key_env_var: string;
  key_present: boolean;
  models_available?: number | null;
}

interface ModelList {
  provider: string;
  models: Array<Record<string, unknown>> | string[];
  note?: string;
}

/** Provider settings are workspace-wide, so this screen needs no project. */
export function Providers() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("providers");
  const settings = useAsync(
    (signal) => api.get<ProviderSettings>("/settings/ai-providers", undefined, signal),
    [],
  );

  return (
    <>
      <Note>
        API keys live in the server environment only. They are never sent to the browser, never
        stored in the database and are redacted from logs. Every manual QA feature works without
        any provider configured.
      </Note>
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      <Loadable state={settings}>
        {(data) => (
          <>
            {tab === "providers" && <ProvidersTab data={data} onChanged={settings.reload} />}
            {tab === "routing" && <RoutingTab data={data} onChanged={settings.reload} />}
            {tab === "agents" && <AgentsTab />}
          </>
        )}
      </Loadable>
    </>
  );
}

function ProvidersTab({ data, onChanged }: { data: ProviderSettings; onChanged: () => void }) {
  const [result, setResult] = useState<TestResult | null>(null);
  const [models, setModels] = useState<ModelList | null>(null);
  const [busy, setBusy] = useState("");

  const check = useAction((provider: string) =>
    api.post<TestResult>(`/settings/ai-providers/${provider}/test`),
  );
  const listModels = useAction((provider: string) =>
    api.get<ModelList>("/settings/ai-models", { provider }),
  );

  return (
    <div className="col">
      {check.error && <ErrorNote error={check.error} />}
      {listModels.error && <ErrorNote error={listModels.error} />}
      <Panel title="Providers" flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Provider</th>
                <th>Key</th>
                <th>Environment variable</th>
                <th>Last health</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.providers.map((row) => {
                const route = data.routes.find((r) => r.provider === row.provider);
                return (
                  <tr key={row.provider}>
                    <td>{label(row.provider)}</td>
                    <td>
                      {row.key_present ? (
                        <span className="row">
                          <Badge value="ok" />
                          <span className="small mono">{row.key_masked}</span>
                        </span>
                      ) : (
                        <Badge value="unknown" />
                      )}
                    </td>
                    <td className="small mono">{row.key_env_var}</td>
                    <td className="small muted">
                      {route?.last_health_status ? (
                        <>
                          <Badge value={route.last_health_status} /> {formatDate(route.last_health_at)}
                        </>
                      ) : (
                        "Never checked"
                      )}
                    </td>
                    <td>
                      <div className="row">
                        <button
                          className="btn-sm"
                          disabled={busy === row.provider}
                          onClick={() => {
                            setBusy(row.provider);
                            void check.run(row.provider).then((value) => {
                              setBusy("");
                              if (value) {
                                setResult(value);
                                onChanged();
                              }
                            });
                          }}
                        >
                          {busy === row.provider ? "Checking…" : "Test"}
                        </button>
                        <button
                          className="btn-sm"
                          disabled={!row.key_present}
                          onClick={() =>
                            void listModels.run(row.provider).then((value) => value && setModels(value))
                          }
                        >
                          Models
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>

      {data.providers.every((row) => !row.key_present) && (
        <Note tone="warn">
          No provider key is set, so the AI features are unavailable. Requirements import,
          manual execution, browser runs, visual comparison and reporting all keep working.
        </Note>
      )}

      {result && (
        <Modal title={`${label(result.provider)} connection`} onClose={() => setResult(null)}>
          <div className="col">
            <KeyValue
              items={[
                ["Result", <Badge key="r" value={result.ok ? "ok" : "error"} />],
                ["Key present", result.key_present ? "Yes" : "No"],
                ["Environment variable", result.key_env_var],
                ["Models available", result.models_available ?? "—"],
              ]}
            />
            <Note tone={result.ok ? "info" : "err"}>{result.message}</Note>
          </div>
        </Modal>
      )}

      {models && (
        <Modal title={`${label(models.provider)} models`} onClose={() => setModels(null)}>
          <div className="col">
            {models.note && <Note tone="warn">{models.note}</Note>}
            {models.models.length === 0 ? (
              <EmptyState
                title="No models returned"
                body="Nothing about model availability or pricing is hardcoded here; this list comes from the provider."
              />
            ) : (
              <ul className="small mono">
                {models.models.map((model, index) => (
                  <li key={index}>
                    {typeof model === "string"
                      ? model
                      : String(model["id"] ?? model["name"] ?? JSON.stringify(model))}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

function RoutingTab({ data, onChanged }: { data: ProviderSettings; onChanged: () => void }) {
  const [editing, setEditing] = useState<ProviderRoute | null>(null);
  const configured = new Set(
    data.providers.filter((row) => row.key_present).map((row) => row.provider),
  );

  return (
    <>
      <Panel
        title="Task routing"
        flush
        actions={<span className="small muted">One provider and model per agent task</span>}
      >
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Task</th>
                <th>Provider</th>
                <th>Model</th>
                <th>Fallbacks</th>
                <th>Enabled</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.routes.map((row) => (
                <tr key={row.task_type}>
                  <td>{label(row.task_type)}</td>
                  <td>
                    <span className="row">
                      {label(row.provider)}
                      {!configured.has(row.provider) && <Badge value="warning" />}
                    </span>
                  </td>
                  <td className="small mono truncate" style={{ maxWidth: 200 }}>
                    {row.model || "provider default"}
                  </td>
                  <td className="small muted">
                    {row.fallback_order.length ? row.fallback_order.join(" → ") : "none"}
                  </td>
                  <td>
                    <Badge value={row.enabled ? "active" : "archived"} />
                  </td>
                  <td>
                    <button className="btn-sm" onClick={() => setEditing(row)}>
                      Edit
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      {editing && (
        <EditRoute
          route={editing}
          providers={data.providers.map((row) => row.provider)}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            onChanged();
          }}
        />
      )}
    </>
  );
}

function EditRoute({
  route,
  providers,
  onClose,
  onSaved,
}: {
  route: ProviderRoute;
  providers: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [provider, setProvider] = useState(route.provider);
  const [model, setModel] = useState(route.model);
  const [enabled, setEnabled] = useState(route.enabled);
  const [fallbacks, setFallbacks] = useState(route.fallback_order);
  // Stored inside the route's settings blob: a fallback with no model is skipped.
  const [fallbackModels, setFallbackModels] = useState<Record<string, string>>(
    () => ({ ...((route.settings["fallback_models"] as Record<string, string>) ?? {}) }),
  );
  const models = useAsync(
    (signal) => api.get<ModelList>("/settings/ai-models", { provider }, signal),
    [provider],
  );

  const save = useAction(() =>
    api.put<unknown>(
      `/settings/ai-providers/${route.task_type}`,
      {
        model,
        enabled,
        fallback_order: fallbacks,
        extra: { fallback_models: fallbackModels },
      },
      { provider },
    ),
  );

  const options = (models.data?.models ?? []).map((entry) =>
    typeof entry === "string" ? entry : String(entry["id"] ?? entry["name"] ?? ""),
  );

  return (
    <Modal
      title={label(route.task_type)}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={save.pending}
            onClick={() => save.run().then((value) => value !== undefined && onSaved())}
          >
            {save.pending ? "Saving…" : "Save routing"}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        <Note>Routing only. No key is accepted here.</Note>
        <Field label="Provider">
          <select value={provider} onChange={(e) => setProvider(e.target.value)}>
            {providers.map((name) => (
              <option key={name} value={name}>
                {label(name)}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="Model"
          hint={models.data?.note ?? "Listed live by the provider. Blank uses its default."}
        >
          <input
            className="mono"
            list={`models-${route.task_type}`}
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
        </Field>
        <datalist id={`models-${route.task_type}`}>
          {options.filter(Boolean).map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <Field label="Fallback order" hint="Tried in order when the first provider fails.">
          <div className="col" style={{ gap: 4 }}>
            {providers.map((name) => (
              <label key={name} className="check">
                <input
                  type="checkbox"
                  checked={fallbacks.includes(name)}
                  onChange={(e) =>
                    setFallbacks((current) =>
                      e.target.checked
                        ? [...current, name]
                        : current.filter((item) => item !== name),
                    )
                  }
                />
                <span>
                  {label(name)}
                  {fallbacks.includes(name) && (
                    <span className="small muted"> · position {fallbacks.indexOf(name) + 1}</span>
                  )}
                </span>
              </label>
            ))}
          </div>
        </Field>
        {fallbacks.length > 0 && (
          <Field
            label="Model for each fallback"
            hint="A fallback with no model is skipped, so the chain stops there."
          >
            <div className="col" style={{ gap: 4 }}>
              {fallbacks.map((name) => (
                <div className="row" key={name}>
                  <span className="small" style={{ minWidth: 90 }}>
                    {label(name)}
                  </span>
                  <input
                    className="mono"
                    aria-label={`Model for ${name}`}
                    placeholder="model id"
                    value={fallbackModels[name] ?? ""}
                    onChange={(e) =>
                      setFallbackModels((current) => ({ ...current, [name]: e.target.value }))
                    }
                  />
                </div>
              ))}
            </div>
          </Field>
        )}
        <label className="check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          <span>Enabled</span>
        </label>
        {route.last_health_message && (
          <Note tone={route.last_health_status === "ok" ? "info" : "warn"}>
            {route.last_health_message}
          </Note>
        )}
      </div>
    </Modal>
  );
}

function AgentsTab() {
  const agents = useAsync(
    (signal) => api.get<{ agents: AgentInfo[] }>("/settings/agents", undefined, signal),
    [],
  );
  const [open, setOpen] = useState<AgentInfo | null>(null);

  return (
    <>
      <Loadable state={agents}>
        {(data) => (
          <Panel
            title="Agents"
            flush
            actions={<span className="small muted">{data.agents.length} specialists</span>}
          >
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th>What it does</th>
                    <th>Output contract</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {data.agents.map((row) => (
                    <tr key={row.agent_type}>
                      <td>{label(row.agent_type)}</td>
                      <td className="small muted">{row.description}</td>
                      <td className="small mono">{row.output_model ?? "—"}</td>
                      <td>
                        <button className="btn-sm" onClick={() => setOpen(row)}>
                          Schema
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
      </Loadable>

      {open && (
        <Modal title={label(open.agent_type)} onClose={() => setOpen(null)}>
          <div className="col">
            <p className="small">{open.description}</p>
            <Note>
              Every reply from this agent is validated against this schema before anything is
              stored. Output that does not fit is discarded, not guessed at.
            </Note>
            <pre className="log">{JSON.stringify(open["schema"] ?? {}, null, 2)}</pre>
          </div>
        </Modal>
      )}
    </>
  );
}
