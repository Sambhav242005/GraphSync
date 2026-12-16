"use client";

import { useEffect, useState, type FormEvent } from "react";
import { request } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import "./capabilities.css";

type Health = "available" | "unavailable" | "unconfigured" | "review_required" | "disabled";
type Effect = "read" | "write" | "external" | "advisory";
type CatalogEntry = {
  id: string;
  kind: "native" | "mcp" | "skill";
  purpose: string;
  effect_class: Effect;
  input_schema_hash: string;
  version: string;
  health: Health;
  required_scopes: string[];
  source_hash?: string | null;
};
type ManifestEntry = Omit<CatalogEntry, "source_hash"> & {
  decision: "selected" | "denied";
  reason_code: string;
  granted: boolean;
  exposed: boolean;
  used: boolean;
  used_count: number;
  expires_at: string | null;
};
type Scope = {
  project_id: string;
  task_id: string;
  snapshot_id: string;
  ref: string;
  commit_sha: string;
  role: string;
  provider: string;
};
type CatalogView = {
  scope: Scope;
  policy_version: number;
  entries: CatalogEntry[];
  granted_ids: string[];
  exposed_ids: string[];
  used_ids: string[];
  reason_codes: string[];
};
type ManifestView = {
  scope: Scope;
  policy_version: number;
  entries: ManifestEntry[];
  selected_ids: string[];
  denied_ids: string[];
  exposed_ids: string[];
  granted_ids: string[];
  used_ids: string[];
  reason_codes: string[];
  content_hash: string;
};
type Invocation = {
  request_id: string;
  grant_id: string;
  capability_id: string | null;
  decision: "allowed" | "denied";
  outcome: "completed" | "failed" | "none";
  reason_code: string;
  argument_count: number;
  timestamp: string;
};
type AuditView = {
  scope: Scope;
  grants: { id: string; state: string; expires_at: string; capability_ids: string[] }[];
  invocations: Invocation[];
  used_by_capability: Record<string, number>;
};
type Clarification = {
  id: string;
  task_id: string;
  kind: string;
  reason_code: string;
  route: "policy" | "access" | "environment" | "task_intent" | "manual";
  detail: string;
  status: "open" | "answered";
  version: number;
  created_at: string;
  dedup_count: number;
  answer: string | null;
  answer_actor: string | null;
  answered_at: string | null;
};
type InboxView = { project_id: string; records: Clarification[] };
type Inspector = { catalog: CatalogView; manifest: ManifestView; audit: AuditView; inbox: InboxView };
type Result = { view: Inspector } | { error: string };

const healthLabels: Record<Health, string> = {
  available: "Available",
  unavailable: "Unavailable",
  unconfigured: "Unconfigured",
  review_required: "Review required",
  disabled: "Disabled",
};

function time(value: string | null): string {
  if (!value) return "No expiry";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Invalid expiry" : date.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function short(value: string): string {
  return value.slice(0, 12);
}

