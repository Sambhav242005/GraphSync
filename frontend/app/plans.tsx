"use client";

import { useEffect, useState, type FormEvent } from "react";
import type { components } from "@/lib/api.generated";
import { shortRef, type WorkspaceProject } from "@/lib/workspace";
import "./plans.css";

type Plan = components["schemas"]["Plan"];
type PlanDraft = components["schemas"]["PlanDraft"];
type TaskInput = {
  harness: components["schemas"]["TaskDraft"]["harness"];
  id: string;
  title: string;
  acceptance: string;
  paths: string;
  ref: string;
  dependencies: string[];
  owner: string | null;
};
type Editor = {
  published?: Plan;
  requirements: string;
  maxAttempts: number;
  tasks: TaskInput[];
};

export type PlanApi = {
  list(signal: AbortSignal): Promise<Plan[]>;
  save(draft: PlanDraft, previous?: Plan): Promise<Plan>;
  approve(plan: Plan): Promise<Plan>;
  start(plan: Plan): Promise<components["schemas"]["StartedRun"]>;
};

const emptyTask = (): TaskInput => ({
  harness: "codex", id: crypto.randomUUID(), title: "", acceptance: "", paths: "", ref: "", dependencies: [], owner: null,
});

function toEditor(plan: Plan): Editor {
  return {
    published: plan, requirements: plan.draft.requirements, maxAttempts: plan.draft.max_attempts,
    tasks: plan.draft.tasks.map(task => ({
      harness: task.harness, id: task.id, title: task.title, acceptance: task.acceptance.join("\n"),
      paths: task.planned_paths.join("\n"), ref: task.target_ref ?? "",
      dependencies: [...task.dependency_ids], owner: task.owner_id ?? null,
    })),
  };
}

function lines(value: string): string[] {
  return value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
}

