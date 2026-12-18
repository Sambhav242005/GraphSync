"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  applyTaskAction, harnessCommand, cloneProject, openBoardEvents, parseBoardSnapshot, plansFor, readBoard, readBranches, readHealth, readProjects,
  registerProject, WorkspaceError,
} from "@/lib/client";
import {
  projectIdPattern, shortRef, type BoardTask, type FixtureProject, type Project, type Snapshot, type Stage,
  type Task, type TaskAction, type WorkspaceEvent, type WorkspaceMode, type WorkspaceProject,
} from "@/lib/workspace";
import { WorkerQueue } from "./worker-queue";
import { PlanWorkbench } from "./plans";
import { BoardChat, RoutingInfo } from "./board-chat";
import { Graph } from "./graph";
import { Studio } from "./studio";
import { type StudioView, studioPages } from "@/lib/studio-pages";
import { Skills } from "./skills";
import { Permissions } from "./permissions";
import { EvidenceWorkspace, evidencePages, type EvidencePage } from "./evidence-workspace";
import { Settings } from "./settings";
import { Chat } from "./chat";
import { Living } from "./living";
import { SqlPanel } from "./sql";
import { Capabilities } from "./capabilities";

const stages: { id: Stage; label: string }[] = [
  { id: "identify", label: "Identify" },
  { id: "build", label: "Build" },
  { id: "test", label: "Test" },
  { id: "optimize", label: "Optimize" },
  { id: "done", label: "Done" },
];

function boardPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/board`;
}

function graphPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/graph`;
}

function skillsPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/skills`;
}

function describeProject(project: Project): WorkspaceProject {
  const segments = project.repo_root.split(/[\\/]/).filter(Boolean);
  const directory = segments.at(-1) ?? project.repo_root;
  const clone = segments.at(-2) === "clones" ? /^([a-z0-9-]+?)--(.+)--[a-f0-9]{20}$/.exec(directory) : null;
  const name = clone ? `${clone[1]}/${clone[2]}` : directory;
  const parts = name.split(/[-_\s]+/).filter(Boolean);
  const initials = (parts.length >= 2 ? parts[0][0] + parts[1][0] : name.slice(0, 2)).toUpperCase();
  return { project, name, initials, snapshots: [] };
}

type ProjectResult = { projects: WorkspaceProject[]; selected?: WorkspaceProject } | { error: string };
type SnapshotSelection = Pick<Snapshot, "id" | "ref">;

export function Workspace({ fixtures, projectId, view = "board", initialRef }: {
  fixtures?: FixtureProject[];
  projectId?: string;
  view?: "board" | "plans" | "graph" | "skills" | "settings" | "chat" | "living" | "sql" | "capabilities" | "permissions" | EvidencePage | StudioView;
  initialRef?: string;
}) {
  const router = useRouter();
  const mode: WorkspaceMode = fixtures ? "fixture" : "live";
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [health, setHealth] = useState<"checking" | "connected" | "unavailable">("checking");
  const [healthCheck, setHealthCheck] = useState(0);
  const [projectResult, setProjectResult] = useState<ProjectResult>();
  const [projectCheck, setProjectCheck] = useState(0);
  const [scope, setScope] = useState<SnapshotSelection | undefined>(initialRef ? { id: "", ref: initialRef } : undefined);
  const planApi = useMemo(() => projectId && view === "plans" ? plansFor(projectId) : undefined, [projectId, view]);

  useEffect(() => {
    if (fixtures) return;
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([readProjects(signal), projectId ? readBranches(projectId, signal) : undefined])
      .then(([projects, branches]) => {
        if (signal.aborted) return;
        if (branches && branches.project.id !== projectId) {
          throw new WorkspaceError(409, "The response did not match the requested project.");
        }
        const selected = branches && {
          ...describeProject(branches.project),
          snapshots: branches.snapshots.filter((snapshot) => snapshot.project_id === projectId &&
            branches.branches.some(({ ref, commit_sha }) => ref === snapshot.ref && commit_sha === snapshot.commit_sha)),
          checkoutDirty: branches.human_checkout_dirty,
        };
        if (selected) {
          try {
            const params = new URLSearchParams(window.location.search);
            const linked = params.get("branch") ?? params.get("ref");
            const key = "graphsync-branch-" + selected.project.id;
            const ref = linked ?? sessionStorage.getItem(key);
            const match = selected.snapshots.find(item => item.ref === ref);
            if (match) {
              setScope({ id: match.id, ref: match.ref });
              if (linked) {
                sessionStorage.setItem(key, match.ref);
                const url = new URL(window.location.href);
                url.searchParams.delete("branch");
                url.searchParams.delete("ref");
                window.history.replaceState(window.history.state, "", url);
              }
            }
          } catch { /* Storage may be disabled. The live selector remains available. */ }
        }
        setProjectResult({ projects: projects.map(describeProject), selected });
      })
      .catch((error: Error) => {
        if (!signal.aborted) setProjectResult({ error: error.message });
      });
    return () => controller.abort();
  }, [fixtures, projectId, projectCheck]);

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
      .then(() => {
        if (!controller.signal.aborted) setHealth("connected");
      })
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

  const refreshProjects = useCallback(() => {
    setProjectResult(undefined);
    setProjectCheck((check) => check + 1);
  }, []);

  const result = fixtures ? {
    projects: fixtures,
    selected: fixtures.find(({ project }) => project.id === projectId),
  } : projectResult;

  return (
    <div className="workspace">
      <a className="skip-link" href="#main">Skip to content</a>
      <header className="topbar">
        <Link href="/projects" className="brand"><span className="brand-mark" aria-hidden="true" />GraphSync</Link>
        <div className="top-actions">
          {fixtures && <span className="mode-tag"><span aria-hidden="true" />Fixture mode</span>}
          <button type="button" className="theme-toggle" onClick={toggleTheme}
            aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}>
            <span aria-hidden="true">{theme === "light" ? "☾" : "☀"}</span>
          </button>
        </div>
      </header>

      <div className="workspace-grid">
        <aside className="sidebar" aria-label="Workspace navigation">
          {projectId && mode === "live" && <select className="section-picker" aria-label="Workspace view"
            value={view} onChange={event => router.push(event.target.value === "projects" ? "/projects" :
              "/projects/" + encodeURIComponent(projectId) + "/" + event.target.value)}>
            <option value="projects">Projects</option>
            <option value="board">Task board</option>
            <option value="plans">Plans</option>
            {Object.entries(evidencePages).map(([id, page]) => <option key={id} value={id}>{page.label}</option>)}
            <option value="graph">Knowledge graph</option>
            <option value="skills">Project skills</option>
            <option value="permissions">Permissions</option>
            <option value="living">Living architecture</option>
            <option value="sql">Read-only SQL</option>
            {Object.entries(studioPages).map(([id, page]) => <option key={id} value={id}>{page.title}</option>)}
            <option value="chat">Project chat</option>
            <option value="settings">Settings</option>
            <option value="capabilities">Capabilities</option>
          </select>}
          <nav aria-label="Main">
            <span className="nav-heading">Workspace</span>
            <Link href="/projects" aria-current={projectId ? undefined : "page"}>
              <span className="nav-icon projects-icon" aria-hidden="true" />Projects
            </Link>
            {projectId && <Link href={boardPath(projectId)} aria-current={view === "board" ? "page" : undefined}>
              <span className="nav-icon board-icon" aria-hidden="true" />Task board
            </Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/plans`}
              aria-current={view === "plans" ? "page" : undefined}>Plans</Link>}
            {projectId && mode === "live" && Object.entries(evidencePages).map(([id, page]) =>
              <Link key={id} href={"/projects/" + encodeURIComponent(projectId) + "/" + id}
                aria-current={view === id ? "page" : undefined}>{page.label}</Link>)}
            {projectId && mode === "live" && <Link href={graphPath(projectId)}
              aria-current={view === "graph" ? "page" : undefined}>Knowledge graph</Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/living`}
              aria-current={view === "living" ? "page" : undefined}>Living architecture</Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/sql`}
              aria-current={view === "sql" ? "page" : undefined}>Read-only SQL</Link>}
            {projectId && mode === "live" && Object.entries(studioPages).map(([slug, page]) =>
              <Link key={slug} href={`/projects/${projectId}/${slug}${scope?.ref ? `?ref=${encodeURIComponent(scope.ref)}` : ""}`}
                aria-current={view === slug ? "page" : undefined}>{page.title}</Link>)}
            {projectId && mode === "live" && <Link href={skillsPath(projectId)}
              aria-current={view === "skills" ? "page" : undefined}>Project skills</Link>}
            {projectId && mode === "live" && <Link href={"/projects/" + encodeURIComponent(projectId) + "/permissions"}
              aria-current={view === "permissions" ? "page" : undefined}>Permissions</Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/chat`}
              aria-current={view === "chat" ? "page" : undefined}>Project chat</Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/settings`}
              aria-current={view === "settings" ? "page" : undefined}>Settings</Link>}
            {projectId && mode === "live" && <Link href={`/projects/${encodeURIComponent(projectId)}/capabilities`}
              aria-current={view === "capabilities" ? "page" : undefined}>Capabilities</Link>}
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
          {!result ? <div className="empty-panel" role="status"><h2>Loading projects</h2></div> :
            "error" in result ? <Failure title="Projects unavailable" message={result.error} onRetry={refreshProjects} /> :
            result.selected && planApi && projectId ? <PlanWorkbench key={projectId} project={result.selected}
              api={planApi} onStarted={() => router.push(boardPath(projectId))} /> :
            result.selected ? <Board key={result.selected.project.id} selected={result.selected} projects={result.projects}
              mode={mode} scope={scope} view={view === "plans" ? "board" : view}
              onScopeChange={next => {
                const url = new URL(window.location.href);
                for (const key of ["task", "attempt", "candidate", "branch", "ref"]) url.searchParams.delete(key);
                window.history.replaceState(window.history.state, "", url);
                setScope(next);
                try { sessionStorage.setItem("graphsync-branch-" + result.selected!.project.id, next.ref); }
                catch { /* Selection falls back to the current page. */ }
              }} onRefresh={refreshProjects}
              onProjectChange={(id) => router.push("/projects/" + encodeURIComponent(id) + "/" + view)} /> :
              <Projects projects={result.projects} mode={mode} onRegistered={(id) => router.push(boardPath(id))} />}
        </main>
      </div>
    </div>
  );
}

