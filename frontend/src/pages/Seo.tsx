import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type {
  SeoIssueGroup,
  SeoPageCheck,
  SeoStatus,
  SeoSummary,
  SeoSyncJob,
  SeoTrendDay,
} from "../lib/types";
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
  TrendChart,
  formatDate,
} from "../components/ui";

const RANGES = [7, 30, 90];

export function Seo() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const { project } = useProjects();
  const [range, setRange] = useState(30);
  const [syncNote, setSyncNote] = useState("");
  const [job, setJob] = useState<SeoSyncJob | null>(null);
  const [jobError, setJobError] = useState<Error | undefined>(undefined);

  const status = useAsync(
    (signal) => api.get<SeoStatus>(`/projects/${projectId}/seo/status`, undefined, signal),
    [projectId],
  );
  const summary = useAsync(
    (signal) =>
      api.get<SeoSummary>(`/projects/${projectId}/seo/summary`, { days: range }, signal),
    [projectId, range],
  );
  const trend = useAsync(
    (signal) =>
      api.get<SeoTrendDay[]>(`/projects/${projectId}/seo/trend`, { days: range }, signal),
    [projectId, range],
  );
  const pages = useAsync(
    (signal) => api.get<SeoPageCheck[]>(`/projects/${projectId}/seo/pages`, {}, signal),
    [projectId, summary.data?.latest_snapshot?.id],
  );
  const issues = useAsync(
    (signal) => api.get<SeoIssueGroup[]>(`/projects/${projectId}/seo/issues`, {}, signal),
    [projectId, summary.data?.latest_snapshot?.id],
  );

  const reloadAll = () => {
    status.reload();
    summary.reload();
    trend.reload();
    pages.reload();
    issues.reload();
  };

  // A full 10-page sync takes minutes (each page is a self-crawl plus two
  // PageSpeed calls), far longer than a browser fetch will wait — so the
  // check always runs in the background: POST returns 202 immediately with
  // a job, and this polls the job every 3s until it finishes or fails.
  // The synchronous endpoint is kept for API callers and 1-page checks.
  const sync = useAction(async () => {
    setSyncNote("");
    setJobError(undefined);
    const started = await api.post<SeoSyncJob>(
      `/projects/${projectId}/seo/sync`, { urls: [] }, { background: true });
    setJob(started);
  });

  useEffect(() => {
    if (!job || job.state !== "running") return;
    const poll = async () => {
      try {
        const current = await api.get<SeoSyncJob>(
          `/projects/${projectId}/seo/sync-jobs/${job.id}`);
        setJob(current);
        if (current.state === "done") {
          setSyncNote(
            `Checked ${current.pages_checked} pages, ${current.pages_with_issues} with issues.`,
          );
          reloadAll();
        } else if (current.state === "failed") {
          setJobError(new Error(current.error || "SEO check failed."));
          reloadAll();
        }
      } catch (err: unknown) {
        // Polling itself failed (e.g. the server restarted and the job is
        // gone): stop, say so honestly, and refresh — the snapshot still
        // shows every page the check had finished.
        setJobError(err instanceof Error ? err : new Error(String(err)));
        setJob(null);
        reloadAll();
      }
    };
    const timer = window.setInterval(poll, 3000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.id, job?.state, projectId]);

  const syncRunning = job?.state === "running";

  const psi = status.data?.connections.find((c) => c.source === "pagespeed");
  const gsc = status.data?.connections.find((c) => c.source === "gsc");

  return (
    <>
      <div className="row-wrap">
        <div className="col" style={{ gap: 2 }}>
          <h2>{project?.name ?? "Project"} SEO</h2>
          <span className="small muted">
            SEO over time: on-page checks, PageSpeed and — once connected — Google
            Search Console. Every figure comes from stored checks, never estimates.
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
        <button
          className="btn btn-primary"
          onClick={() => sync.run()}
          disabled={sync.pending || syncRunning}
        >
          {syncRunning
            ? `Checking… ${job?.pages_checked ?? 0} of ${job?.pages_total ?? 10} pages`
            : sync.pending
              ? "Starting SEO check…"
              : "Run SEO check"}
        </button>
        <span className="small muted">
          Checks up to 10 pages from the active environment, in the background —
          you can keep working while it runs. PageSpeed needs a PSI_API_KEY on
          the server; without it only the on-page checks run. On the free tier
          the server sleeps after 15 idle minutes, which stops a running check;
          pages it already finished stay saved.
        </span>
      </div>

      {sync.error ? <ErrorNote error={sync.error} /> : null}
      {jobError ? <ErrorNote error={jobError} /> : null}
      {syncRunning ? (
        <Note>
          SEO check running in the background — {job?.pages_checked ?? 0} of{" "}
          {job?.pages_total ?? 10} pages checked so far. This page refreshes
          itself when it finishes.
        </Note>
      ) : null}
      {syncNote ? <Note>{syncNote}</Note> : null}
      {!status.data?.psi_configured && (
        <Note tone="warn">
          PageSpeed is not configured: no PSI_API_KEY in the server environment. On-page
          checks still run; PageSpeed scores will be empty until the key is added.
        </Note>
      )}
      {gsc?.status === "not_connected" && (
        <Note>
          Google Search Console is not connected yet — clicks, impressions and position
          need the GSC OAuth step (Step 3). The on-page checks and PageSpeed below already
          work without it.
        </Note>
      )}

      <Loadable state={summary}>
        {(s) => (
          <>
            <div className="grid grid-4">
              <Stat
                label="Clicks (GSC)"
                value={s.gsc_connected ? s.clicks : "—"}
                hint={s.gsc_connected ? `${range} days` : "GSC not connected"}
              />
              <Stat
                label="Impressions (GSC)"
                value={s.gsc_connected ? s.impressions : "—"}
                hint={s.gsc_connected ? `CTR ${s.ctr ?? "—"}%` : "GSC not connected"}
              />
              <Stat
                label="Avg. position (GSC)"
                value={s.avg_position ?? "—"}
                hint={s.gsc_connected ? `${range} days` : "GSC not connected"}
              />
              <Stat
                label="Mobile PageSpeed"
                value={s.avg_mobile_score ?? "—"}
                hint={
                  s.latest_snapshot
                    ? `Desktop ${s.avg_desktop_score ?? "—"} · ${formatDate(s.latest_snapshot.captured_at)}`
                    : "No check run yet"
                }
              />
            </div>

            <div className="grid grid-2">
              <Panel title="Clicks and sessions over time">
                <Loadable
                  state={trend}
                  empty={
                    <EmptyState
                      title="No SEO history yet"
                      body="Run an SEO check, or connect Search Console / GA4, and daily figures will appear here. A day with no data has no bar."
                    />
                  }
                >
                  {(days) => (
                    <TrendChart
                      days={days}
                      bars={[
                        { key: "clicks", label: "Clicks", color: "var(--info)" },
                        { key: "sessions", label: "Sessions", color: "var(--pass)" },
                      ]}
                      emptyTitle="No SEO history yet"
                      emptyBody="Run an SEO check, or connect Search Console / GA4, and daily figures will appear here."
                    />
                  )}
                </Loadable>
              </Panel>
              <Panel title="Latest check">
                {s.latest_snapshot ? (
                  <div className="col">
                    <span className="small">
                      {s.pages_checked} pages checked, {s.pages_with_issues} with issues,{" "}
                      {s.issues_total} issues in total.
                    </span>
                    <span className="small muted">
                      {formatDate(s.latest_snapshot.captured_at)} · source{" "}
                      {s.latest_snapshot.source}
                    </span>
                    {s.latest_snapshot.notes ? (
                      <span className="small muted">{s.latest_snapshot.notes}</span>
                    ) : null}
                  </div>
                ) : (
                  <EmptyState
                    title="No SEO check yet"
                    body="Press “Run SEO check” to check the site's pages for title, meta, H1, canonical and alt-text problems."
                  />
                )}
              </Panel>
            </div>
          </>
        )}
      </Loadable>

      <div className="grid grid-2">
        <Panel title="Issues" flush>
          <Loadable
            state={issues}
            empty={
              <EmptyState
                title="No issues found"
                body="Either the last check found nothing, or no check has run yet."
              />
            }
          >
            {(rows) => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Issue</th>
                      <th>Severity</th>
                      <th>Pages</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.code}>
                        <td className="small">
                          <span className="mono">{row.code}</span>
                          <br />
                          <span className="muted">{row.message}</span>
                        </td>
                        <td>
                          <Badge value={row.severity} />
                        </td>
                        <td className="small nums">{row.count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Loadable>
        </Panel>

        <Panel title="Pages" flush>
          <Loadable
            state={pages}
            empty={
              <EmptyState
                title="No pages checked yet"
                body="Pages appear here after the first SEO check."
              />
            }
          >
            {(rows) => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Page</th>
                      <th>Title</th>
                      <th>Mobile</th>
                      <th>Issues</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((page) => (
                      <tr key={page.id}>
                        <td className="small mono truncate" style={{ maxWidth: 220 }}>
                          {page.url}
                        </td>
                        <td className="small">
                          {page.title || "—"}
                          <br />
                          <span className="muted">
                            {page.title_length} chars · H1 ×{page.h1_count}
                          </span>
                        </td>
                        <td className="small nums">{page.mobile_score ?? "—"}</td>
                        <td className="small nums">{page.issues.length}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Loadable>
        </Panel>
      </div>

      <Panel title="Connections">
        <Loadable state={status}>
          {(st) => (
            <div className="col">
              {st.connections.map((conn) => (
                <div key={conn.source} className="row">
                  <span className="mono small">{conn.source}</span>
                  <span className="spacer" />
                  <Badge value={conn.status} />
                  <span className="small muted">
                    {conn.last_sync_at ? formatDate(conn.last_sync_at) : "never synced"}
                  </span>
                </div>
              ))}
              <span className="small muted">
                Keys are never stored here. PageSpeed uses PSI_API_KEY from the server
                environment; GSC and GA4 need OAuth (Steps 2–3).
              </span>
              {psi && psi.status === "not_connected" && psi.last_error ? (
                <span className="small muted">{psi.last_error}</span>
              ) : null}
            </div>
          )}
        </Loadable>
      </Panel>
    </>
  );
}
