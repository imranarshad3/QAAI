import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAction, useAsync } from "../lib/hooks";
import type { Project } from "../lib/types";
import { useProjects } from "../project";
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
} from "../components/ui";

interface Counts {
  requirements: number;
  test_cases: number;
  runs: number;
  findings: number;
}

export function Projects() {
  const { projects, projectId, setProjectId, reload, loading } = useProjects();
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<Project | null>(null);

  return (
    <>
      <div className="row-wrap">
        <p className="muted" style={{ margin: 0, maxWidth: "60ch" }}>
          A project holds its own requirements, test cases, runs and findings. Nothing crosses
          between projects.
        </p>
        <div className="spacer" />
        <button className="btn-primary" onClick={() => setCreating(true)}>
          New project
        </button>
      </div>

      <Panel flush>
        {loading && projects.length === 0 ? (
          <div className="panel-body">
            <EmptyState title="Loading projects" body="Reading the local database." />
          </div>
        ) : projects.length === 0 ? (
          <div className="panel-body">
            <EmptyState
              title="No projects yet"
              body="Create one to start importing requirements and running tests."
              action={
                <button className="btn-primary" onClick={() => setCreating(true)}>
                  New project
                </button>
              }
            />
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {projects.map((project) => (
                  <tr key={project.id}>
                    <td>
                      <button className="btn-ghost btn-sm" onClick={() => setOpen(project)}>
                        {project.name}
                      </button>
                      {project.id === projectId && (
                        <span className="small muted"> · selected</span>
                      )}
                    </td>
                    <td>
                      <Badge value={project.status} />
                    </td>
                    <td className="small muted">{formatDate(project.created_at)}</td>
                    <td>
                      <button
                        className="btn-sm"
                        disabled={project.id === projectId}
                        onClick={() => setProjectId(project.id)}
                      >
                        Select
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {creating && (
        <CreateProject
          onClose={() => setCreating(false)}
          onCreated={(project) => {
            setCreating(false);
            reload();
            setProjectId(project.id);
          }}
        />
      )}
      {open && (
        <ProjectDetail
          project={open}
          onClose={() => setOpen(null)}
          onChanged={() => {
            reload();
            setOpen(null);
          }}
        />
      )}
    </>
  );
}

function CreateProject({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (project: Project) => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useAction((body: { name: string; description: string }) =>
    api.post<Project>("/projects", body),
  );
  const fields = create.error instanceof ApiError ? create.error.fieldErrors : {};

  const submit = async () => {
    const project = await create.run({ name, description });
    if (project) onCreated(project);
  };

  return (
    <Modal
      title="New project"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <div className="spacer" />
          <button className="btn-primary" disabled={create.pending || !name.trim()} onClick={submit}>
            {create.pending ? "Creating…" : "Create project"}
          </button>
        </>
      }
    >
      <div className="col">
        {create.error && !Object.keys(fields).length && <ErrorNote error={create.error} />}
        <Field label="Name" error={fields["name"]}>
          <input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        <Field
          label="Description"
          hint="Optional. What this project covers and who owns it."
          error={fields["description"]}
        >
          <textarea
            rows={3}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
      </div>
    </Modal>
  );
}

function ProjectDetail({
  project,
  onClose,
  onChanged,
}: {
  project: Project;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const [status, setStatus] = useState(project.status);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const counts = useAsync(
    async (signal) => {
      const [requirements, cases, runs, findings] = await Promise.all([
        api.get<unknown[]>(`/projects/${project.id}/requirements`, undefined, signal),
        api.get<unknown[]>(`/projects/${project.id}/test-cases`, undefined, signal),
        api.get<unknown[]>(`/projects/${project.id}/runs`, undefined, signal),
        api.get<unknown[]>(`/projects/${project.id}/findings`, undefined, signal),
      ]);
      return {
        requirements: requirements.length,
        test_cases: cases.length,
        runs: runs.length,
        findings: findings.length,
      } satisfies Counts;
    },
    [project.id],
  );

  const save = useAction(() =>
    api.patch<Project>(`/projects/${project.id}`, { name, description, status }),
  );
  const remove = useAction(() => api.del<unknown>(`/projects/${project.id}`));

  return (
    <Drawer
      title={project.name}
      subtitle={`Created ${formatDate(project.created_at)}`}
      onClose={onClose}
      footer={
        <>
          <button
            className="btn-danger btn-sm"
            onClick={() => setConfirmDelete(true)}
            disabled={remove.pending}
          >
            Delete project
          </button>
          <div className="spacer" />
          <button className="btn-primary" disabled={save.pending} onClick={() => save.run().then(onChanged)}>
            {save.pending ? "Saving…" : "Save changes"}
          </button>
        </>
      }
    >
      <div className="col">
        {save.error && <ErrorNote error={save.error} />}
        {remove.error && <ErrorNote error={remove.error} />}
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Description">
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Status" hint="Archiving hides the project from the default list.">
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="active">Active</option>
            <option value="paused">Paused</option>
            <option value="archived">Archived</option>
          </select>
        </Field>

        <Panel title="Contents">
          <Loadable state={counts}>
            {(data) => (
              <KeyValue
                items={[
                  ["Requirements", data.requirements],
                  ["Test cases", data.test_cases],
                  ["Runs", data.runs],
                  ["Findings", data.findings],
                ]}
              />
            )}
          </Loadable>
        </Panel>
      </div>

      {confirmDelete && (
        <Modal
          title="Delete this project?"
          onClose={() => setConfirmDelete(false)}
          footer={
            <>
              <button onClick={() => setConfirmDelete(false)}>Keep it</button>
              <div className="spacer" />
              <button
                className="btn-danger"
                disabled={remove.pending}
                onClick={() => remove.run().then(onChanged)}
              >
                {remove.pending ? "Deleting…" : "Delete permanently"}
              </button>
            </>
          }
        >
          <Note tone="err">
            This removes the project and everything inside it: requirements, test cases, runs,
            results, findings and stored evidence. It cannot be undone.
          </Note>
        </Modal>
      )}
    </Drawer>
  );
}
