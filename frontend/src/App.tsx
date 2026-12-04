import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { ProjectProvider, useProjects } from "./project";
import { useLocalStorage } from "./lib/hooks";
import { Overview } from "./pages/Overview";
import { Projects } from "./pages/Projects";
import { Requirements } from "./pages/Requirements";
import { TestCases } from "./pages/TestCases";
import { TestRuns } from "./pages/TestRuns";
import { Findings } from "./pages/Findings";
import { Reports } from "./pages/Reports";
import { Providers } from "./pages/Providers";
import { Environments } from "./pages/Environments";
import { Seo } from "./pages/Seo";
import { Funnel } from "./pages/Funnel";
import { Settings } from "./pages/Settings";
import { useEffect } from "react";
import { ErrorNote } from "./components/ui";

const NAV = [
  { to: "/", label: "Overview", scoped: false },
  { to: "/projects", label: "Projects", scoped: false },
  { to: "/requirements", label: "Requirements", scoped: true },
  { to: "/test-cases", label: "Test Cases", scoped: true },
  { to: "/runs", label: "Test Runs", scoped: true },
  { to: "/findings", label: "Findings", scoped: true },
  { to: "/seo", label: "SEO", scoped: true },
  { to: "/funnel", label: "Funnel", scoped: true },
  { to: "/reports", label: "Reports", scoped: true },
  { to: "/providers", label: "AI Providers", scoped: false },
  { to: "/environments", label: "Environments", scoped: true },
  { to: "/settings", label: "Settings", scoped: false },
] as const;

function Sidebar() {
  return (
    <nav className="sidebar" aria-label="Main">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          V
        </span>
        <span className="col" style={{ gap: 0 }}>
          <span className="brand-name">Verity QA</span>
          <span className="brand-sub">Local workspace</span>
        </span>
      </div>
      <div className="nav">
        <span className="nav-label">Workspace</span>
        {NAV.filter((item) => !item.scoped).slice(0, 2).map((item) => (
          <NavLink key={item.to} to={item.to} end={item.to === "/"}>
            <span>{item.label}</span>
            <span className="nav-dot" />
          </NavLink>
        ))}
        <span className="nav-label">Project</span>
        {NAV.filter((item) => item.scoped).map((item) => (
          <NavLink key={item.to} to={item.to}>
            <span>{item.label}</span>
            <span className="nav-dot" />
          </NavLink>
        ))}
        <span className="nav-label">Configuration</span>
        {NAV.filter((item) => !item.scoped).slice(2).map((item) => (
          <NavLink key={item.to} to={item.to}>
            <span>{item.label}</span>
            <span className="nav-dot" />
          </NavLink>
        ))}
      </div>
      <div className="sidebar-foot">
        Local-first build. No authentication: do not expose this server beyond your machine.
      </div>
    </nav>
  );
}

function TopBar() {
  const { projects, projectId, setProjectId } = useProjects();
  const { pathname } = useLocation();
  const current = NAV.find((item) => (item.to === "/" ? pathname === "/" : pathname.startsWith(item.to)));
  const scoped = current?.scoped ?? false;

  return (
    <header className="topbar">
      <div className="topbar-title">
        <h1>{current?.label ?? "Verity QA"}</h1>
        {scoped && <small>Project-scoped view</small>}
      </div>
      <div className="topbar-actions">
        <label className="small muted" htmlFor="project-select">
          Project
        </label>
        <select
          id="project-select"
          value={projectId}
          onChange={(e) => setProjectId(e.target.value)}
          style={{ width: 220 }}
          disabled={projects.length === 0}
        >
          {projects.length === 0 && <option value="">No projects yet</option>}
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <ThemeToggle />
      </div>
    </header>
  );
}

function ThemeToggle() {
  const [theme, setTheme] = useLocalStorage("verity.theme", "light");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  return (
    <button
      className="btn-ghost btn-sm"
      onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
      aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
    >
      {theme === "dark" ? "Light" : "Dark"}
    </button>
  );
}

/** Without this, an unreachable API looks like an empty workspace. */
function ConnectionBanner() {
  const { error, reload } = useProjects();
  if (!error) return null;
  return <ErrorNote error={error} onRetry={reload} />;
}

export function App() {
  return (
    <ProjectProvider>
      <div className="shell">
        <Sidebar />
        <div className="main">
          <TopBar />
          <main className="content">
            <div className="content-narrow col" style={{ gap: 16 }}>
              <ConnectionBanner />
              <Routes>
                <Route path="/" element={<Overview />} />
                <Route path="/projects" element={<Projects />} />
                <Route path="/requirements" element={<Requirements />} />
                <Route path="/test-cases" element={<TestCases />} />
                <Route path="/runs" element={<TestRuns />} />
                <Route path="/runs/:runId" element={<TestRuns />} />
                <Route path="/findings" element={<Findings />} />
                <Route path="/seo" element={<Seo />} />
                <Route path="/funnel" element={<Funnel />} />
                <Route path="/reports" element={<Reports />} />
                <Route path="/providers" element={<Providers />} />
                <Route path="/environments" element={<Environments />} />
                <Route path="/settings" element={<Settings />} />
                <Route
                  path="*"
                  element={<p className="muted">That page does not exist.</p>}
                />
              </Routes>
            </div>
          </main>
        </div>
      </div>
    </ProjectProvider>
  );
}
