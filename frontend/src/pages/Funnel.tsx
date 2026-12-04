import { useState } from "react";
import { api } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { ExitPage, FunnelDefinition, FunnelSummary } from "../lib/types";
import { useProjects } from "../project";
import { ProjectGate } from "../components/ProjectGate";
import {
  Badge,
  EmptyState,
  ErrorNote,
  Loadable,
  Note,
  Panel,
  Stat,
} from "../components/ui";

const MATCH_TYPES = ["exact", "prefix", "contains"] as const;

interface StepDraft {
  label: string;
  page_path: string;
  match_type: string;
}

const DEFAULT_STEPS: StepDraft[] = [
  { label: "Home", page_path: "/", match_type: "exact" },
  { label: "Collections", page_path: "/collections", match_type: "exact" },
  { label: "Product", page_path: "/products/", match_type: "prefix" },
  { label: "Checkout", page_path: "/checkout", match_type: "exact" },
];

export function Funnel() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const { project } = useProjects();
  const [selectedId, setSelectedId] = useState("");
  const [name, setName] = useState("Purchase funnel");
  const [steps, setSteps] = useState<StepDraft[]>(DEFAULT_STEPS);

  const funnels = useAsync(
    (signal) => api.get<FunnelDefinition[]>(`/projects/${projectId}/funnels`, {}, signal),
    [projectId],
  );
  const selected = funnels.data?.find((f) => f.id === selectedId) ?? funnels.data?.[0];
  const summary = useAsync(
    (signal) =>
      selected
        ? api.get<FunnelSummary>(
            `/projects/${projectId}/funnels/${selected.id}/summary`, {}, signal)
        : Promise.resolve(undefined as unknown as FunnelSummary),
    [projectId, selected?.id],
  );
  const exits = useAsync(
    (signal) =>
      api.get<{ pages: ExitPage[]; ga4_connected: boolean; message?: string }>(
        `/projects/${projectId}/funnel/exits`, {}, signal),
    [projectId],
  );

  const create = useAction(async () => {
    const funnel = await api.post<FunnelDefinition>(`/projects/${projectId}/funnels`, {
      name: name.trim() || "Purchase funnel",
      steps: steps.filter((s) => s.label.trim() && s.page_path.trim()),
      is_default: (funnels.data?.length ?? 0) === 0,
    });
    setSelectedId(funnel.id);
    funnels.reload();
  });

  const remove = useAction(async (funnelId: string) => {
    await api.del(`/funnels/${funnelId}`, { project_id: projectId });
    if (selectedId === funnelId) setSelectedId("");
    funnels.reload();
  });

  const updateStep = (index: number, patch: Partial<StepDraft>) => {
    setSteps((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  };

  return (
    <>
      <div className="row-wrap">
        <div className="col" style={{ gap: 2 }}>
          <h2>{project?.name ?? "Project"} funnel</h2>
          <span className="small muted">
            Where customers leave the site: define the steps, and — once GA4 is connected —
            see the drop-off at each step and the top exit pages.
          </span>
        </div>
      </div>

      <Note>
        GA4 is not connected yet, so this page shows saved funnel definitions and an empty
        state — not invented numbers. Data is 24–48 hours behind once GA4 is connected
        (Step 2).
      </Note>
      <Note tone="warn">
        Bounce means the visitor left after one page. Exit means they left from this page
        after viewing other pages first. They are not the same.
      </Note>

      {create.error ? <ErrorNote error={create.error} /> : null}
      {remove.error ? <ErrorNote error={remove.error} /> : null}

      <Panel title="Define a funnel">
        <div className="col">
          <label className="small">
            Funnel name
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
          </label>
          {steps.map((step, i) => (
            <div key={i} className="row-wrap">
              <span className="small muted nums">{i + 1}.</span>
              <input
                aria-label={`Step ${i + 1} label`}
                value={step.label}
                onChange={(e) => updateStep(i, { label: e.target.value })}
                placeholder="Label"
                style={{ width: 160 }}
              />
              <input
                aria-label={`Step ${i + 1} page path`}
                value={step.page_path}
                onChange={(e) => updateStep(i, { page_path: e.target.value })}
                placeholder="/page-path"
                style={{ flex: 1 }}
              />
              <select
                aria-label={`Step ${i + 1} match type`}
                value={step.match_type}
                onChange={(e) => updateStep(i, { match_type: e.target.value })}
              >
                {MATCH_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
              <button
                className="btn btn-sm"
                onClick={() => setSteps((rows) => rows.filter((_, j) => j !== i))}
                disabled={steps.length <= 1}
              >
                Remove
              </button>
            </div>
          ))}
          <div className="row-wrap">
            <button
              className="btn btn-sm"
              onClick={() =>
                setSteps((rows) => [...rows, { label: "", page_path: "", match_type: "exact" }])
              }
            >
              Add step
            </button>
            <button className="btn btn-primary" onClick={() => create.run()} disabled={create.pending}>
              {create.pending ? "Saving…" : "Save funnel"}
            </button>
            <span className="small muted">
              Paths are not hardcoded: pick each step from the site&apos;s real pages.
            </span>
          </div>
        </div>
      </Panel>

      <Loadable
        state={funnels}
        empty={
          <EmptyState
            title="No funnel yet"
            body="Save a funnel above — for example Home → Collections → Product → Checkout — and it will be ready for GA4 data."
          />
        }
      >
        {(rows) => (
          <>
            <div className="row-wrap">
              <label className="small muted" htmlFor="funnel-select">
                Funnel
              </label>
              <select
                id="funnel-select"
                value={selected?.id ?? ""}
                onChange={(e) => setSelectedId(e.target.value)}
                style={{ width: 260 }}
              >
                {rows.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
              {selected ? (
                <button className="btn btn-sm" onClick={() => remove.run(selected.id)}>
                  Delete funnel
                </button>
              ) : null}
            </div>

            <Loadable state={summary}>
              {(s) => (
                <>
                  {!s.ga4_connected ? (
                    <Panel title="Funnel">
                      <EmptyState
                        title="No GA4 data yet"
                        body={
                          s.message ??
                          "Connect GA4 (Step 2) to see where customers leave the site."
                        }
                      />
                      <div className="col" style={{ marginTop: 12 }}>
                        <span className="small muted">Saved steps for “{s.funnel.name}”:</span>
                        {s.funnel.steps.map((step) => (
                          <div key={step.step_no} className="row">
                            <span className="small muted nums">{step.step_no}.</span>
                            <span className="small">{step.label}</span>
                            <span className="small mono muted">{step.page_path}</span>
                            <Badge value={step.match_type} plain />
                          </div>
                        ))}
                      </div>
                    </Panel>
                  ) : (
                    <>
                      <div className="grid grid-4">
                        {s.steps.map((step) => (
                          <Stat
                            key={step.step_no}
                            label={`${step.step_no}. ${step.step_label}`}
                            value={step.users}
                            hint={
                              step.conversion_from_previous === null
                                ? "First step"
                                : `${step.conversion_from_previous}% from previous · ` +
                                  `drop-off ${step.drop_off_rate ?? "—"}%`
                            }
                          />
                        ))}
                      </div>
                      {s.biggest_drop ? (
                        <Note tone="warn">
                          Biggest drop: {s.biggest_drop.step_label} —{" "}
                          {s.biggest_drop.drop_off_rate ?? "—"}% of visitors leave before this
                          step. This is where most customers turn back.
                        </Note>
                      ) : null}
                    </>
                  )}
                </>
              )}
            </Loadable>
          </>
        )}
      </Loadable>

      <Panel title="Where customers leave" flush>
        <Loadable
          state={exits}
          empty={
            <EmptyState
              title="No GA4 data yet"
              body="Top exit pages appear here once GA4 is connected."
            />
          }
        >
          {(data) =>
            data.pages.length === 0 ? (
              <EmptyState
                title="No GA4 data yet"
                body="Top exit pages appear here once GA4 is connected."
              />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Page</th>
                      <th>Sessions</th>
                      <th>Exits</th>
                      <th>Exit rate</th>
                      <th>Bounce rate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.pages.map((page) => (
                      <tr key={page.page_path}>
                        <td className="small mono">{page.page_path}</td>
                        <td className="small nums">{page.sessions}</td>
                        <td className="small nums">{page.exits}</td>
                        <td className="small nums">
                          {page.exit_rate === null ? "—" : `${page.exit_rate}%`}
                        </td>
                        <td className="small nums">
                          {page.bounce_rate === null ? "—" : `${page.bounce_rate}%`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          }
        </Loadable>
      </Panel>
    </>
  );
}