function Projects({ projects, mode, onRegistered }: {
  projects: WorkspaceProject[];
  mode: WorkspaceMode;
  onRegistered: (id: string) => void;
}) {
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
      </section> : <div className="empty-panel"><h2>No projects</h2>
        <p>Import a public GitHub repository or open an existing local checkout.</p>
      </div>}
      {mode === "live" && <section className="project-setup" aria-label="Add a project">
        <RegisterProject source="github" onRegistered={onRegistered} />
        <RegisterProject source="local" onRegistered={onRegistered} />
      </section>}
    </>
  );
}

function githubRepositoryUrl(value: string): string {
  if (/^[a-z0-9-]+\/[a-z0-9_.-]+$/i.test(value)) return `https://github.com/${value}`;
  if (/^https:\/\/github\.com\/[a-z0-9-]+\/[a-z0-9_.-]+\/?$/i.test(value)) return value;
  throw new Error("Enter an owner/repository pair or a public https://github.com repository URL.");
}

function RegisterProject({ source, onRegistered }: {
  source: "github" | "local";
  onRegistered: (id: string) => void;
}) {
  const github = source === "github";
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = new FormData(event.currentTarget);
    const repository = String(fields.get("repository") ?? "").trim();
    const managed_integration = fields.has("managed_integration");
    const integration_ref = String(fields.get("integration_ref") ?? "").trim();
    const goal = String(fields.get("goal") ?? "").trim();
    setPending(true);
    setError("");
    try {
      const project = github ? await cloneProject({
        github_url: githubRepositoryUrl(repository), integration_ref: integration_ref || null, goal, managed_integration,
      }) : await registerProject({ repo_root: repository, integration_ref, goal, managed_integration });
      onRegistered(project.id);
    } catch (reason) {
      setError((reason as Error).message);
      setPending(false);
    }
  }

  return <details className="registration empty-panel">
    <summary>{github ? "Import from GitHub" : "Register project"}</summary>
    <p>{github ? "Clone a public repository into a GraphSync-managed checkout." : "Use an existing local checkout."}</p>
    <form onSubmit={submit}>
      <fieldset className="registration-form" disabled={pending}>
        <label>
          {github ? "GitHub repository" : "Repository path"}
          <input name="repository" required autoComplete="off" spellCheck={false}
            maxLength={github ? 512 : undefined} placeholder={github ? "owner/repository" : undefined} />
        </label>
        <label>
          Integration ref
          <input name="integration_ref" required={!github} defaultValue={github ? "" : "refs/heads/main"}
            autoComplete="off" spellCheck={false} placeholder={github ? "Use the default branch" : undefined}
            aria-describedby={github ? "github-integration-ref-help" : undefined} />
        </label>
        {github && <p id="github-integration-ref-help" className="registration-hint">
          Leave blank for the default branch, or enter a full ref such as <code>refs/heads/main</code>.
        </p>}
        <label className="managed-integration">
          <input type="checkbox" name="managed_integration" />
          Create a dedicated local integration branch
        </label>
        <p className="registration-hint">Start from the selected revision. Approve merges on the board without changing the original branch.</p>
        <label>Project goal<textarea name="goal" required maxLength={4000} rows={3} /></label>
        <button type="submit">{github ? "Import repository" : "Register repository"}</button>
      </fieldset>
      {error && <p className="inline-error" role="alert">{error}</p>}
      {pending && <p role="status">{github ? "Cloning repository…" : "Registering repository…"}</p>}
    </form>
  </details>;
}

