/** Typed API client. One request helper; every call goes through it so error
 *  shapes, project scoping and JSON handling exist in a single place. */

/** Same-origin in dev (the Vite proxy forwards /api). Set VITE_API_BASE to an
 *  absolute origin when the API runs somewhere else, e.g. a hosted frontend. */
const BASE = `${import.meta.env.VITE_API_BASE ?? ""}/api/v1`;

/** Shared token for a hosted API. It ships inside this bundle, so it keeps
 *  strangers out of the server, not the server's data out of this page. */
const TOKEN = import.meta.env.VITE_API_TOKEN ?? "";

/** Links the browser loads directly (images, downloads) cannot send a header. */
function signed(url: string): string {
  if (!TOKEN) return url;
  return url + (url.includes("?") ? "&" : "?") + `access_token=${encodeURIComponent(TOKEN)}`;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: unknown[] = [],
  ) {
    super(message);
  }

  /** Field-level messages, for inline form validation. */
  get fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const d of this.details) {
      const item = d as { field?: string; message?: string };
      if (item?.field) out[item.field.replace(/^body\./, "")] = item.message ?? "Invalid value.";
    }
    return out;
  }
}

type Query = Record<string, string | number | boolean | undefined | null>;

function withQuery(path: string, query?: Query): string {
  if (!query) return BASE + path;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  }
  const qs = params.toString();
  return BASE + path + (qs ? `?${qs}` : "");
}

async function request<T>(
  method: string,
  path: string,
  options: { body?: unknown; query?: Query; signal?: AbortSignal; form?: FormData } = {},
): Promise<T> {
  const init: RequestInit = { method, signal: options.signal };
  const headers: Record<string, string> = TOKEN ? { Authorization: `Bearer ${TOKEN}` } : {};
  if (options.form) {
    init.body = options.form;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  init.headers = headers;
  const response = await fetch(withQuery(path, options.query), init);
  if (response.status === 204) return undefined as T;

  const text = await response.text();
  const payload = text ? safeJson(text) : null;
  // A 200 that is not JSON means we reached something other than the API —
  // a proxy, a login page, or a static host with no backend behind it.
  if (response.ok && typeof payload === "string") {
    throw new ApiError(
      response.status,
      "NOT_THE_API",
      "The API did not answer. Check that the Verity QA server is running and that VITE_API_BASE points at it.",
    );
  }
  if (!response.ok) {
    const error = (payload as { error?: { code?: string; message?: string; details?: unknown[] } })
      ?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "HTTP_ERROR",
      error?.message ?? `Request failed (${response.status}).`,
      error?.details ?? [],
    );
  }
  return payload as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export const api = {
  get: <T>(path: string, query?: Query, signal?: AbortSignal) =>
    request<T>("GET", path, { query, signal }),
  post: <T>(path: string, body?: unknown, query?: Query) =>
    request<T>("POST", path, { body, query }),
  put: <T>(path: string, body?: unknown, query?: Query) => request<T>("PUT", path, { body, query }),
  patch: <T>(path: string, body?: unknown, query?: Query) =>
    request<T>("PATCH", path, { body, query }),
  del: <T>(path: string, query?: Query) => request<T>("DELETE", path, { query }),
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, { form }),
};

/** Artifact content is served by the API; the path is never exposed. */
export function artifactUrl(id: string, projectId: string): string {
  return signed(`${BASE}/artifacts/${id}/content?project_id=${encodeURIComponent(projectId)}`);
}

export function exportUrl(reportId: string, projectId: string, format: string): string {
  return signed(
    `${BASE}/reports/${reportId}/export?project_id=${encodeURIComponent(projectId)}&format=${format}`,
  );
}

/** Server-sent run events. Returns an unsubscribe function.
 *  Frames are unnamed, so one handler sees every event; the type is in the payload. */
export interface RunEvent {
  run_id: string;
  event: string;
  data: Record<string, unknown>;
  ts: string;
}

export function subscribeRun(
  runId: string,
  projectId: string,
  onEvent: (event: RunEvent) => void,
  onError?: () => void,
): () => void {
  const source = new EventSource(
    `${BASE}/runs/${runId}/events?project_id=${encodeURIComponent(projectId)}`,
  );
  source.onmessage = (message) => {
    try {
      onEvent(JSON.parse(message.data) as RunEvent);
    } catch {
      /* a malformed frame is ignored rather than killing the stream */
    }
  };
  source.onerror = () => {
    onError?.();
    source.close();
  };
  return () => source.close();
}
