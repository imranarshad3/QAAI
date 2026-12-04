/** Shared primitives. Status colour is always paired with its text label and
 *  every control here is reachable by keyboard (UI_UX_SPECIFICATION.md). */

import { useEffect, useId, useRef, type ReactNode } from "react";
import { ApiError } from "../lib/api";

export function Panel({
  title,
  actions,
  children,
  flush,
  footer,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  flush?: boolean;
  footer?: ReactNode;
}) {
  return (
    <section className="panel">
      {(title || actions) && (
        <header className="panel-head">
          {typeof title === "string" ? <h2>{title}</h2> : title}
          {actions && <div className="row">{actions}</div>}
        </header>
      )}
      <div className={flush ? "panel-body flush" : "panel-body"}>{children}</div>
      {footer && <footer className="panel-foot">{footer}</footer>}
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="panel stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

const TONES: Record<string, string> = {
  passed: "pass", pass: "pass", verified: "pass", match: "pass", ok: "pass",
  approved: "pass", active: "pass", resolved: "pass", completed: "pass", closed: "pass",
  failed: "fail", fail: "fail", error: "fail", critical: "fail", not_verified: "fail",
  difference_detected: "fail", reopened: "fail", open: "fail", major: "fail",
  blocked: "warn", needs_approval: "warn", review_required: "warn", warning: "warn",
  cancelled: "warn", inconclusive: "warn", baseline_missing: "warn", minor: "warn",
  ready_for_verification: "warn", triaged: "warn", in_progress: "warn", partial: "warn",
  running: "info", queued: "info", pending: "info", draft: "info", trivial: "info",
  skipped: "", not_run: "", archived: "", manual: "", unknown: "",
};

export function label(value: string): string {
  return value.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function Badge({ value, tone, plain }: { value: string; tone?: string; plain?: boolean }) {
  const resolved = tone ?? TONES[value] ?? "";
  return <span className={`badge ${resolved} ${plain ? "plain" : ""}`.trim()}>{label(value)}</span>;
}

export function Field({
  label: text,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <div className="field">
      <label>{text}</label>
      {children}
      {hint && !error && <span className="hint">{hint}</span>}
      {error && <span className="err">{error}</span>}
    </div>
  );
}

export function EmptyState({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      <p>{body}</p>
      {action}
    </div>
  );
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="col" aria-busy="true" aria-live="polite">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton" style={{ height: 14, width: `${90 - i * 12}%` }} />
      ))}
      <span className="small faint">Loading…</span>
    </div>
  );
}