function Failure({ title, message, onRetry, retryLabel = "Retry" }: {
  title: string;
  message: string;
  onRetry: () => void;
  retryLabel?: string;
}) {
  return <div className="empty-panel failure">
    <div role="alert"><h2>{title}</h2><p>{message}</p></div>
    <button type="button" onClick={onRetry}>{retryLabel}</button>
  </div>;
}

function Board({ selected, projects, mode, scope, view, onScopeChange, onRefresh, onProjectChange }: {
  selected: WorkspaceProject;
  projects: WorkspaceProject[];
  mode: WorkspaceMode;
  view: "board" | "graph" | "skills" | "settings" | "chat" | "living" | "sql" | "capabilities" | "permissions" | EvidencePage | StudioView;
  scope?: SnapshotSelection;
  onScopeChange: (scope: SnapshotSelection) => void;
  onRefresh: () => void;
  onProjectChange: (id: string) => void;
}) {
  const page = Object.hasOwn(evidencePages, view) ? view as EvidencePage : undefined;
  const permissions = view === "permissions";
  const studio = Object.hasOwn(studioPages, view) ? view as StudioView : undefined;
  const graph = view === "graph";
  const skills = view === "skills";
  const settings = view === "settings";
  const chat = view === "chat";
  const snapshot = selected.snapshots.find(({ id }) => id === scope?.id) ??
    selected.snapshots.find(({ ref }) => ref === (scope?.ref ?? selected.project.integration_ref)) ??
    selected.snapshots.find(({ ref }) => ref === selected.project.integration_ref) ?? selected.snapshots[0];
  const isIntegration = snapshot?.ref === selected.project.integration_ref;
  const integration = selected.snapshots.find(s => s.ref === selected.project.integration_ref && !s.overlay_hash);
  return (
    <>
      <header className="page-heading board-heading">
        <div>
          <p className="breadcrumb"><Link href="/projects">Projects</Link><span aria-hidden="true">/</span>{selected.name}</p>
          <h1>{page ? evidencePages[page].title : permissions ? "Permissions" : studio ? studioPages[studio].title : graph ? "Knowledge graph" : skills ? "Project skills" :
            chat ? "Project chat" : settings ? "Settings" : view === "living" ? "Living architecture" :
              view === "sql" ? "Read-only SQL" : view === "capabilities" ? "Capabilities and grants" : "Task board"}</h1>
          <p>{page ? evidencePages[page].description : permissions ? "Control Codex access and inspect activity on this revision." :
            studio ? studioPages[studio].description : graph ? "See how features connect to source files and tests for this revision." :
            skills ? "Review skill sources and choose the instructions available on this branch." :
              chat ? "Chat with an optional hosted model using tools scoped to this revision." :
                settings ? "Configure an optional OpenAI-compatible model. Your key stays on the server." :
                  view === "living" ? "Read the living architecture for this revision: system, feature and code evidence." :
                    view === "sql" ? "Query allowlisted, project-scoped read-only views." :
                      view === "capabilities" ? "Inspect the catalog, granted and exposed capabilities for one task." :
                        "Track tasks for the selected branch and revision."}</p>
        </div>
        <span className="project-context"><span className="project-avatar" aria-hidden="true">{selected.initials}</span>
          <span title={selected.name}>{selected.name}</span>
        </span>
      </header>

      <div className="scopebar">
        <label>Project
          <select value={selected.project.id} onChange={(event) => onProjectChange(event.target.value)}>
            {projects.map(({ project, name }) => <option key={project.id} value={project.id}>{name}</option>)}
          </select>
        </label>
        {snapshot && <label>Branch snapshot
          <select value={snapshot.id} onChange={(event) => {
            const next = selected.snapshots.find(({ id }) => id === event.target.value);
            if (next) onScopeChange({ id: next.id, ref: next.ref });
          }}>
            {selected.snapshots.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {shortRef(entry.ref)} · {entry.commit_sha.slice(0, 7)}{entry.overlay_hash ? " · overlay" : ""}
              </option>
            ))}
          </select>
        </label>}
        {snapshot && <div className="snapshot-context" aria-label="Snapshot details">
          <span className="ref-label">{isIntegration ? "Integration" : "Branch-local"}</span>
          <code title={snapshot.commit_sha}>{snapshot.commit_sha.slice(0, 7)}</code>
          {snapshot.overlay_hash && <span className="overlay-tag">Dirty overlay</span>}
        </div>}
        {mode === "live" && <button className="scope-refresh" type="button" onClick={onRefresh}>Refresh branches</button>}
      </div>

      {selected.checkoutDirty && <p className="checkout-note">The repository checkout has uncommitted changes.</p>}
      {settings ? <Settings /> : snapshot ? page ? <EvidenceWorkspace key={page + snapshot.id} page={page}
        snapshot={snapshot} snapshots={selected.snapshots} inspect={onScopeChange} /> : permissions ? <Permissions key={snapshot.id} snapshot={snapshot} /> :
        studio ? <Studio key={snapshot.id + studio} view={studio} snapshot={snapshot} onHeadChange={onRefresh} /> : graph ? <Graph key={snapshot.id} snapshot={snapshot} projectName={selected.name} /> :
        skills ? <Skills key={snapshot.id} snapshot={snapshot} /> :
          view === "living" ? <Living key={snapshot.id} snapshot={snapshot} /> :
            view === "sql" ? <SqlPanel key={snapshot.id} snapshot={snapshot} /> :
              view === "capabilities" ? <Capabilities key={snapshot.id} projectId={snapshot.project_id} snapshot={snapshot} /> :
                chat ? <Chat key={snapshot.id} snapshot={snapshot} /> :
            <SnapshotBoard key={snapshot.id} mode={mode} snapshot={snapshot} onReset={onRefresh}
              openIntegration={!isIntegration && integration ? () => onScopeChange(integration) : undefined} /> :
        <div className="empty-panel"><h2>No branch snapshots</h2>
          <p>Refresh branches after the repository has a commit on its integration ref.</p>
        </div>}
    </>
  );
}

