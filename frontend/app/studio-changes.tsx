"use client";

import { useState } from "react";
import Link from "next/link";
import { shortRef, type Snapshot } from "@/lib/workspace";
import { api, query, useResource, type Detail, type Timeline } from "./studio-data";
import { AskKnowledge } from "./studio-ask";

const colors = ["var(--accent-text)", "var(--success)", "var(--warning)", "var(--running)", "var(--danger)"];
type Lane = { sha: string; color: string };
type Segment = { from: number; to: number; color: string };

// Each active lane waits for a parent. Converging lines share the parent's lane.
export function layoutCommits(commits: Timeline["commits"]) {
  let lanes: Lane[] = [];
  let nextColor = 0;
  return commits.map(commit => {
    let column = lanes.findIndex(lane => lane.sha === commit.sha);
    const fresh = column === -1;
    if (fresh) {
      column = lanes.length;
      lanes.push({ sha: commit.sha, color: colors[nextColor++ % colors.length] });
    }
    const before = lanes.slice();
    const color = before[column].color;
    lanes = before.filter(lane => lane.sha !== commit.sha);
    let insertion = column;
    for (const [i, sha] of commit.parents.entries()) {
      if (!lanes.some(lane => lane.sha === sha)) {
        lanes.splice(insertion++, 0, { sha, color: i === 0 ? color : colors[nextColor++ % colors.length] });
      }
    }
    const segments: Segment[] = [];
    for (const [i, lane] of before.entries()) {
      if (i !== column) segments.push({ from: i, to: lanes.findIndex(l => l.sha === lane.sha), color: lane.color });
    }
    for (const sha of commit.parents) {
      const target = lanes.findIndex(lane => lane.sha === sha);
      segments.push({ from: column, to: target, color: lanes[target].color });
    }
    return { commit, column, color, segments, fresh, before, width: Math.max(before.length, lanes.length) };
  });
}

function Rail({ row, width }: { row: ReturnType<typeof layoutCommits>[number]; width: number }) {
  const x = (i: number) => 12 + i * 14;
  return <svg className="history-rail" width={width} height="54" aria-hidden="true">
    {row.before.map((lane, i) => !(row.fresh && i === row.column) &&
      <path key={lane.sha} d={`M${x(i)},0 V27`} stroke={lane.color} />)}
    {row.segments.map((s, i) => <path key={i} d={`M${x(s.from)},27 C${x(s.from)},42 ${x(s.to)},39 ${x(s.to)},54`} stroke={s.color} />)}
    <circle cx={x(row.column)} cy="27" r={row.commit.parents.length > 1 ? 6 : 4.5} fill="var(--panel)" stroke={row.color} strokeWidth="3"/>
  </svg>;
}

export function Changes({ snapshot, timeline, task }: { snapshot: Snapshot; timeline: Timeline; task: string | null }) {
  const [selected, setSelected] = useState<string>("head");
  const overlay = selected === "worktree" ? timeline.overlay : undefined;
  const commit = timeline.commits.find(c => c.sha === selected) ?? timeline.commits.find(c => c.sha === timeline.head);
  const sha = overlay?.base_sha || commit?.sha || timeline.head;
  const rows = layoutCommits(timeline.commits);
  const width = 26 + Math.max(1, ...rows.map(r => r.width)) * 14;
  return <div className="studio-split">
    <section className="studio timeline-panel" aria-label="Branch history">
      <div className="studio-bar"><h2>Branch history</h2><span>{timeline.commits.length} commits</span></div>
      <div className="lane-legend"><i />{shortRef(timeline.ref)}</div>
      {task && <p className="studio-caption">Opened from task <code>{task.slice(0, 8)}</code></p>}
      {timeline.overlay && <button className="commit-row overlay-row" aria-pressed={!!overlay} onClick={() => setSelected("worktree")}>
        <span className="overlay-dot" aria-hidden="true"/><span><strong>Working tree</strong><small>{timeline.overlay.paths.length} changed paths · generation {timeline.overlay.generation}</small></span></button>}
      <div className="lane-list">{rows.map(row => <button key={row.commit.sha} className="commit-row"
        aria-pressed={!overlay && sha === row.commit.sha} onClick={() => setSelected(row.commit.sha)}>
        <Rail row={row} width={width}/><span><strong>{row.commit.subject || "(Untitled commit)"}</strong>
          <small><code>{row.commit.sha.slice(0, 7)}</code> · {row.commit.author}{row.commit.refs.map(ref => " · " + shortRef(ref))}</small></span>
      </button>)}</div>
      {timeline.truncated && <p className="studio-caption">Showing a bounded history window.</p>}
      {!rows.length && <p>No commits in this view.</p>}
    </section>
    <div className="studio-inspector"><ChangeInspector key={sha + (overlay?.content_hash ?? "")} snapshot={snapshot} sha={sha}
      overlay={overlay?.content_hash} generation={overlay?.generation} parents={overlay ? [] : commit?.parents ?? []} /></div>
  </div>;
}

