import { useState } from "react";
import { api } from "../lib/api";
import { useAction, useAsync, useLocalStorage } from "../lib/hooks";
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
  formatDate,
  label,
} from "../components/ui";

interface Workspace {
  settings: Record<string, Record<string, unknown>>;
  runtime: { app_env: string; demo_mode: boolean; providers_configured: string[] };
}

interface SettingRow {
  key: string;
  value: Record<string, unknown>;
  updated_at?: string;
}

/** Server limits come from the environment at startup. Their names are safe to
 *  document; their values belong to the server, so nothing here edits them. */
const SERVER_VARIABLES = [
  ["VERITY_BROWSER_HEADLESS", "Whether runs use a headless browser"],
  ["VERITY_NAV_TIMEOUT_MS", "Per-navigation timeout"],
  ["VERITY_ACTION_TIMEOUT_MS", "Per-action timeout"],
  ["VERITY_MAX_PAGES", "Page ceiling for an exploration"],
  ["VERITY_MAX_DEPTH", "Link depth ceiling for an exploration"],
  ["VERITY_RUN_TIMEOUT_S", "Whole-run timeout"],
  ["VERITY_MAX_UPLOAD_BYTES", "Largest accepted requirement document"],
  ["VERITY_ARTIFACT_RETENTION_DAYS", "How long evidence is kept"],
  ["VERITY_VISUAL_DIFF_THRESHOLD", "Default visual difference allowance"],
  ["VERITY_AI_TIMEOUT_S", "Per-agent call timeout"],
  ["VERITY_AI_MAX_RETRIES", "Agent retries before failing"],
] as const;

export function Settings() {
  const workspace = useAsync(
    (signal) => api.get<Workspace>("/settings/workspace", undefined, signal),
    [],
  );
  const [theme, setTheme] = useLocalStorage("verity.theme", "light");
  const [browser, setBrowser] = useLocalStorage("verity.defaults.browser", "chromium");
  const [viewport, setViewport] = useLocalStorage("verity.defaults.viewport", "1440x900");
  const [editing, setEditing] = useState<SettingRow | null>(null);

  const setDemo = useAction((enabled: boolean) =>
    api.put<SettingRow>("/settings/workspace/demo_mode", { value: { enabled } }),
  );

  return (
    <div className="col">
      <Panel title="Appearance and run defaults">
        <div className="col">
          <Note>
            These preferences are stored in this browser only. They prefill the run form; they do
            not change what the server allows.
          </Note>
          <div className="grid grid-3">
            <Field label="Theme">
              <select
                value={theme}
                onChange={(e) => {
                  setTheme(e.target.value);
                  document.documentElement.dataset.theme = e.target.value;
                }}
              >
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </Field>
            <Field label="Default browser">
              <select value={browser} onChange={(e) => setBrowser(e.target.value)}>
                <option value="chromium">Chromium</option>
                <option value="firefox">Firefox</option>
                <option value="webkit">WebKit</option>
              </select>
            </Field>
            <Field label="Default viewport" hint="Width x height, e.g. 1440x900.">
              <input
                className="mono"
                value={viewport}
                onChange={(e) => setViewport(e.target.value)}
              />
            </Field>
          </div>
        </div>
      </Panel>

      <Loadable state={workspace}>
        {(data) => (
          <>
            <Panel title="Runtime">
              <div className="col">
                <KeyValue
                  items={[
                    ["Environment", data.runtime.app_env],
                    [
                      "Providers with a key",
                      data.runtime.providers_configured.length
                        ? data.runtime.providers_configured.map(label).join(", ")
                        : "None — AI features are off, manual features are not",
                    ],
                    [
                      "Demo mode",
                      <Badge key="d" value={data.runtime.demo_mode ? "active" : "archived"} />,
                    ],
                  ]}
                />
                {setDemo.error && <ErrorNote error={setDemo.error} />}
                <label className="check">
                  <input
                    type="checkbox"
                    checked={data.runtime.demo_mode}
                    disabled={setDemo.pending}
                    onChange={(e) =>
                      void setDemo.run(e.target.checked).then((row) => row && workspace.reload())
                    }
                  />
                  <span>Demo mode</span>
                </label>
                <Note tone="warn">
                  This build ships no sample data: every screen shows what is actually stored.
                  The flag only records that you intend to demonstrate the product, so anything
                  added later can label itself.
                </Note>
              </div>
            </Panel>

            <Panel
              title="Workspace settings"
              flush
              actions={
                <button
                  className="btn-sm"
                  onClick={() => setEditing({ key: "", value: {} })}
                >
                  Add setting
                </button>
              }
            >
              {Object.keys(data.settings).length === 0 ? (
                <div className="panel-body">
                  <EmptyState
                    title="Nothing stored"
                    body="Workspace settings are shared JSON values. Credentials are rejected here on purpose."
                  />
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Key</th>
                        <th>Value</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(data.settings).map(([key, value]) => (
                        <tr key={key}>
                          <td className="mono small">{key}</td>
                          <td className="small mono truncate" style={{ maxWidth: 420 }}>
                            {JSON.stringify(value)}
                          </td>
                          <td>
                            <button
                              className="btn-sm"
                              onClick={() => setEditing({ key, value })}
                            >
                              Edit
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          </>
        )}
      </Loadable>

      <Panel title="Server limits">
        <div className="col">
          <Note>
            Read from the server environment when the API starts. Only the variable names are
            shown; Verity QA never displays or edits the values of your configuration files.
          </Note>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Variable</th>
                  <th>Controls</th>
                </tr>
              </thead>
              <tbody>
                {SERVER_VARIABLES.map(([name, what]) => (
                  <tr key={name}>
                    <td className="mono small">{name}</td>
                    <td className="small muted">{what}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </Panel>

      {editing && (
        <EditSetting
          row={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            workspace.reload();
          }}
        />
      )}
    </div>
  );
}

function EditSetting({
  row,
  onClose,
  onSaved,
}: {
  row: SettingRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [key, setKey] = useState(row.key);
  const [text, setText] = useState(JSON.stringify(row.value, null, 2));
  const [parseError, setParseError] = useState("");

  const save = useAction(() => {
    let value: unknown;
    try {
      value = JSON.parse(text);
    } catch {
      setParseError("That is not valid JSON.");
      return Promise.resolve(undefined);
    }
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
      setParseError("A setting value must be a JSON object.");
      return Promise.resolve(undefined);
    }
    setParseError("");
    return api.put<SettingRow>(`/settings/workspace/${encodeURIComponent(key)}`, { value });
  });

  return (
    <Modal
      title={row.key ? `Setting · ${row.key}` : "New setting"}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button
            className="btn-primary"
            disabled={save.pending || key.trim() === ""}
            onClick={() => save.run().then((saved) => saved && onSaved())}
          >
            {save.pending ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        <Note>
          Keys containing key, secret, token or password are refused by the API. Provider keys
          belong in the server environment.
        </Note>
        <Field label="Key">
          <input
            className="mono"
            value={key}
            disabled={row.key !== ""}
            onChange={(e) => setKey(e.target.value)}
          />
        </Field>
        <Field label="Value" hint="A JSON object." error={parseError}>
          <textarea className="mono" rows={8} value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        {row.updated_at && (
          <span className="small muted">Last changed {formatDate(row.updated_at)}</span>
        )}
      </div>
    </Modal>
  );
}