export function PlanWorkbench({ project, api, onStarted }: {
  project: WorkspaceProject;
  api: PlanApi;
  onStarted: () => void;
}) {
  const [plans, setPlans] = useState<Plan[]>();
  const [editor, setEditor] = useState<Editor>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const refs = [...new Set(project.snapshots.map(snapshot => snapshot.ref))];

  useEffect(() => {
    const controller = new AbortController();
    api.list(controller.signal).then(items => {
      if (!controller.signal.aborted) setPlans(items);
    }).catch((reason: Error) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [api, reload]);

  function changeTask(id: string, changes: Partial<TaskInput>) {
    setEditor(current => current && {
      ...current,
      tasks: current.tasks.map(task => task.id === id ? { ...task, ...changes } : task),
    });
  }

  function removeTask(id: string) {
    setEditor(current => current && {
      ...current,
      tasks: current.tasks.filter(task => task.id !== id).map(task => ({
        ...task, dependencies: task.dependencies.filter(dependency => dependency !== id),
      })),
    });
  }

  function replacePlan(plan: Plan) {
    setPlans(current => [plan, ...(current ?? []).filter(item => item.id !== plan.id)]);
  }

  async function mutate(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The plan request failed.");
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (!editor || busy) return;
    const draft: PlanDraft = {
      requirements: editor.requirements.trim(), max_attempts: editor.maxAttempts,
      tasks: editor.tasks.map(task => ({
        harness: task.harness, id: task.id, title: task.title.trim(), acceptance: lines(task.acceptance), planned_paths: lines(task.paths),
        target_ref: task.ref || null, dependency_ids: task.dependencies, owner_id: task.owner,
      })),
    };
    void mutate(async () => {
      replacePlan(await api.save(draft, editor.published));
      setEditor(undefined);
      setNotice("Draft saved.");
    });
  }

  return <>
    <header className="page-heading board-heading">
      <div><h1>Plans</h1><p>{project.name}</p></div>
      {!editor && plans && <button type="button" className="plan-button primary" onClick={() => {
        setError("");
        setNotice("");
        setEditor({ requirements: "", maxAttempts: 3, tasks: [emptyTask()] });
      }}>New plan</button>}
    </header>
    {error && <div className="plan-message error" role="alert">{error}</div>}
    {notice && <p className="plan-message" role="status">{notice}</p>}
    {!plans && (!error ? <p role="status">Loading plans…</p> : <button className="plan-button" type="button"
      onClick={() => { setError(""); setReload(value => value + 1); }}>Retry plans</button>)}

    {editor && <form className="plan-editor" onSubmit={save}>
      <h2>{editor.published ? "Edit draft" : "New draft"}</h2>
      <label>Requirements<textarea required rows={3} maxLength={4000} value={editor.requirements}
        onChange={event => setEditor({ ...editor, requirements: event.target.value })} /></label>
      <label className="plan-attempts">Attempts per task<input type="number" min={1} max={20} required
        value={editor.maxAttempts} onChange={event => setEditor({ ...editor, maxAttempts: Number(event.target.value) })} /></label>
      {editor.tasks.map((task, index) => <fieldset key={task.id} className="plan-task" disabled={busy}>
        <legend>Task {index + 1}</legend>
        <div className="plan-fields">
          <label>Title<input required maxLength={200} value={task.title}
            onChange={event => changeTask(task.id, { title: event.target.value })} /></label>
          <label>Target branch<select value={task.ref} onChange={event => changeTask(task.id, { ref: event.target.value })}>
            <option value="">Integration branch ({shortRef(project.project.integration_ref)})</option>
            {task.ref && !refs.includes(task.ref) && <option value={task.ref}>{shortRef(task.ref)}</option>}
            {refs.map(ref => <option value={ref} key={ref}>{shortRef(ref)}</option>)}
          </select></label>
          <label>Acceptance criteria<textarea required rows={3} value={task.acceptance}
            onChange={event => changeTask(task.id, { acceptance: event.target.value })} /></label>
          <label>Planned paths<textarea rows={3} value={task.paths} placeholder="Optional. Codex can discover files and tests."
            onChange={event => changeTask(task.id, { paths: event.target.value })} /></label>
        </div>
        {editor.tasks.length > 1 && <>
          <div className="plan-dependencies" role="group" aria-label={`Dependencies for task ${index + 1}`}>
            <span>Depends on</span>
            {editor.tasks.map((other, position) => other.id !== task.id && <label key={other.id}>
              <input type="checkbox" checked={task.dependencies.includes(other.id)} onChange={event => changeTask(task.id, {
                dependencies: event.target.checked ? [...task.dependencies, other.id] :
                  task.dependencies.filter(id => id !== other.id),
              })} /> {other.title.trim() || `Task ${position + 1}`}
            </label>)}
          </div>
          <button type="button" className="plan-button" onClick={() => removeTask(task.id)}>Remove task {index + 1}</button>
        </>}
      </fieldset>)}
      <div className="plan-actions">
        <button type="button" className="plan-button" disabled={busy || editor.tasks.length >= 200}
          onClick={() => setEditor({ ...editor, tasks: [...editor.tasks, emptyTask()] })}>Add task</button>
        <button type="submit" className="plan-button primary" disabled={busy}>Save draft</button>
        <button type="button" className="plan-button" disabled={busy} onClick={() => setEditor(undefined)}>Cancel edit</button>
      </div>
    </form>}

    {plans && (plans.length > 0 ? <section className="plan-list" aria-label="Saved plans">
      {plans.map(plan => <article key={plan.id} className="plan-summary">
        <div><p><strong>{plan.state === "approved" ? "Approved" : "Draft"}</strong> · Version {plan.version}</p>
          <h2>{plan.draft.requirements}</h2></div>
        <ul>{plan.draft.tasks.map(task => <li key={task.id}>{task.title}</li>)}</ul>
        <div className="plan-actions">
          {plan.state === "draft" ? <>
            <button type="button" className="plan-button" disabled={busy || !!editor}
              onClick={() => { setError(""); setNotice(""); setEditor(toEditor(plan)); }}>Edit draft</button>
            <button type="button" className="plan-button primary" disabled={busy || !!editor} onClick={() => void mutate(async () => {
              replacePlan(await api.approve(plan));
              setNotice("Plan approved.");
            })}>Approve plan</button>
          </> : <button type="button" className="plan-button primary" disabled={busy || !!editor}
            onClick={() => void mutate(async () => { await api.start(plan); onStarted(); })}>Start run</button>}
        </div>
      </article>)}
    </section> : !editor && <div className="empty-panel"><h2>No plans yet</h2></div>)}
  </>;
}
