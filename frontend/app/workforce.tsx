"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { harnessCommand, scopeInput, workforce } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import type { Snapshot } from "@/lib/workspace";
import { RoutingInfo } from "./board-chat";

type Schema = components["schemas"];
type Worker = Schema["Worker"];
const phases: Record<string, string> = {
  question: "Needs an answer", review: "Awaiting review", interrupted: "Interrupted", recovering: "Recovering",
  running: "Running", paused: "Paused", stopping: "Stopping", failed: "Failed", blocked: "Blocked",
  completed: "Completed", canceled: "Canceled",
};
const states = {pending: "Pending delivery", accepted: "Accepted by Codex", returned: "Response returned",
  invalidated: "Context invalidated"};
const date = (time: string) => new Date(time).toLocaleString();

function useActivity(snapshot: Snapshot) {
  const [data, setData] = useState<Schema["Workforce"]>();
  const [error, setError] = useState("");
  const [revision, reload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function read() {
      try {
        const response = await workforce(snapshot, controller.signal);
        if (!controller.signal.aborted) { setError(""); setData(response); }
      } catch (reason) {
        if (!controller.signal.aborted) setError((reason as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(read, document.hidden ? 30000 : 4000);
      }
    }
    void read();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [snapshot, revision]);
  return { data, error, refresh: () => reload(n => n + 1) };
}

function Header({ activity, inbox }: { activity: ReturnType<typeof useActivity>; inbox?: boolean }) {
  const {data, error, refresh} = activity;
  return <>
    <div className="evidence-row">
      <h2>{inbox ? "Questions from Codex" : "Session history"}</h2>
      <button type="button" onClick={refresh}>Refresh activity</button>
    </div>
    {error ? <p role="alert">{error} {data && "Showing the last successful update."}</p> :
      !data ? <p role="status">Loading sessions…</p> :
      data.truncated && <p className="warning">Showing up to 100 sessions, with active tasks first.</p>}
  </>;
}

function TaskLink({snapshot, worker}: {snapshot: Snapshot; worker: Worker}) {
  return <Link href={"/projects/" + snapshot.project_id + "/board?task=" + worker.task_id}>Open task</Link>;
}

function Turn({ receipt }: { receipt: Schema["Receipt"] }) {
  return <details className="worker-turn">
    <summary><strong>Turn {receipt.turn}</strong> <span>{states[receipt.status]}</span></summary>
    <div>
      <p>{receipt.items.length} context items · {receipt.changes} changed · {receipt.removed} removed
        {" · "}{receipt.evidence.length} sources · Graph revision {receipt.graph_revision}</p>
      {receipt.paths.length > 0 && <ul>{receipt.paths.map(path => <li key={path}><code>{path}</code></li>)}</ul>}
      <p>Prepared {date(receipt.created_at)}{receipt.accepted_at && " · Accepted " + date(receipt.accepted_at)}
        {receipt.returned_at && " · Returned " + date(receipt.returned_at)}
        {receipt.invalidated_at && " · Invalidated " + date(receipt.invalidated_at)}</p>
      <small>Context <code>{receipt.revision.slice(0, 16)}</code> · Decisions <code>{receipt.intent_revision.slice(0, 16)}</code></small>
    </div>
  </details>;
}

function Session({ worker, snapshot }: { worker: Worker; snapshot: Snapshot }) {
  const {access, receipts} = worker;
  return <article className="worker-session">
    <div className="evidence-row">
      <h3>{worker.title}</h3>
      <span className="fact-status" data-phase={worker.phase}>{phases[worker.phase] ?? worker.phase}</span>
    </div>
    <small>Started {date(worker.started_at)}{worker.finished_at && " · Ended " + date(worker.finished_at)}</small>
    {worker.question ? <p>{worker.question}</p> : worker.progress && <p>{worker.progress}</p>}
    <div className="session-grid">
      <div>
        <dl className="worker-facts">
          <dt>Model</dt><dd>{worker.model || (worker.phase === "running" ? "Awaiting Codex" : "Unreported")}</dd>
          <dt>Session</dt><dd><code>{worker.session || "No receipt yet"}</code></dd>
          <dt>Recoveries</dt><dd>{worker.resumes}</dd>
          <dt>Thread tokens</dt><dd>{worker.provider_tokens == null ? "Unreported" :
            worker.provider_tokens.toLocaleString() + " reported by Codex"}</dd>
          {access && <>
            <dt>Access</dt><dd>{access.status} · Policy {access.policy_version}</dd>
            <dt>Extra reads</dt><dd>{access.reads} of {access.read_limit}</dd>
            <dt>Skills sent</dt><dd>{access.exposed.includes("project-skills") ?
              Object.keys(access.skills).join(", ") : "None confirmed"}</dd>
          </>}
        </dl>
        {worker.routing.map((trace, i) => <RoutingInfo key={i} trace={trace} />)}
      </div>
      <div>
        <h4>Context delivery</h4>
        {receipts.length ? receipts.map(item => <Turn key={item.id} receipt={item} />) :
          <p>No turns recorded yet.</p>}
        <small>Receipts show delivery and response status. They cannot confirm how Codex used an instruction.</small>
      </div>
    </div>
    <div className="line-actions">
      <TaskLink snapshot={snapshot} worker={worker} />
      {worker.question && <Link href={"/projects/" + snapshot.project_id + "/decisions"}>Answer question</Link>}
      {access && <Link href={"/projects/" + snapshot.project_id + "/capabilities"}>Permissions</Link>}
    </div>
  </article>;
}

export function WorkforcePanel({snapshot}: {snapshot: Snapshot}) {
  const activity = useActivity(snapshot);
  return <section className="evidence-pane worker-list">
    <Header activity={activity} />
    {activity.data && (!activity.data.workers.length ? <p className="empty-notice">No Codex sessions at this revision.</p> :
      activity.data.workers.map(w => <Session key={w.attempt_id} worker={w} snapshot={snapshot}/>))}
  </section>;
}

function Clarification({worker, snapshot, stale, onComplete}: {
  worker: Worker; snapshot: Snapshot; stale: boolean; onComplete: (message: string) => void;
}) {
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  async function submit(event: FormEvent, dismiss = false) {
    event.preventDefault();
    if (pending || stale || (!dismiss && (!answer.trim() || worker.question_blocker))) return;
    if (dismiss && !window.confirm("End this attempt and discard its pending work?")) return;
    setPending(true); setError("");
    try {
      const response = await harnessCommand(snapshot.project_id, worker.task_id, {
        ...scopeInput(snapshot), harness:"codex", action: dismiss ? "dismiss" : "answer",
        attempt_id:worker.attempt_id, expected_version:worker.version, ...(!dismiss && {answer:answer.trim()})
      });
      if (response.task.id !== worker.task_id || response.task.project_id !== snapshot.project_id ||
          response.task.version <= worker.version) throw new Error("Refresh activity to confirm the updated task.");
      onComplete(worker.title + (dismiss ? " · Attempt dismissed." : " · Answer saved. Codex can continue."));
    } catch (reason) { setPending(false); setError((reason as Error).message); }
  }
  return <form className="worker-session evidence-form" onSubmit={submit}>
    <div className="evidence-row"><h3>{worker.title}</h3><TaskLink snapshot={snapshot} worker={worker} /></div>
    <p>{worker.question}</p>
    {worker.question_blocker ? <p className="warning">{worker.question_blocker}</p> : <>
      <label>Clarification for {worker.title}
        <textarea required rows={3} maxLength={2000} value={answer} disabled={pending}
          onChange={e => { setAnswer(e.target.value); setError(""); }} />
      </label>
      <small>{worker.access && "Reply by " + date(worker.access.expires_at) + ". "}
        This answer is saved with the task and sent to Codex. Leave out credentials.</small>
    </>}
    {error && <p role="alert">{error}</p>}
    <div className="line-actions">
      {!worker.question_blocker && <button type="submit" className="solid-action"
        disabled={pending || stale || !answer.trim()}>Answer and resume</button>}
      <button type="button" disabled={pending || stale} onClick={e => void submit(e, true)}>Dismiss question</button>
    </div>
  </form>;
}

export function ClarificationInbox({snapshot, onReply}: {snapshot: Snapshot; onReply: () => void}) {
  const activity = useActivity(snapshot);
  const [notice, setNotice] = useState("");
  const questions = activity.data?.workers.filter(worker => worker.question);
  return <section className="evidence-pane worker-list">
    <Header activity={activity} inbox />
    {notice && <p role="status">{notice}</p>}
    {questions && (!questions.length ? <p>No pending questions at this revision.</p> : questions.map(worker =>
      <Clarification key={worker.attempt_id + "-" + worker.version} worker={worker} snapshot={snapshot}
        stale={!!activity.error} onComplete={message => {setNotice(message); activity.refresh(); onReply();}} />))}
  </section>;
}