const taskStates: Task["execution_state"][] = [
  "queued", "ready", "running", "blocked", "failed", "paused", "completed", "canceled",
];

type StreamState = "connecting" | "syncing" | "live" | "stale" | "unavailable";

function SnapshotBoard({ snapshot, mode, onReset, openIntegration }: {
  openIntegration?: () => void;
  snapshot: Snapshot;
  mode: WorkspaceMode;
  onReset: () => void;
}) {
  const [result, setResult] = useState<{ tasks: BoardTask[] } | { error: string }>();
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<string>();
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("task");
    if (mode === "live" && id && projectIdPattern.test(id)) setSelected(id);
  }, [mode, snapshot.id]);
  const [stateFilter, setStateFilter] = useState("");
  const [runFilter, setRunFilter] = useState("");
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const [readStale, setReadStale] = useState(false);
  const activeBoardRead = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLElement>(null);
  const positioned = useRef(false);

  useEffect(() => {
    const board = scroller.current;
    if (!board || positioned.current || !result || !("tasks" in result) || !result.tasks.length) return;
    positioned.current = true;
    if (result.tasks.every(({ task }) => task.stage === "done")) board.scrollLeft = board.scrollWidth;
  }, [result]);

  useEffect(() => {
    if (mode !== "live") return;
    const source = openBoardEvents(snapshot);
    let receivedSnapshot = false;
    let requestedFallback = false;

    source.onopen = () => setStreamState("syncing");
    source.onerror = () => {
      setStreamState(source.readyState === EventSource.CLOSED ? "unavailable" : "stale");
      if (!receivedSnapshot && !requestedFallback) {
        requestedFallback = true;
        setRetry((value) => value + 1);
      }
    };
    source.addEventListener("snapshot", ({ data }: MessageEvent<string>) => {
      try {
        const tasks = parseBoardSnapshot(data, snapshot);
        receivedSnapshot = true;
        activeBoardRead.current?.abort();
        setResult({ tasks });
        setReadStale(false);
        setStreamState("live");
      } catch {
        source.close();
        activeBoardRead.current?.abort();
        setResult({ error: "The live snapshot did not match the selected branch revision." });
        setStreamState("unavailable");
      }
    });
    source.addEventListener("change", ({ data }: MessageEvent<string>) => {
      let event: WorkspaceEvent;
      try {
        event = JSON.parse(data) as WorkspaceEvent;
      } catch {
        onReset();
        return;
      }
      if (event?.project_id !== snapshot.project_id || event.ref !== snapshot.ref ||
          (event.snapshot_id !== null && event.snapshot_id !== snapshot.id)) {
        return;
      }
      if (event.kind === "task.changed") setRetry((value) => value + 1);
      setStreamState("live");
    });
    source.addEventListener("cursor", () => setStreamState("live"));
    source.addEventListener("reset", () => {
      source.close();
      activeBoardRead.current?.abort();
      setResult(undefined);
      onReset();
    });
    return () => source.close();
  }, [mode, onReset, snapshot]);

  useEffect(() => {
    if (mode === "live" && retry === 0) return;
    const controller = new AbortController();
    activeBoardRead.current = controller;
    readBoard(mode, snapshot, controller.signal)
      .then((tasks) => {
        if (controller.signal.aborted) return;
        setResult({ tasks });
        setReadStale(false);
      })
      .catch((error: Error) => {
        if (controller.signal.aborted) return;
        if (error instanceof WorkspaceError && error.code === "snapshot_changed") {
          onReset();
          return;
        }
        setResult((previous) => previous && "tasks" in previous ? previous : { error: error.message });
        setReadStale(true);
      });
    return () => controller.abort();
  }, [mode, onReset, snapshot, retry]);

  const notice = mode === "live" && <StreamNotice state={streamState} readStale={readStale}
    hasSnapshot={Boolean(result && "tasks" in result)} onReconnect={onReset} />;
  if (!result) return <>{notice}<div className="empty-panel" role="status"><h2>Loading snapshot</h2></div></>;
  if ("error" in result) return <>{notice}<Failure title="Board unavailable" message={result.error}
    retryLabel="Retry board" onRetry={() => {
      setResult(undefined);
      setRetry((value) => value + 1);
    }} /></>;

  const { tasks } = result;
  const runIds = [...new Set(tasks.map(({ task }) => task.run_id))];
  const visible = tasks.filter(({ task }) =>
    (!stateFilter || task.execution_state === stateFilter) &&
    (!runFilter || (task.run_id ?? "none") === runFilter),
  );
  const current = visible.find(({ task }) => task.id === selected);
  const pendingPeer = tasks.find(({ task }) => task.id !== selected && task.harness === "codex"
    && task.target_ref === snapshot.ref && (task.execution_state === "running" ||
      (task.execution_state === "paused" && ["Checked proposal awaiting local review", "Codex needs clarification"]
        .includes(task.blocker ?? ""))))?.task.title;
  function refreshTasks() {
    setRetry((value) => value + 1);
  }

  function updateTask(task: Task) {
    setResult((prev) => prev && "tasks" in prev ? {
      tasks: prev.tasks.map((item) => item.task.id === task.id ? { ...item, task } : item),
    } : prev);
    refreshTasks();
  }
  return (
    <>
      {notice}
      {mode === "live" && <div className="board-filters">
        <label>Status<select value={stateFilter} onChange={(event) => setStateFilter(event.target.value)}>
          <option value="">All statuses</option>
          {taskStates.map((state) => <option key={state} value={state}>{state}</option>)}
        </select></label>
        {runIds.length > 0 && <label>Run<select value={runFilter} onChange={(event) => setRunFilter(event.target.value)}>
          <option value="">All runs</option>
          {runIds.map((id) => <option key={id ?? "none"} value={id ?? "none"}>{id ? id.slice(0, 8) : "No run"}</option>)}
        </select></label>}
        <BoardChat key={snapshot.id} snapshot={snapshot} selected={current?.task} refresh={id => {
          setRunFilter(""); setStateFilter(""); setSelected(id); refreshTasks();
        }} />
      </div>}
      {mode === "live" && <WorkerQueue key={snapshot.id + runFilter} snapshot={snapshot} runId={runFilter} />}
      <div className="board-meta">
        <span role="status">{visible.length} {visible.length === 1 ? "task" : "tasks"}</span>
        {visible.length > 0 && <div className="stage-links" role="group" aria-label="Jump to stage">
          {stages.map(({ id, label }) => {
            const count = visible.filter(({ task }) => task.stage === id).length;
            return count > 0 && <button key={id} type="button" onClick={() => {
              const column = scroller.current?.querySelector<HTMLElement>(`[data-column="${id}"]`);
              column?.focus({ preventScroll: true });
              column?.scrollIntoView({ block: "nearest", inline: "nearest" });
            }}>{label} <strong>{count}</strong></button>;
          })}
        </div>}
        {mode === "live" && <Link className="board-graph-link"
          href={{ pathname: graphPath(snapshot.project_id), query: { ref: snapshot.ref } }}>View project graph</Link>}
        <span>Index <strong>{snapshot.state}</strong></span>
      </div>
      {mode === "live" && visible.length === 0 && <div className="empty-panel board-empty">
        <h2>{tasks.length ? "No matching tasks" : "No tasks on this branch"}</h2>
        <p>{tasks.length ? "Change a filter to see more tasks." : openIntegration
          ? "Cards stay on their target branch, even when another branch has the same commit."
          : "Start a run from an approved plan or create a task in chat."}</p>
        {!tasks.length && openIntegration && <button className="scope-refresh" type="button"
          onClick={openIntegration}>Open integration board</button>}
      </div>}
      <section ref={scroller} className="board-scroll" aria-label="Task stages" tabIndex={0}>
        <div className="columns">
          {stages.map(({ id, label }) => {
            const items = visible.filter(({ task }) => task.stage === id);
            return <section key={id} className="column" aria-label={label} data-column={id} tabIndex={-1}>
              <div className="column-heading"><span data-stage={id} aria-hidden="true" /><h2>{label}</h2><span>{items.length}</span></div>
              {items.length ? items.map((item) => (
                <TaskCard key={item.task.id} item={item} selected={selected === item.task.id} mode={mode}
                  onSelect={() => setSelected(item.task.id)} />
              )) : <p className="column-empty">No tasks</p>}
            </section>;
          })}
        </div>
      </section>
      {current && <TaskInspector key={current.task.id} item={current} snapshot={snapshot} pendingPeer={pendingPeer}
        live={mode === "live"} onUpdated={updateTask} onConflict={refreshTasks} />}
    </>
  );
}

