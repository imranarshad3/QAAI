import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useProjects } from "../project";
import { EmptyState, Panel, Skeleton } from "./ui";

/** Project-scoped screens are useless without a project; say so once, here. */
export function ProjectGate({ children }: { children: (projectId: string) => ReactNode }) {
  const { projectId, loading } = useProjects();
  if (loading && !projectId) return <Skeleton />;
  if (!projectId) {
    return (
      <Panel>
        <EmptyState
          title="No project yet"
          body="Create a project first. Requirements, test cases, runs and findings all live inside one."
          action={
            <Link className="btn btn-primary" to="/projects">
              Go to Projects
            </Link>
          }
        />
      </Panel>
    );
  }
  return <>{children(projectId)}</>;
}
