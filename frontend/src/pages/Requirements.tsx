import { useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { ExtractResult, Requirement, RequirementDocument } from "../lib/types";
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
  formatDate,
  label,
} from "../components/ui";

const STATUSES = ["", "draft", "approved", "rejected"] as const;

export function Requirements() {
  return <ProjectGate>{(projectId) => <Body projectId={projectId} />}</ProjectGate>;
}

function Body({ projectId }: { projectId: string }) {
  const [status, setStatus] = useState<string>("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const docs = useAsync(
    (signal) =>
      api.get<RequirementDocument[]>(`/projects/${projectId}/documents`, undefined, signal),
    [projectId],
  );
  const reqs = useAsync(
    (signal) =>
      api.get<Requirement[]>(`/projects/${projectId}/requirements`, { status }, signal),
    [projectId, status],
  );
  const open = (reqs.data ?? []).find((r) => r.id === openId);

  return (
    <>
      <Documents projectId={projectId} state={docs} onExtracted={reqs.reload} />

      <Panel
        title="Requirements"
        actions={
          <>
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value)}
              aria-label="Filter by status"
            >
              {STATUSES.map((value) => (
                <option key={value} value={value}>
                  {value === "" ? "All statuses" : label(value)}
                </option>
              ))}
            </select>
            <button className="btn-sm" onClick={() => setCreating(true)}>
              Add by hand
            </button>
          </>
        }
        flush
      >
        <Loadable
          state={reqs}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No requirements"
                body="Upload a requirements document and extract from it, or add requirements by hand."
              />
            </div>
          }
        >
          {(rows) => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Key</th>
                    <th>Title</th>
                    <th>Criteria</th>
                    <th>Priority</th>
                    <th>Status</th>
                    <th>Flags</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((req) => (
                    <tr key={req.id}>
                      <td className="mono small">{req.external_key || "—"}</td>
                      <td>
                        <button className="btn-ghost btn-sm" onClick={() => setOpenId(req.id)}>
                          {req.title}
                        </button>
                      </td>
                      <td className="nums">{req.acceptance_criteria.length}</td>
                      <td>
                        <Badge value={req.priority} plain />
                      </td>
                      <td>
                        <Badge value={req.status} />
                      </td>
                      <td className="small muted">
                        {req.ambiguities.length > 0 && `${req.ambiguities.length} ambiguous `}
                        {req.conflicts.length > 0 && `${req.conflicts.length} conflicts`}
                        {req.ambiguities.length === 0 && req.conflicts.length === 0 && "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Loadable>
      </Panel>

      {creating && (
        <CreateRequirement
          projectId={projectId}
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            reqs.reload();
          }}
        />
      )}
      {open && (
        <RequirementDetail
          requirement={open}
          projectId={projectId}
          onClose={() => setOpenId(null)}
          onChanged={reqs.reload}
        />
      )}
    </>
  );
}