function StreamNotice({ state, readStale, hasSnapshot, onReconnect }: {
  state: StreamState;
  readStale: boolean;
  hasSnapshot: boolean;
  onReconnect: () => void;
}) {
  const labels: Record<StreamState, string> = {
    connecting: "Connecting live updates",
    syncing: "Synchronizing live updates",
    live: "Live updates connected",
    stale: "Live updates disconnected",
    unavailable: "Live updates unavailable",
  };
  const refreshFailed = readStale && state === "live";
  const interrupted = refreshFailed || state === "stale" || state === "unavailable";
  return <div className="stream-notice" data-stream-state={state} data-stale={interrupted}>
    <span role="status"><span className="status-dot" aria-hidden="true" />
      {refreshFailed ? "Task refresh unavailable" : labels[state]}.
      {interrupted && hasSnapshot ? " Showing the last received tasks." : ""}
    </span>
    {interrupted && <button type="button" onClick={onReconnect}>Reconnect</button>}
  </div>;
}

const harnessLabels: Record<Task["harness"], string> = {
  codex: "Codex", ollama: "Ollama", opencode: "OpenCode",
};

function TaskCard({ item, selected, mode, onSelect }: {
  item: BoardTask;
  selected: boolean;
  mode: WorkspaceMode;
  onSelect: () => void;
}) {
  const { key, task } = item;
  return (
    <button type="button" className="task-card" aria-pressed={selected} onClick={onSelect}>
      <span className="task-key">{key}<span aria-hidden="true">↗</span></span>
      <strong>{task.title}</strong>
      <span className="card-execution">
        <span className="task-state" data-state={task.execution_state}><span aria-hidden="true" />{task.execution_state}</span>
        {mode === "live" && <span className="card-harness">{harnessLabels[task.harness]}</span>}
      </span>
      {mode === "live" && (task.owner_id || task.integration_state !== "pending") && <span className="task-meta">
        {task.owner_id && <span title={task.owner_id}>Owner {task.owner_id.slice(0, 8)}</span>}
        {task.integration_state !== "pending" && <span>Integration {task.integration_state}</span>}
      </span>}
    </button>
  );
}