export function Capabilities({ projectId, snapshot, taskId, attemptId }: {
  projectId: string;
  snapshot: Snapshot;
  taskId?: string;
  attemptId?: string;
}) {
  const [activeTask, setActiveTask] = useState(taskId ?? "");
  const [taskDraft, setTaskDraft] = useState(taskId ?? "");
  const [result, setResult] = useState<Result>();
  const [revision, setRevision] = useState(0);
  const [answerId, setAnswerId] = useState<string>();
  const [answer, setAnswer] = useState("");
  const [answerPending, setAnswerPending] = useState(false);
  const [answerError, setAnswerError] = useState("");

  const query = new URLSearchParams({
    snapshot: snapshot.id, ref: snapshot.ref, commit: snapshot.commit_sha,
    task: activeTask, role: "operator", provider: "local",
  });
  if (attemptId) query.set("attempt", attemptId);
  const base = `/api/workspace/projects/${encodeURIComponent(projectId)}/capabilities`;
  const key = `${projectId}|${snapshot.id}|${snapshot.ref}|${snapshot.commit_sha}|${activeTask}|${attemptId ?? ""}`;

  useEffect(() => {
    if (!activeTask) {
      setResult(undefined);
      return;
    }
    const controller = new AbortController();
    const scope = `${base}?${query.toString()}`;
    Promise.all([
      request<CatalogView>(`${base}/catalog?${query.toString()}`, controller.signal),
      request<ManifestView>(`${base}/manifest?${query.toString()}`, undefined, {}, "POST"),
      request<AuditView>(`${base}/audit?${query.toString()}`, controller.signal),
      request<InboxView>(`${base}/clarifications?task=${encodeURIComponent(activeTask)}`, controller.signal),
    ]).then(([catalog, manifest, audit, inbox]) => {
      if (!controller.signal.aborted) setResult({ view: { catalog, manifest, audit, inbox } });
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setResult({ error: error.message });
    });
    return () => controller.abort();
  }, [base, key, activeTask, revision]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function submitAnswer(event: FormEvent<HTMLFormElement>, clarification: Clarification) {
    event.preventDefault();
    if (answerPending || !answer.trim()) return;
    setAnswerPending(true);
    setAnswerError("");
    try {
      await request<Clarification>(`${base}/clarifications/${encodeURIComponent(clarification.id)}/answer`,
        undefined, { answer: answer.trim(), expected_version: clarification.version, actor: "operator" });
      setAnswer("");
      setAnswerId(undefined);
      setRevision((value) => value + 1);
    } catch (error) {
      setAnswerError((error as Error).message);
    } finally {
      setAnswerPending(false);
    }
  }

  const view = result && "view" in result ? result.view : undefined;
  const manifest = view?.manifest;
  const catalog = view?.catalog;
  const records = view?.inbox.records ?? [];
  const invocations = view?.audit.invocations ?? [];

  return <section className="caps-view" aria-label="Capabilities inspector">
    <div className="caps-toolbar">
      <div>
        <h2>Capabilities and grants</h2>
        <p className="caps-note">
          Policy is evaluated before any suggestion. Skill instructions and MCP output never grant a scope.
          Grants and revocations take effect on the next call.
        </p>
      </div>
      <button type="button" className="caps-button" disabled={!result}
        onClick={() => setRevision((value) => value + 1)}>Refresh capabilities</button>
    </div>

    <form className="caps-task" onSubmit={(event) => {
      event.preventDefault();
      setActiveTask(taskDraft.trim());
      setResult(undefined);
    }}>
      <label>Task id
        <input value={taskDraft} maxLength={64} placeholder="Paste a task UUID" required
          onChange={(event) => setTaskDraft(event.target.value)} />
      </label>
      <button type="submit" className="caps-button">Inspect task</button>
    </form>
    {!activeTask && <div className="caps-panel caps-empty" role="status"><h3>Select a task</h3>
      <p>Capability decisions are bound to one task on this branch. Enter a task id above.</p>
    </div>}

    {activeTask && !result && <div className="caps-panel caps-empty" role="status"><h3>Loading capabilities…</h3></div>}
    {result && "error" in result && <div className="caps-panel caps-error" role="alert">
      <h3>Capabilities unavailable</h3><p>{result.error}</p>
    </div>}

    {view && <>
      <div className="caps-summary" aria-label="Capability exposure summary">
        <div className="caps-stat"><span>Catalog</span><strong>{catalog?.entries.length ?? 0}</strong></div>
        <div className="caps-stat"><span>Granted</span><strong>{manifest?.granted_ids.length ?? 0}</strong></div>
        <div className="caps-stat"><span>Exposed</span><strong>{manifest?.exposed_ids.length ?? 0}</strong></div>
        <div className="caps-stat"><span>Used</span><strong>{manifest?.used_ids.length ?? 0}</strong></div>
        <div className="caps-stat"><span>Policy version</span><strong>{manifest?.policy_version ?? 0}</strong></div>
      </div>
      <p className="caps-note" role="status">
        Task {short(activeTask)} on {snapshot.ref.replace("refs/heads/", "")} · provider {manifest?.scope.provider ?? "local"}
        {manifest?.reason_codes.length ? ` · reasons: ${manifest.reason_codes.join(", ")}` : ""}
      </p>

      {!manifest?.entries.length && <div className="caps-panel caps-empty"><h3>No capabilities registered</h3>
        <p>This project exposes no capability metadata at the selected revision.</p>
      </div>}
      {Boolean(manifest?.entries.length) && <div className="caps-panel caps-scroll">
        <table className="caps-table" aria-label="Capability decisions">
          <thead><tr>
            <th scope="col">Capability</th><th scope="col">Effect</th><th scope="col">Health</th>
            <th scope="col">State</th><th scope="col">Reason / expiry</th>
          </tr></thead>
          <tbody>
            {manifest?.entries.map((entry) => <tr key={entry.id} data-capability={entry.id}>
              <td data-label="Capability">
                <strong>{entry.id}</strong>
                <span className="caps-sub">{entry.kind} · v{entry.version} · {entry.purpose}</span>
                <code title={entry.input_schema_hash}>hash {short(entry.input_schema_hash)}</code>
                {entry.required_scopes.length > 0 && <span className="caps-sub">scopes {entry.required_scopes.join(", ")}</span>}
              </td>
              <td data-label="Effect">{entry.effect_class}</td>
              <td data-label="Health"><span className="caps-pill" data-health={entry.health}>{healthLabels[entry.health]}</span></td>
              <td data-label="State">
                <span className="caps-pill" data-flag={entry.granted}>Granted</span>
                <span className="caps-pill" data-flag={entry.exposed}>Exposed</span>
                <span className="caps-pill" data-flag={entry.used}>Used {entry.used_count || ""}</span>
              </td>
              <td data-label="Reason / expiry">
                <span className={entry.decision === "denied" ? "caps-denied" : "caps-allowed"}>
                  {entry.reason_code}
                </span>
                <span className="caps-sub">Expires {time(entry.expires_at)}</span>
              </td>
            </tr>)}
          </tbody>
        </table>
      </div>}

      <section className="caps-panel" aria-label="Invocation audit">
        <h3>Invocation audit</h3>
        {invocations.length === 0 && <p className="caps-note">No invocation has been audited for this task.</p>}
        {invocations.length > 0 && <ul className="caps-audit">
          {invocations.map((entry) => <li key={entry.request_id}>
            <code>{short(entry.capability_id ?? "unknown")}</code>
            <span className="caps-pill" data-decision={entry.decision}>{entry.decision}</span>
            <span>{entry.outcome} · {entry.reason_code}</span>
            <span className="caps-sub">{time(entry.timestamp)}</span>
          </li>)}
        </ul>}
      </section>
    </>}

    <section className="caps-panel" aria-label="Clarification inbox">
      <div className="caps-toolbar"><h3>Clarification inbox</h3>
        <span className="caps-note">{records.length} open or answered</span>
      </div>
      <p className="caps-note">
        A typed failure blocks only its affected task. An approved answer records intent and resumes that task.
      </p>
      {view && records.length === 0 && <div className="caps-empty"><h4>No clarifications</h4>
        <p>No human decision is pending for this task.</p>
      </div>}
      <ul className="caps-inbox">
        {records.map((record) => <li key={record.id} data-clarification={record.id}>
          <div className="caps-inbox-head">
            <strong>{record.route}</strong>
            <span className="caps-pill" data-status={record.status}>{record.status}</span>
            <span className="caps-sub">task {short(record.task_id)} · {record.reason_code}</span>
          </div>
          <p className="caps-sub">Recorded {time(record.created_at)} · {record.kind} · seen {record.dedup_count}×</p>
          {record.detail && <p className="caps-detail">{record.detail}</p>}
          {record.status === "answered" && <p className="caps-sub">
            Answered by {record.answer_actor ?? "operator"}: {record.answer}
          </p>}
          {record.status === "open" && <>
            {answerId === record.id ? <form className="caps-answer" onSubmit={(event) => void submitAnswer(event, record)}>
              <label htmlFor={`answer-${record.id}`}>Approved answer</label>
              <textarea id={`answer-${record.id}`} aria-label="Answer clarification" required maxLength={512}
                value={answer} onChange={(event) => setAnswer(event.target.value)} />
              <div className="caps-actions">
                <button type="submit" className="caps-button caps-primary" disabled={answerPending || !answer.trim()}>
                  {answerPending ? "Saving…" : "Approve answer"}
                </button>
                <button type="button" className="caps-button" onClick={() => { setAnswerId(undefined); setAnswer(""); }}>
                  Cancel
                </button>
              </div>
              {answerError && <p className="caps-error" role="alert">{answerError}</p>}
            </form> : <button type="button" className="caps-button caps-primary"
              onClick={() => { setAnswerId(record.id); setAnswer(""); setAnswerError(""); }}>
              Answer clarification
            </button>}
          </>}
        </li>)}
      </ul>
    </section>
  </section>;
}