export function ErrorNote({ error, onRetry }: { error: Error | ApiError; onRetry?: () => void }) {
  const detail = error instanceof ApiError ? `${error.code}: ${error.message}` : error.message;
  return (
    <div className="banner err" role="alert">
      <div className="col" style={{ gap: 4 }}>
        <strong>Something went wrong</strong>
        <span>{detail}</span>
      </div>
      {onRetry && (
        <button className="btn-sm" onClick={onRetry} style={{ marginLeft: "auto" }}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Note({ children, tone = "info" }: { children: ReactNode; tone?: string }) {
  return (
    <div className={`banner ${tone}`} role="note">
      <span>{children}</span>
    </div>
  );
}

/** Loading / error / empty / content in one place so no screen invents its own. */
export function Loadable<T>({
  state,
  empty,
  children,
}: {
  state: { data: T | undefined; loading: boolean; error: Error | undefined; reload: () => void };
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (state.error) return <ErrorNote error={state.error} onRetry={state.reload} />;
  if (state.loading && state.data === undefined) return <Skeleton />;
  if (state.data === undefined) return <>{empty ?? null}</>;
  if (Array.isArray(state.data) && state.data.length === 0 && empty) return <>{empty}</>;
  return <>{children(state.data)}</>;
}

export function Drawer({
  title,
  subtitle,
  onClose,
  children,
  footer,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : "Details"}
        tabIndex={-1}
        ref={ref}
        onClick={(e) => e.stopPropagation()}
      >
        <header className="drawer-head">
          <div className="col" style={{ gap: 2, minWidth: 0 }}>
            <h2>{title}</h2>
            {subtitle && <span className="small muted">{subtitle}</span>}
          </div>
          <button className="btn-ghost" onClick={onClose} aria-label="Close details">
            Close
          </button>
        </header>
        <div className="drawer-body">{children}</div>
        {footer && <footer className="drawer-foot">{footer}</footer>}
      </div>
    </div>
  );
}

export function Modal({
  title,
  onClose,
  children,
  footer,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const id = useId();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
        onClick={(e) => e.stopPropagation()}
      >
        <header className="panel-head">
          <h2 id={id}>{title}</h2>
          <button className="btn-ghost btn-sm" onClick={onClose} aria-label="Close dialog">
            Close
          </button>
        </header>
        <div className="panel-body">{children}</div>
        {footer && <footer className="panel-foot row">{footer}</footer>}
      </div>
    </div>
  );
}

export function Tabs<T extends string>({
  tabs,
  active,
  onChange,
}: {
  tabs: readonly T[];
  active: T;
  onChange: (tab: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab}
          role="tab"
          aria-selected={tab === active}
          onClick={() => onChange(tab)}
        >
          {label(tab)}
        </button>
      ))}
    </div>
  );
}

export function KeyValue({ items }: { items: Array<[string, ReactNode]> }) {
  return (
    <dl className="kv">
      {items.map(([k, v]) => (
        <div key={k} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Stacked proportion bar. Rendered only from counts the API returned. */
export function StackBar({ parts }: { parts: Array<{ value: number; tone: string; label: string }> }) {
  const total = parts.reduce((sum, p) => sum + p.value, 0);
  if (total === 0) return <span className="small faint">No data yet</span>;
  const colour: Record<string, string> = {
    pass: "var(--pass)", fail: "var(--fail)", warn: "var(--warn)",
    info: "var(--info)", neutral: "var(--border-strong)",
  };
  return (
    <div className="col" style={{ gap: 6 }}>
      <div
        className="bar"
        role="img"
        aria-label={parts.map((p) => `${p.label}: ${p.value}`).join(", ")}
      >
        {parts
          .filter((p) => p.value > 0)
          .map((p) => (
            <span
              key={p.label}
              style={{ width: `${(p.value / total) * 100}%`, background: colour[p.tone] ?? colour.neutral }}
            />
          ))}
      </div>
      <div className="row-wrap small muted">
        {parts
          .filter((p) => p.value > 0)
          .map((p) => (
            <span key={p.label} className="nums">
              {p.label}: {p.value}
            </span>
          ))}
      </div>
    </div>
  );
}

/** Day-by-day bars. Drawn from real counts, nothing synthetic.
 *  Default mode stacks passed/failed/blocked per day (test runs). Pass `bars`
 *  to draw one grouped bar per named numeric field instead (e.g. SEO clicks
 *  and sessions) — the same SVG, no new chart library. */
export function TrendChart({
  days,
  bars,
  emptyTitle = "No run history yet",
  emptyBody = "Charts appear once test runs have produced results. Nothing here is sample data.",
}: {
  days: Array<{
    date: string;
    passed?: number;
    failed?: number;
    blocked?: number;
    [key: string]: number | string | null | undefined;
  }>;
  bars?: Array<{ key: string; label: string; color: string }>;
  emptyTitle?: string;
  emptyBody?: string;
}) {
  if (days.length === 0) {
    return <EmptyState title={emptyTitle} body={emptyBody} />;
  }
  if (bars) {
    const max = Math.max(
      ...days.flatMap((d) => bars.map((b) => Number(d[b.key] ?? 0))),
      1,
    );
    const slot = bars.length * 16 + 10;
    const width = Math.max(days.length * slot, 240);
    const height = 120;
    return (
      <figure style={{ margin: 0 }}>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          width="100%"
          height={height}
          role="img"
          aria-label={`Daily values for the last ${days.length} days`}
        >
          {days.map((day, i) => {
            const x0 = i * slot + 6;
            return (
              <g key={day.date}>
                {bars.map((bar, j) => {
                  const v = Number(day[bar.key] ?? 0);
                  const h = ((height - 30) * v) / max;
                  return (
                    <rect
                      key={bar.key}
                      x={x0 + j * 16}
                      y={height - 18 - h}
                      width={12}
                      height={h}
                      fill={bar.color}
                      rx={2}
                    >
                      <title>{`${day.date}: ${bar.label} ${v}`}</title>
                    </rect>
                  );
                })}
                {i % Math.ceil(days.length / 8) === 0 && (
                  <text x={x0} y={height - 4} fontSize="9" fill="var(--text-faint)">
                    {day.date.slice(5)}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        <figcaption className="small muted row-wrap" style={{ gap: 12 }}>
          {bars.map((bar) => (
            <span key={bar.key}>
              <span
                style={{
                  display: "inline-block",
                  width: 10,
                  height: 10,
                  background: bar.color,
                  borderRadius: 2,
                  marginRight: 4,
                }}
              />
              {bar.label}
            </span>
          ))}
        </figcaption>
      </figure>
    );
  }
  const max = Math.max(
    ...days.map((d) => (d.passed ?? 0) + (d.failed ?? 0) + (d.blocked ?? 0)),
    1,
  );
  const width = Math.max(days.length * 26, 240);
  const height = 120;
  return (
    <figure style={{ margin: 0 }}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        height={height}
        role="img"
        aria-label={`Results per day for the last ${days.length} days`}
      >
        {days.map((day, i) => {
          const passed = day.passed ?? 0;
          const failed = day.failed ?? 0;
          const total = passed + failed + (day.blocked ?? 0);
          const x = i * 26 + 6;
          let y = height - 18;
          const barsEls: ReactNode[] = [];
          const segments = [
            { v: passed, c: "var(--pass)" },
            { v: failed, c: "var(--fail)" },
            { v: day.blocked ?? 0, c: "var(--warn)" },
          ];
          for (const segment of segments) {
            if (segment.v <= 0) continue;
            const h = ((height - 30) * segment.v) / max;
            y -= h;
            barsEls.push(<rect key={segment.c} x={x} y={y} width={14} height={h} fill={segment.c} rx={2} />);
          }
          return (
            <g key={day.date}>
              {barsEls}
              <title>{`${day.date}: ${total} results (${passed} passed, ${failed} failed)`}</title>
              {i % Math.ceil(days.length / 8) === 0 && (
                <text x={x} y={height - 4} fontSize="9" fill="var(--text-faint)">
                  {day.date.slice(5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <figcaption className="small muted row-wrap" style={{ gap: 12 }}>
        <span>Passed</span>
        <span>Failed</span>
        <span>Blocked</span>
      </figcaption>
    </figure>
  );
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;
}