function TaskInspector({ item, snapshot, live, pendingPeer, onUpdated, onConflict }: {
  item: BoardTask;
  pendingPeer?: string;
  snapshot: Snapshot;
  live: boolean;
  onUpdated: (task: Task) => void;
  onConflict: () => void;
}) {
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
      {task.planned_paths.length > 0 && <div><dt>Planned paths</dt><dd>{task.planned_paths.join(", ")}</dd></div>}
      {task.dependency_ids.length > 0 && <div><dt>Dependencies</dt><dd>{task.dependency_ids.join(", ")}</dd></div>}
    </dl>
    {live && <Link className="scope-refresh" href={`/projects/${snapshot.project_id}/changes?ref=${encodeURIComponent(snapshot.ref)}&task=${task.id}`}>Open branch changes</Link>}
    {live && <TaskActions task={task} snapshot={snapshot} pendingPeer={pendingPeer} onUpdated={onUpdated} onConflict={onConflict} />}
  </section>;
}

const actionsByState: Record<Task["execution_state"], TaskAction[]> = {
  queued: ["pause", "cancel", "reassign"],
  ready: ["pause", "cancel", "reassign"],
  running: [],
  blocked: ["cancel"],
  failed: ["retry", "cancel"],
  paused: ["resume", "cancel", "reassign"],
  completed: [],
  canceled: [],
};

function TaskActions({ task, snapshot, pendingPeer, onUpdated, onConflict }: {
  task: Task;
  pendingPeer?: string;
  snapshot: Snapshot;
  onUpdated: (task: Task) => void;
  onConflict: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean }>();
  const review = task.execution_state === "paused" && task.blocker === "Checked proposal awaiting local review";
  const actions = review || task.blocker === "Codex needs clarification" ? [] : actionsByState[task.execution_state];

  const editableHarness = ["identify", "build", "optimize"].includes(task.stage)
    && ["ready", "queued", "paused", "failed"].includes(task.execution_state)
    && !(task.execution_state === "paused" && task.blocker);

  async function perform(action: TaskAction, ownerId?: string | null, harness?: Task["harness"]) {
    setPending(true);
    setMessage(undefined);
    try {
      const updated = await applyTaskAction(task.project_id, task.id, {
        action,
        expected_version: task.version,
        snapshot_id: snapshot.id,
        ref: snapshot.ref,
        commit_sha: snapshot.commit_sha,
        ...(action === "reassign" && { owner_id: ownerId }),
        ...(action === "set_harness" && { harness }),
      });
      if (updated.id !== task.id || updated.project_id !== task.project_id || updated.target_ref !== task.target_ref) {
        throw new WorkspaceError(409, "The action response did not match the selected task.");
      }
      onUpdated(updated);
      setMessage({ text: harness ? `${harnessLabels[harness]} saved for this task.` : "Task updated.", error: false });
    } catch (reason) {
      if (reason instanceof WorkspaceError && reason.status === 409) onConflict();
      setMessage({ text: (reason as Error).message, error: true });
    } finally {
      setPending(false);
    }
  }

  return <div className="task-controls">
    <div className="harness-row">
      <label>Harness
        <select value={task.harness} disabled={pending || !editableHarness}
          aria-describedby="harness-detail"
          onChange={(event) => void perform("set_harness", undefined, event.target.value as Task["harness"])}>
          <option value="codex">Codex</option>
          <optgroup label="Single-file review">
            <option value="ollama">Ollama</option>
            {task.harness === "opencode" && <option value="opencode">OpenCode</option>}
          </optgroup>
        </select>
      </label>
      <span id="harness-detail">{editableHarness
        ? task.harness === "codex" ? "Uses your signed-in Codex account for repository work."
          : "Single-file review needs a planned file and test. Choose Codex for repository work."
        : "Harness selection is locked at this stage."}</span>
    </div>
    <HarnessPanel key={task.id + snapshot.id + task.harness} task={task} snapshot={snapshot} pendingPeer={pendingPeer}
      ready={editableHarness && task.execution_state === "ready"} review={review} pending={pending}
      onUpdated={onUpdated} onConflict={onConflict} setPending={setPending} />
    <div className="task-action-row">
      {actions.filter((action) => action !== "reassign").map((action) => (
        <button key={action} type="button" disabled={pending}
          onClick={() => {
            if (action !== "cancel" || window.confirm("Cancel this task?")) void perform(action);
          }}>{action[0].toUpperCase() + action.slice(1)} task</button>
      ))}
      {actions.includes("reassign") && <form className="reassign-form" onSubmit={(event) => {
        event.preventDefault();
        const value = String(new FormData(event.currentTarget).get("owner") ?? "").trim();
        void perform("reassign", value || null);
      }}>
        <label>Owner ID<input key={task.owner_id} name="owner" defaultValue={task.owner_id ?? ""}
          pattern={projectIdPattern.source.replace(/a-f/g, "a-fA-F")} placeholder="Agent UUID" /></label>
        <button type="submit" disabled={pending}>Reassign task</button>
      </form>}
    </div>
    {task.execution_state === "running" && task.harness !== "codex" && <p className="action-note">Worker controls require a confirmed session state.</p>}
    {message && <p className={message.error ? "inline-error" : "action-note"}
      role={message.error ? "alert" : "status"}>{message.text}</p>}
  </div>;
}

type HarnessResponse = Awaited<ReturnType<typeof harnessCommand>>;
type HarnessAction = Parameters<typeof harnessCommand>[2]["action"];