function ChangeInspector({ snapshot, sha, parents, overlay, generation }: {
  snapshot: Snapshot; sha: string; parents: string[]; overlay?: string; generation?: number;
}) {
  const [parent, setParent] = useState(parents[0]);
  const [focusPath, setFocusPath] = useState("");
  const state = useResource<Detail>(query(api(snapshot, "changes/detail"), { ref: snapshot.ref, commit: sha, overlay, parent }));
  const detail = state?.data;
  return <>
    <section className="studio diff-inspector" aria-label="Change inspector"><header className="studio-bar"><h2>Change inspector</h2><code>{sha.slice(0, 8)}</code></header>
      {parents.length > 1 && <label>Compare with parent<select value={parent} onChange={e => setParent(e.target.value)}>
        {parents.map(p => <option key={p} value={p}>{p.slice(0, 12)}</option>)}</select></label>}
      {!state && <p role="status">Loading diff…</p>}{state?.error && <p role="alert">{state.error}</p>}
      {detail && <>
        <dl className="detail-meta">
          <div><dt>Revision</dt><dd>{overlay ? "Provisional worktree" : "Committed"}</dd></div>
          <div><dt>Model attribution</dt><dd>{detail.model || "No recorded model operation"}</dd></div>
          {detail.task_id && <div><dt>Task</dt><dd>{detail.task_id}</dd></div>}
          {detail.attempt_id && <div><dt>Attempt</dt><dd>{detail.attempt_id}</dd></div>}
        </dl>
        <details open><summary>Changed paths ({detail.paths.length})</summary><ul className="path-list">{detail.paths.map(path => <li key={path}><code>{path}</code></li>)}</ul></details>
        <details open><summary>Diff</summary><pre className="diff-lines" tabIndex={0} aria-label="Selected change diff">{detail.patch.split("\n").map((line, i) =>
          <span key={i} data-sign={line.startsWith("+") ? "+" : line.startsWith("-") ? "-" : ""}>{line + "\n"}</span>)}</pre></details>
        {detail.truncated && <p className="studio-caption">Diff output is limited.</p>}
        <h3>Knowledge delta</h3>
        <Delta detail={detail} />
        <Link className="studio-link" href={query(`/projects/${snapshot.project_id}/map`, { ref: snapshot.ref, commit: sha, overlay })}>Explore this revision in Knowledge map →</Link>
        {detail.paths.length > 0 && <label>Question scope<select value={focusPath} onChange={e => setFocusPath(e.target.value)}>
          <option value="">Entire revision</option>{detail.paths.map(p => <option key={p}>{p}</option>)}</select></label>}
      </>}
    </section>
    {detail && <AskKnowledge key={sha + parent + focusPath} snapshot={snapshot} focus={{ commit: sha, overlay, generation, path: focusPath }} />}
  </>;
}

function Delta({ detail }: { detail: Detail }) {
  if (!detail.compared) return <p className="studio-caption">A graph comparison is pending for these revisions.</p>;
  return <div className="change-delta">{(["added", "changed", "removed"] as const).map(key =>
    <details key={key}><summary>{detail.delta[key].length} {key}</summary>
      <ul>{detail.delta[key].map(value => <li key={value}>{value}</li>)}</ul></details>)}</div>;
}
