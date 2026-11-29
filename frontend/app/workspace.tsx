"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { readFixtureBoard, readHealth } from "@/lib/client";
import { shortRef, type FixtureBoard, type FixtureProject, type FixtureTask, type Snapshot, type Stage } from "@/lib/workspace";

const stages: { id: Stage; label: string }[] = [
  { id: "identify", label: "Identify" },
  { id: "build", label: "Build" },
  { id: "test", label: "Test" },
  { id: "optimize", label: "Optimize" },
  { id: "done", label: "Done" },
];

function boardPath(projectId: string): string {
  return `/projects/${projectId}/board`;
}

export function Workspace({ projects, selected }: {
  projects: FixtureProject[];
  selected?: FixtureProject;
}) {
  const router = useRouter();
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [health, setHealth] = useState<"checking" | "connected" | "unavailable">("checking");
  const [healthCheck, setHealthCheck] = useState(0);

  useEffect(() => {
    const stored = localStorage.getItem("graphsync-theme");
    const preferred = stored === "dark" ||
      (stored !== "light" && matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light";
    setTheme(preferred);
    document.documentElement.dataset.theme = preferred;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    readHealth(controller.signal)
      .then(() => setHealth("connected"))
      .catch(() => {
        if (!controller.signal.aborted) setHealth("unavailable");
      });
    return () => controller.abort();
  }, [healthCheck]);

  function toggleTheme() {
    const next = theme === "light" ? "dark" : "light";
    setTheme(next);
    localStorage.setItem("graphsync-theme", next);
    document.documentElement.dataset.theme = next;
  }

  return (
    <div className="workspace">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="topbar">
        <Link href="/projects" className="brand"><span className="brand-mark" aria-hidden="true" />GraphSync</Link>
        <div className="top-actions">
          {projects.length > 0 && <span className="mode-tag"><span aria-hidden="true" />Fixture mode</span>}
          <button type="button" className="theme-toggle" onClick={toggleTheme}
            aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}>
            <span aria-hidden="true">{theme === "light" ? "☾" : "☀"}</span>
          </button>
        </div>
      </header>

      <div className="workspace-grid">
        <aside className="sidebar" aria-label="Workspace navigation">
          <nav aria-label="Main">
            <span className="nav-heading">Workspace</span>
            <Link href="/projects" aria-current={selected ? undefined : "page"}>
              <span className="nav-icon projects-icon" aria-hidden="true" />Projects
            </Link>
            {selected && <Link href={boardPath(selected.project.id)} aria-current="page">
              <span className="nav-icon board-icon" aria-hidden="true" />Task board
            </Link>}
          </nav>
          <div className="connection" role="status">
            <span className="status-dot" data-health={health} aria-hidden="true" />
            <div>
              <strong>{health === "connected" ? "API connected" : health === "checking" ? "Checking API" : "API unavailable"}</strong>
              <span>{health === "connected" ? "GraphSync API v1" : "Local backend"}</span>
            </div>
            {health === "unavailable" && <button type="button" onClick={() => {
              setHealth("checking");
              setHealthCheck(healthCheck + 1);
            }}>Retry</button>}
          </div>
        </aside>

        <main id="main" tabIndex={-1}>
          {selected ? <Board key={selected.project.id} selected={selected} projects={projects}
            onProjectChange={(id) => router.push(boardPath(id))} /> : <Projects projects={projects} />}
        </main>
      </div>
    </div>
  );
}

function Projects({ projects }: { projects: FixtureProject[] }) {
  return (
    <>
      <header className="page-heading">
        <h1>Projects</h1>
        <p>Open a project to see its task board.</p>
      </header>
      {projects.length ? <section className="project-list" aria-label="Available projects">
        {projects.map(({ project, name, initials }) => (
          <Link className="project-card" key={project.id} href={boardPath(project.id)}>
            <span className="project-avatar" aria-hidden="true">{initials}</span>
            <div>
              <h2>{name}</h2>
              <p>{project.goal}</p>
            </div>
            <span className="project-arrow" aria-hidden="true">→</span>
          </Link>
        ))}
      </section> : <div className="empty-panel"><h2>Project service unavailable</h2>
        <p>Project management is pending. The local backend connection is shown in the sidebar.</p>
      </div>}
    </>
  );
}