function HarnessPanel({ task, snapshot, ready, review, pendingPeer, pending, setPending, onUpdated, onConflict }: {
  task: Task;
  pendingPeer?: string;
  snapshot: Snapshot;
  ready: boolean;
  review: boolean;
  pending: boolean;
  setPending: (pending: boolean) => void;
  onUpdated: (task: Task) => void;
  onConflict: () => void;
}) {
  const [response, setResponse] = useState<HarnessResponse>();
  const [answer, setAnswer] = useState("");
  const [autoRepair, setAutoRepair] = useState(true);
  const [failure, setFailure] = useState("");
  const asking = task.execution_state === "paused" && task.blocker === "Codex needs clarification";
  const [index, setIndex] = useState(0);
  const [error, setError] = useState("");
  const [working, setWorking] = useState<HarnessAction>();
  const current = response?.task.version === task.version ? response : undefined;
  const target = current?.targets[index];
  const label = harnessLabels[task.harness];

  async function send(action: HarnessAction) {
    setWorking(action);
    setError("");
    setPending(true);
    try {
      const result = await harnessCommand(task.project_id, task.id, {
        snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha,
        action, harness: task.harness, expected_version: task.version,
        ...(action === "run" && { target }),
        ...((action === "answer" || action === "dismiss") && { attempt_id: current?.attempt_id }),
        ...(action === "answer" && { answer }),
        ...(action === "repair" && review && {
          preview_hash: current?.preview_hash, repair_feedback: failure.trim(),
        }),
        ...(["verify", "candidate", "merge", "repair"].includes(action) && { attempt_id: current?.attempt_id }),
        ...(task.harness === "codex" && ["approve", "verify", "candidate"].includes(action) &&
          { repair_on_failure: autoRepair }),
        ...(action === "merge" && { candidate_id: current?.candidate_id, candidate_sha: current?.candidate_sha }),
        ...((action === "approve" || action === "reject") && {
          attempt_id: current?.attempt_id, preview_hash: current?.preview_hash,
        }),
      });
      setIndex(0);
      setResponse(result);
      if (action === "answer" || action === "dismiss") setAnswer("");
      if (action === "stop") setWorker("stopping");
      if (action === "repair" || action === "review") setFailure("");
      if (action !== "review" && action !== "options") onUpdated(result.task);
    } catch (reason) {
      setError((reason as Error).message);
      onConflict();
    } finally {
      setWorking(undefined);
      setPending(false);
    }
  }

  const automatic = task.harness === "codex";
  const running = automatic && task.execution_state === "running";
  const [progress, setProgress] = useState("");
  const [worker, setWorker] = useState<HarnessResponse["worker"]>();
  useEffect(() => {
    if (!automatic || current?.branch || current?.question || working || !(asking || task.stage === "test" || task.stage === "done" ||
        (task.execution_state === "failed" && task.blocker === "Configured verification checks failed") ||
        (task.stage === "optimize" && task.execution_state === "completed"))) return;
    let active = true;
    harnessCommand(task.project_id, task.id, {
      snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha,
      action: "output", harness: task.harness, expected_version: task.version,
    }).then(value => { if (active && (value.branch || value.question)) setResponse(value); })
      .catch(reason => { if (active) setError((reason as Error).message); });
    return () => { active = false; };
  }, [automatic, asking, current?.question, current?.branch, working, snapshot, task.id, task.project_id, task.harness, task.version, task.blocker,
    task.stage, task.execution_state]);
  useEffect(() => {
    if (!running) return;
    let active = true;
    const poll = () => {
      harnessCommand(task.project_id, task.id, {
        snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha,
        action: "output", harness: task.harness, expected_version: task.version,
      }).then(value => {
        if (!active) return;
        setProgress(value.resumes ? "Resumed session · " + value.progress : value.progress || "");
        setWorker(value.worker);
      })
        .catch(() => { if (active) onConflict(); });
    };
    poll();
    const timer = window.setInterval(poll, 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [running, onConflict, task.project_id, task.id, task.version, task.harness, snapshot]);

  if (!ready && !asking && !running && !review && !working && !error && !response?.branch) return null;
  const repairOption = automatic && <label className="repair-option">
    <input type="checkbox" checked={autoRepair} disabled={pending} onChange={event => setAutoRepair(event.target.checked)} />
    <span>Queue one Codex repair if checks fail or changes conflict. Uses the task’s remaining attempts.</span>
  </label>;
  return <div className="harness-panel">
    {current?.repair_notice && <p role="status">{current.repair_notice}</p>}
    {asking && <div className="run-options clarification">
      <strong>Question from Codex</strong>
      {current?.question ? <>
        <p>{current.question}</p>
        {current.answer_until && current.answer_until * 1000 > Date.now() ? <>
          <label>Clarification
            <textarea value={answer} rows={3} maxLength={2000} disabled={pending}
              placeholder="Describe the intended behavior…" onChange={event => setAnswer(event.target.value)} />
          </label>
          <small>Reply by {new Date(current.answer_until * 1000).toLocaleTimeString()}. Your reply is saved
            for this attempt and shared with Codex. Leave out credentials and private information.</small>
          <button className="run-primary" type="button" disabled={pending || !answer.trim()}
            onClick={() => void send("answer")}>Answer and continue</button>
        </> : <span>The run expired or the branch moved. Dismiss this question to retry.</span>}
        <button type="button" disabled={pending} onClick={() => {
          if (window.confirm("End this attempt and discard pending work?")) void send("dismiss");
        }}>Dismiss question</button>
      </> : error ? <button type="button" disabled={pending} onClick={() => void send("output")}>Reload question</button>
        : <span role="status">Loading the question…</span>}
    </div>}
    {ready && automatic && <div className="run-options">
      <strong>Repository run</strong>
      <span>Codex chooses files and tests. Running shares eligible committed source, task details and enabled project
        skills with your Codex account. Codex saves the thread locally for automatic recovery. Docker downloads public dependencies, runs builds and tests offline,
        and sends filtered failure details to Codex for up to four repairs. Review the diff before committing.</span>
      <button className="run-primary" disabled={pending} type="button" onClick={() => void send("repository")}>
        Run Codex on repository
      </button>
    </div>}
    {running && <div className="run-options">
      <strong role="status">{worker === "recovering" ? "Reconnecting to the saved Codex session…" :
        worker === "stopping" ? "Stopping Codex…" : worker === "absent"
        ? "Checking for an interrupted run" : progress || "Codex is working on this task"}</strong>
      {worker === "absent" ? <>
        <span>Recovery checks that no worker still owns this task.</span>
        <button disabled={pending} type="button" onClick={() => void send("recover")}>Recover interrupted run</button>
      </> : <>
        <span>{worker === "stopping" ? "Waiting for the active step to finish. No changes will be committed."
          : "You can leave this card. If you stop, an active Docker step may finish before cancellation."}</span>
        {worker === "active" && <button disabled={pending} type="button" onClick={() => {
          if (window.confirm("Stop this Codex run and discard its pending work?")) void send("stop");
        }}>Stop Codex run</button>}
      </>}
    </div>}
    {ready && !automatic && !target && <button type="button" disabled={pending} onClick={() => void send("options")}>
      Prepare {label} run
    </button>}
    {ready && target && <div className="run-options">
      <label>Definition and test
        <select value={index} disabled={pending} onChange={event => setIndex(Number(event.target.value))}>
          {current?.targets.map((item, id) => <option key={id} value={id}>
            {item.path} · {item.symbol} → {item.test}
          </option>)}
        </select>
      </label>
      <p>{label} · {current?.model}</p>
      <span>Running sends the task title, acceptance criteria and selected definition to {label}
        {task.harness === "ollama" ? " locally" : " through your signed-in account"}.
        Docker checks the proposal locally. You review changes before committing.</span>
      <button type="button" disabled={pending} onClick={() => void send("run")}>Run {label}</button>
    </div>}
    {review && !current?.patch && <button type="button" disabled={pending} onClick={() => void send("review")}>
      Review checked changes
    </button>}
    {review && current?.patch && <>
      <strong>{current.test} · {current.model}</strong>
      {automatic && <span>Loaded skills · {current.skills.join(", ") || "None"}</span>}
      {current.session_turns > 0 && <span>Codex session · {current.session_turns} {current.session_turns === 1 ? "turn" : "turns"} · {current.source_reads} extra file reads</span>}
      {current.resumes > 0 && <span>Resumed Codex session · {current.resumes} recoveries</span>}
      {current.coding_model && <span>Implementation · {current.coding_model} · {current.coding_tokens == null
        ? "Token usage unavailable" : current.coding_tokens + " tokens reported by Codex"}</span>}
      {current.routing?.map((trace, i) => <RoutingInfo key={i} trace={trace} />)}
      {automatic && <span>Automatic repairs · {current.repairs}</span>}
      {current.commands.length > 0 && <details open><summary>Build and test results</summary>
        {current.commands.map((step, i) => <div key={i}>Passed · <code>{step}</code></div>)}
      </details>}
      {!current.commands.length && current.tests.length > 0 && <details><summary>Tests run</summary>{current.tests.join(", ")}</details>}
      {automatic && current.attempt_id && <Link href={"/projects/" + task.project_id + "/verification?attempt=" +
        current.attempt_id + "&branch=" + encodeURIComponent(snapshot.ref)}>Inspect checks and preview</Link>}
      <pre tabIndex={0} aria-label="Proposed changes">{current.patch}</pre>
      {automatic && current.repair_until && current.repair_until * 1000 > Date.now() && <details>
        <summary>Report a failed check</summary>
        <div className="run-options clarification">
          <label>What failed?
            <textarea value={failure} rows={3} maxLength={2000} disabled={pending}
              placeholder="Describe the failure or paste a short, redacted test error."
              onChange={event => setFailure(event.target.value)} />
          </label>
          <span>Uses one task attempt. Codex resumes this proposal and runs the checks again before review.</span>
          <button type="button" disabled={pending || !failure.trim()} onClick={() => void send("repair")}>
            Repair in the same session
          </button>
        </div>
      </details>}
      {repairOption}
      <div className="task-action-row">
        <button type="button" disabled={pending} onClick={() => void send("approve")}>Commit to new branch</button>
        <button type="button" disabled={pending} onClick={() => void send("reject")}>Reject proposal</button>
      </div>
    </>}
    {working && <span role="status">{working === "run" ? `Running ${label} and checking the proposal…` : "Checking task…"}</span>}
    {current?.branch && <div className="run-options">
      <strong>{task.stage === "done" ? "Merged locally" : "Review branch"}</strong>
      <p role="status">Committed {current.commit?.slice(0, 10)} to <code>{current.branch}</code>. {current.verification}
        {task.integration_state === "pending" && " Integration pending."}</p>
      <Link href={"/projects/" + task.project_id + "/verification?branch=" + encodeURIComponent(current.branch)}>
        Branch checks and preview</Link>
      {(task.integration_state === "blocked" || task.execution_state === "failed") && automatic &&
        <button className="run-primary" disabled={pending} type="button" onClick={() => void send("repair")}>Repair with Codex</button>}
      {task.stage === "test" && task.execution_state === "ready" && <>
        {repairOption}
        <button disabled={pending} type="button" onClick={() => void send("verify")}>Retry branch verification</button>
      </>}
      {task.stage === "optimize" && task.execution_state === "completed" && (current.managed_target ? <>
        <span>Local target · <code>{shortRef(current.managed_target)}</code> at {snapshot.commit_sha.slice(0, 10)}</span>
        {pendingPeer && <p role="status">“{pendingPeer}” still uses this commit. Finish its review or stop that task before merging.</p>}
        {current.candidate_sha && current.patch ? <>
          <strong>Verified merge · {current.candidate_sha.slice(0, 10)}</strong>
          <pre tabIndex={0} aria-label="Changes to integrate">{current.patch}</pre>
          <span>Approval advances only this local target. Your checkout and remote stay unchanged.</span>
          <button className="run-primary" disabled={pending || Boolean(pendingPeer)} type="button" onClick={() => void send("merge")}>
            Approve local merge
          </button>
        </> : <>
          {repairOption}
          <button disabled={pending} type="button" onClick={() => void send("candidate")}>Review local merge</button>
        </>}
      </> : <span>Board merges require a dedicated integration branch. This review branch is available for manual integration.</span>)}
    </div>}
    {error && <p role="alert" className="inline-error">{error}</p>}
  </div>;
}