function Documents({
  projectId,
  state,
  onExtracted,
}: {
  projectId: string;
  state: ReturnType<typeof useAsync<RequirementDocument[]>>;
  onExtracted: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [result, setResult] = useState<ExtractResult | null>(null);

  const upload = useAction((file: File) => {
    const form = new FormData();
    form.append("file", file);
    return api.upload<RequirementDocument>(`/projects/${projectId}/documents`, form);
  });
  const extract = useAction((documentId: string) =>
    api.post<ExtractResult>(`/projects/${projectId}/requirements/extract`, {
      document_id: documentId,
      replace_existing: false,
    }),
  );

  return (
    <>
      <Panel
        title="Requirement documents"
        actions={
          <>
            <input
              ref={input}
              type="file"
              accept=".pdf,.docx,.md,.txt,.csv,.json"
              style={{ display: "none" }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) upload.run(file).then(() => state.reload());
                e.target.value = "";
              }}
            />
            <button
              className="btn-primary btn-sm"
              disabled={upload.pending}
              onClick={() => input.current?.click()}
            >
              {upload.pending ? "Uploading…" : "Upload document"}
            </button>
          </>
        }
        flush
      >
        {upload.error && (
          <div className="panel-body">
            <ErrorNote error={upload.error} />
          </div>
        )}
        {extract.error && (
          <div className="panel-body">
            <ErrorNote error={extract.error} />
          </div>
        )}
        <Loadable
          state={state}
          empty={
            <div className="panel-body">
              <EmptyState
                title="No documents"
                body="PDF, DOCX, Markdown, text, CSV and JSON are accepted. Text is extracted on upload."
              />
            </div>
          }
        >
          {(rows) => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Size</th>
                    <th>Processing</th>
                    <th>Uploaded</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((doc) => (
                    <tr key={doc.id}>
                      <td className="truncate" style={{ maxWidth: 260 }}>
                        {doc.filename}
                      </td>
                      <td className="nums small">{Math.round(doc.size_bytes / 1024)} KB</td>
                      <td>
                        <Badge value={doc.processing_status} />
                        {doc.processing_error && (
                          <span className="small muted"> {doc.processing_error}</span>
                        )}
                      </td>
                      <td className="small muted">{formatDate(doc.uploaded_at)}</td>
                      <td>
                        <button
                          className="btn-sm"
                          disabled={extract.pending || doc.processing_status !== "extracted"}
                          onClick={() =>
                            extract.run(doc.id).then((payload) => {
                              if (payload) {
                                setResult(payload);
                                onExtracted();
                              }
                            })
                          }
                        >
                          {extract.pending ? "Extracting…" : "Extract requirements"}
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

      {result && (
        <Modal
          title="Extraction finished"
          onClose={() => setResult(null)}
          footer={
            <>
              <div className="spacer" />
              <button className="btn-primary" onClick={() => setResult(null)}>
                Review the drafts
              </button>
            </>
          }
        >
          <div className="col">
            <Note tone={result.needs_review ? "warn" : "info"}>{result.note}</Note>
            <KeyValue
              items={[
                ["Requirements created", result.created],
                ["Needs review", result.needs_review ? "Yes" : "No"],
                ["Conflicts reported", result.conflicts.length],
                ["Missing acceptance criteria", result.missing_acceptance_criteria.length],
                ["Possible duplicates", result.possible_duplicates.length],
              ]}
            />
            {result.conflicts.length > 0 && (
              <div className="col" style={{ gap: 4 }}>
                <strong className="small">Conflicts</strong>
                {result.conflicts.map((text, i) => (
                  <span key={i} className="small muted">
                    · {text}
                  </span>
                ))}
              </div>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}

function CreateRequirement({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [title, setTitle] = useState("");
  const [key, setKey] = useState("");
  const [description, setDescription] = useState("");
  const [priority, setPriority] = useState("medium");
  const [criterion, setCriterion] = useState({ given: "", when: "", then: "" });

  const create = useAction(() =>
    api.post<Requirement>(`/projects/${projectId}/requirements`, {
      title,
      external_key: key,
      description,
      priority,
      acceptance_criteria:
        criterion.then.trim() === ""
          ? []
          : [{ given: criterion.given, when: criterion.when, then: criterion.then }],
    }),
  );
  const fields = create.error instanceof ApiError ? create.error.fieldErrors : {};

  return (
    <Modal
      title="New requirement"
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
            {create.pending ? "Saving…" : "Create requirement"}
          </button>
        </>
      }
    >
      <div className="col">
        {create.error && !Object.keys(fields).length && <ErrorNote error={create.error} />}
        <Field label="Title" error={fields["title"]}>
          <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        </Field>
        <Field label="External key" hint="Optional, e.g. REQ-014." error={fields["external_key"]}>
          <input value={key} onChange={(e) => setKey(e.target.value)} className="mono" />
        </Field>
        <Field label="Description" error={fields["description"]}>
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Priority">
          <select value={priority} onChange={(e) => setPriority(e.target.value)}>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
        </Field>
        <Field
          label="First acceptance criterion"
          hint="A requirement cannot be approved until it has at least one."
        >
          <div className="col" style={{ gap: 6 }}>
            <input
              placeholder="Given…"
              value={criterion.given}
              onChange={(e) => setCriterion({ ...criterion, given: e.target.value })}
            />
            <input
              placeholder="When…"
              value={criterion.when}
              onChange={(e) => setCriterion({ ...criterion, when: e.target.value })}
            />
            <input
              placeholder="Then…"
              value={criterion.then}
              onChange={(e) => setCriterion({ ...criterion, then: e.target.value })}
            />
          </div>
        </Field>
      </div>
    </Modal>
  );
}

function RequirementDetail({
  requirement,
  projectId,
  onClose,
  onChanged,
}: {
  requirement: Requirement;
  projectId: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [title, setTitle] = useState(requirement.title);
  const [description, setDescription] = useState(requirement.description);
  const [priority, setPriority] = useState(requirement.priority);

  const save = useAction(() =>
    api.patch<Requirement>(
      `/requirements/${requirement.id}`,
      { title, description, priority },
      { project_id: projectId },
    ),
  );
  const approve = useAction(() =>
    api.post<Requirement>(`/requirements/${requirement.id}/approve`, undefined, {
      project_id: projectId,
    }),
  );

  return (
    <Drawer
      title={requirement.title}
      subtitle={requirement.external_key || requirement.id}
      onClose={onClose}
      footer={
        <>
          <button
            className="btn-sm"
            disabled={approve.pending || requirement.status === "approved"}
            onClick={() =>
              approve.run().then((row) => {
                if (row) {
                  onChanged();
                  onClose();
                }
              })
            }
          >
            {requirement.status === "approved" ? "Approved" : "Approve"}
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
        {approve.error && <ErrorNote error={approve.error} />}

        <KeyValue
          items={[
            ["Status", <Badge key="s" value={requirement.status} />],
            [
              "Confidence",
              requirement.confidence === null
                ? "— (entered by hand)"
                : `${Math.round(requirement.confidence * 100)}%`,
            ],
            ["Risk score", requirement.risk_score ?? "—"],
            ["Source", requirement.source_reference || "—"],
            ["Approved by", requirement.approved_by || "—"],
            ["Approved at", formatDate(requirement.approved_at)],
          ]}
        />

        <Field label="Title">
          <input value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Description">
          <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Priority">
          <select value={priority} onChange={(e) => setPriority(e.target.value)}>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
        </Field>

        <Panel title={`Acceptance criteria (${requirement.acceptance_criteria.length})`}>
          {requirement.acceptance_criteria.length === 0 ? (
            <EmptyState
              title="No acceptance criteria"
              body="Approval is refused until there is at least one thing to verify."
            />
          ) : (
            <div className="steps">
              {requirement.acceptance_criteria.map((criterion, index) => (
                <div className="step" key={criterion.id ?? index}>
                  <span className="step-index">{index + 1}</span>
                  <div className="col" style={{ gap: 2 }}>
                    {criterion.text ? (
                      <span>{criterion.text}</span>
                    ) : (
                      <>
                        {criterion.given && (
                          <span className="small">
                            <strong>Given</strong> {criterion.given}
                          </span>
                        )}
                        {criterion.when && (
                          <span className="small">
                            <strong>When</strong> {criterion.when}
                          </span>
                        )}
                        {criterion.then && (
                          <span className="small">
                            <strong>Then</strong> {criterion.then}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                  {criterion.testable === false && <Badge value="review_required" />}
                </div>
              ))}
            </div>
          )}
        </Panel>

        {requirement.ambiguities.length > 0 && (
          <Panel title="Ambiguities">
            <div className="col" style={{ gap: 4 }}>
              {requirement.ambiguities.map((text, i) => (
                <Note key={i} tone="warn">
                  {text}
                </Note>
              ))}
            </div>
          </Panel>
        )}
        {requirement.conflicts.length > 0 && (
          <Panel title="Conflicts">
            <div className="col" style={{ gap: 4 }}>
              {requirement.conflicts.map((text, i) => (
                <Note key={i} tone="err">
                  {text}
                </Note>
              ))}
            </div>
          </Panel>
        )}
      </div>
    </Drawer>
  );
}