function Board({ selected, projects, onProjectChange }: {
  selected: FixtureProject;
  projects: FixtureProject[];
  onProjectChange: (id: string) => void;
}) {
  const [snapshotId, setSnapshotId] = useState(() => selected.snapshots
    .find((snapshot) => snapshot.ref === selected.project.integration_ref)?.id ?? selected.snapshots[0].id);
  const snapshot = selected.snapshots.find(({ id }) => id === snapshotId) ?? selected.snapshots[0];
  const isIntegration = snapshot.ref === selected.project.integration_ref;
  return (
    <>
      <header className="page-heading board-heading">
        <div>
          <p className="breadcrumb"><Link href="/projects">Projects</Link><span aria-hidden="true">/</span>{selected.name}</p>
          <h1>Task board</h1>
          <p>Track tasks for the selected branch and revision.</p>
        </div>
        <span className="project-context"><span className="project-avatar" aria-hidden="true">{selected.initials}</span>{selected.name}</span>
      </header>

      <div className="scopebar">
        <label>Project
          <select value={selected.project.id} onChange={(event) => onProjectChange(event.target.value)}>
            {projects.map(({ project, name }) => <option key={project.id} value={project.id}>{name}</option>)}
          </select>
        </label>
        <label>Branch snapshot
          <select value={snapshot.id} onChange={(event) => setSnapshotId(event.target.value)}>
            {selected.snapshots.map((entry) => (
              <option key={entry.id} value={entry.id}>{shortRef(entry.ref)} · {entry.commit_sha.slice(0, 7)}</option>
            ))}
          </select>
        </label>
        <div className="snapshot-context" aria-label="Snapshot details">
          <span className="ref-label">{isIntegration ? "Integration" : "Branch-local"}</span>
          <code title={snapshot.commit_sha}>{snapshot.commit_sha.slice(0, 7)}</code>
          {snapshot.overlay_hash && <span className="overlay-tag">Dirty overlay</span>}
        </div>
      </div>

      <SnapshotBoard key={snapshot.id} snapshot={snapshot} />
    </>
  );
}

function SnapshotBoard({ snapshot }: { snapshot: Snapshot }) {
  const [result, setResult] = useState<{ board: FixtureBoard } | { error: string }>();
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<string>();

  useEffect(() => {
    const controller = new AbortController();
    readFixtureBoard(snapshot, controller.signal)
      .then((board) => {
        if (!controller.signal.aborted) setResult({ board });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setResult({ error: error.message });
      });
    return () => controller.abort();
  }, [snapshot, retry]);

  if (!result) return <div className="empty-panel" role="status"><h2>Loading snapshot</h2></div>;
  if ("error" in result) return (
    <div className="empty-panel failure">
      <div role="alert"><h2>Board unavailable</h2><p>{result.error}</p></div>
      <button type="button" onClick={() => {
        setResult(undefined);
        setRetry(retry + 1);
      }}>Retry board</button>
    </div>
  );

  const { tasks } = result.board;
  const current = tasks.find(({ key }) => key === selected);
  return (
    <>
      <div className="board-meta">
        <span role="status">{tasks.length} {tasks.length === 1 ? "task" : "tasks"}</span>
        <span>Index <strong>{snapshot.state}</strong></span>
      </div>
      <section className="board-scroll" aria-label="Task stages" tabIndex={0}>
        <div className="columns">
          {stages.map(({ id, label }) => {
            const items = tasks.filter(({ task }) => task.stage === id);
            return <section key={id} className="column" aria-label={label}>
              <div className="column-heading"><span data-stage={id} aria-hidden="true" /><h2>{label}</h2><span>{items.length}</span></div>
              {items.length ? items.map((item) => (
                <TaskCard key={item.key} item={item} selected={selected === item.key} onSelect={() => setSelected(item.key)} />
              )) : <p className="column-empty">No tasks</p>}
            </section>;
          })}
        </div>
      </section>
      {current && <TaskInspector item={current} snapshot={snapshot} />}
    </>
  );
}

function TaskCard({ item, selected, onSelect }: { item: FixtureTask; selected: boolean; onSelect: () => void }) {
  const { key, task } = item;
  return (
    <button type="button" className="task-card" aria-pressed={selected} onClick={onSelect}>
      <span className="task-key">{key}<span aria-hidden="true">↗</span></span>
      <strong>{task.title}</strong>
      <span className="task-state" data-state={task.execution_state}><span aria-hidden="true" />{task.execution_state}</span>
    </button>
  );
}

function TaskInspector({ item, snapshot }: { item: FixtureTask; snapshot: Snapshot }) {
  const { key, task } = item;
  return <section className="task-inspector" aria-label="Task details">
    <header>
      <div><span className="task-key">{key}</span><h2>{task.title}</h2></div>
      <code title={snapshot.commit_sha}>{shortRef(snapshot.ref)} @ {snapshot.commit_sha.slice(0, 7)}</code>
    </header>
    <dl>
      <div><dt>Acceptance</dt><dd>{task.acceptance.join(" ")}</dd></div>
      <div><dt>Execution</dt><dd>{task.execution_state}</dd></div>
      <div><dt>Integration</dt><dd>{task.integration_state}</dd></div>
      {task.owner_id && <div><dt>Owner</dt><dd>{task.owner_id}</dd></div>}
      {task.blocker && <div><dt>Blocker</dt><dd>{task.blocker}</dd></div>}
    </dl>
  </section>;
}
