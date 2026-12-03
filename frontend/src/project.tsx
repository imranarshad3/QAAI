/** Selected project, shared by every project-scoped screen.
 *  Kept in one place so a page never has to guess which project it is in. */

import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";
import { api } from "./lib/api";
import { useAsync, useLocalStorage } from "./lib/hooks";
import type { Project } from "./lib/types";

interface ProjectContextValue {
  projects: Project[];
  project: Project | undefined;
  projectId: string;
  setProjectId: (id: string) => void;
  loading: boolean;
  error: Error | undefined;
  reload: () => void;
}

const Ctx = createContext<ProjectContextValue | null>(null);

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [projectId, setProjectId] = useLocalStorage("verity.project", "");
  const state = useAsync((signal) => api.get<Project[]>("/projects", undefined, signal), []);
  const projects = state.data ?? [];

  useEffect(() => {
    if (projects.length === 0) return;
    const known = projects.some((p) => p.id === projectId);
    if (!known) setProjectId(projects[0]!.id);
  }, [projects, projectId, setProjectId]);

  const value = useMemo<ProjectContextValue>(
    () => ({
      projects,
      project: projects.find((p) => p.id === projectId),
      projectId: projects.some((p) => p.id === projectId) ? projectId : (projects[0]?.id ?? ""),
      setProjectId,
      loading: state.loading,
      error: state.error,
      reload: state.reload,
    }),
    [projects, projectId, setProjectId, state.loading, state.error, state.reload],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useProjects(): ProjectContextValue {
  const value = useContext(Ctx);
  if (!value) throw new Error("useProjects must be used inside ProjectProvider");
  return value;
}
