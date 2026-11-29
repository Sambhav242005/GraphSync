"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { request } from "@/lib/client";
import type { Snapshot } from "@/lib/workspace";
import { api, type Answer, type Comparison, type Focus } from "./studio-data";

function time(ms: number) { return ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms"; }

export function AskKnowledge({ snapshot, focus }: { snapshot: Snapshot; focus: Focus }) {
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [answers, setAnswers] = useState<{ title: string; result: Answer }[]>([]);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const compare = ((event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null)?.value === "compare";
    if (!question.trim() || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setError(""); setAnswers([]); setPending(compare ? "Comparing two runs…" : "Retrieving evidence…");
    const body = { question: question.trim(), snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha,
      history_commit: focus.commit, overlay_hash: focus.overlay ?? undefined, overlay_generation: focus.generation ?? undefined,
      focus_path: focus.path || undefined };
    try {
      if (compare) {
        const pair = await request<Comparison>(api(snapshot, "knowledge/graph/compare"), controller.signal, body);
        if (!controller.signal.aborted) setAnswers([{ title: "Direct model", result: pair.baseline }, { title: "Routed pipeline", result: pair.routed }]);
      } else {
        const answer = await request<Answer>(api(snapshot, "knowledge/graph/ask"), controller.signal, body);
        if (!controller.signal.aborted) setAnswers([{ title: "Answer", result: answer }]);
      }
    } catch (reason) {
      if (!controller.signal.aborted) setError((reason as Error).message);
    } finally {
      if (!controller.signal.aborted) setPending("");
      active.current = null;
    }
  }
  return <section className="studio ask-workbench" aria-label="Ask about this revision">
    <header className="studio-bar"><h2>Ask this revision</h2><code>{focus.overlay ? "Worktree · " : ""}{focus.commit.slice(0, 8)}</code></header>
    <form onSubmit={submit}>
      <label>Question<textarea value={question} maxLength={1800} required rows={2} onChange={e => setQuestion(e.target.value)}
        placeholder="What changed here, and what depends on it?" /></label>
      {focus.path && <p className="studio-caption">Source scope · <code>{focus.path}</code></p>}
      <div className="studio-actions"><button className="primary" disabled={!!pending || !question.trim()} value="ask">Ask Knowledge</button>
        <button disabled={!!pending || !question.trim()} value="compare">Compare runs</button></div>
    </form>
    {pending && <p role="status">{pending}</p>}{error && <p role="alert">{error}</p>}
    <div className="answer-grid">{answers.map(({title, result}) => <AnswerView key={title} title={title} answer={result} />)}</div>
  </section>;
}

function AnswerView({ title, answer }: { title: string; answer: Answer }) {
  const prefix = useId();
  const trace = answer.trace ?? [];
  const modelSteps = trace.filter(step => step.kind === "model");
  const usage = modelSteps.map(step => step.input_tokens == null || step.output_tokens == null ? null : step.input_tokens + step.output_tokens);
  const totalTokens = usage.some(n => n === null) ? "Unreported" : usage.reduce<number>((sum, n) => sum + (n ?? 0), 0);
  const elapsed = Math.max(1, answer.elapsed_ms);
  let cursor = 0;
  return <article className="answer-panel">
    <header className="studio-bar"><h3>{title}</h3><span className="studio-label">{answer.mode}</span></header>
    <dl className="run-metrics"><div><dt>Elapsed</dt><dd>{time(answer.elapsed_ms)}</dd></div>
      <div><dt>Model calls</dt><dd>{modelSteps.length}</dd></div><div><dt>Tool calls</dt><dd>{trace.filter(step => step.kind === "tool").length}</dd></div>
      <div><dt>Tokens</dt><dd>{totalTokens}</dd></div></dl>
    <p className="answer-text">{answer.answer}</p>{answer.unresolved && <p className="studio-caption">{answer.unresolved}</p>}
    <details open><summary>Run trace</summary><ol className="run-trace">{trace.map((step, i) => {
      const start = Math.min(99, cursor / elapsed * 100);
      cursor += step.duration_ms;
      return <li key={i}><div><span>{step.step}</span><small>{step.model ?? step.kind} · {step.status}</small></div>
        <span className="trace-track" aria-hidden="true"><i data-kind={step.kind} style={{ left: start + "%", width: Math.max(1, Math.min(100-start, step.duration_ms / elapsed * 100)) + "%" }} /></span>
        <code>{time(step.duration_ms)}</code></li>;
    })}</ol><small>Cache · {answer.cache_state}</small></details>
    <details><summary>Evidence ({answer.evidence?.length ?? 0})</summary>{answer.evidence?.map(item =>
      <div key={item.id} id={prefix + item.id} className="evidence-entry"><strong>{item.title}</strong><small>{item.id} · {item.source}</small>
        {item.path && <code>{item.path}{item.line ? `:${item.line}` : ""}</code>}<pre>{item.text}</pre></div>)}</details>
  </article>;
}
