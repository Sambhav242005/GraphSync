"use client";

import { useEffect, useState, type FormEvent } from "react";
import { rankSkills, readSkillDetail, readSkills, selectSkill } from "@/lib/client";
import type { SkillDetailView, SkillEntry, SkillListView, SkillRankView } from "@/lib/skills";
import type { Snapshot } from "@/lib/workspace";
import "./skills.css";

type ListResult = { view: SkillListView } | { error: string };
type DetailResult = { view: SkillDetailView } | { error: string };
type RankResult = { view: SkillRankView } | { error: string };

export function Skills({ snapshot }: { snapshot: Snapshot }) {
  const [list, setList] = useState<ListResult>();
  const [revision, setRevision] = useState(0);
  const [detailPath, setDetailPath] = useState<string>();
  const [detail, setDetail] = useState<DetailResult>();
  const [pending, setPending] = useState("");
  const [notice, setNotice] = useState("");
  const [purpose, setPurpose] = useState("Review the enabled skills for this task.");
  const [hosted, setHosted] = useState(false);
  const [rank, setRank] = useState<RankResult>();

  useEffect(() => {
    const controller = new AbortController();
    readSkills(snapshot, controller.signal)
      .then((view) => {
        if (!controller.signal.aborted) setList({ view });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setList({ error: error.message });
      });
    return () => controller.abort();
  }, [snapshot, revision]);

  useEffect(() => {
    if (!detailPath) {
      setDetail(undefined);
      return;
    }
    const controller = new AbortController();
    readSkillDetail(snapshot, detailPath, controller.signal)
      .then((view) => {
        if (!controller.signal.aborted) setDetail({ view });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setDetail({ error: error.message });
      });
    return () => controller.abort();
  }, [detailPath, snapshot, revision]);

  async function decide(entry: SkillEntry, enabled: boolean) {
    if (pending) return;
    setPending(entry.path);
    setNotice("");
    try {
      await selectSkill(snapshot, {
        path: entry.path, expected_version: entry.selection_version,
        expected_content_hash: entry.content_hash, enabled,
      });
      setRevision((value) => value + 1);
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setPending("");
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    setPending("ranking");
    setRank(undefined);
    setNotice("");
    try {
      setRank({ view: await rankSkills(snapshot, { purpose, max_selected: 3, hosted }) });
    } catch (error) {
      setRank({ error: (error as Error).message });
    } finally {
      setPending("");
    }
  }

  const entries = list && "view" in list ? list.view.entries : [];
  const selected = detail && "view" in detail ? detail.view : undefined;

  return <section className="skills-view" aria-label="Project skills">
    <div className="skills-toolbar">
      <h2>Committed skills</h2>
      <button type="button" className="skills-button" disabled={Boolean(pending)}
        onClick={() => { setRank(undefined); setRevision((value) => value + 1); }}>Refresh skills</button>
    </div>
    <p className="skills-note">
      Instructions are discovered from committed <code>SKILL.md</code> files. Codex repository runs and board chat
      load up to six enabled, unchanged skills on this branch. Sensitive or truncated instructions are skipped.
      Skills provide guidance and cannot grant permissions.
    </p>
    {!list && <div className="skills-empty" role="status"><h3>Loading skills…</h3></div>}
    {list && "error" in list && <div className="skills-empty skills-error" role="alert">
      <h3>Skills unavailable</h3><p>{list.error}</p>
    </div>}
    {list && "view" in list && <>
      <p className="skills-meta" role="status">
        {entries.length} {entries.length === 1 ? "skill" : "skills"} at this revision
        <span>Discovery roots: {list.view.roots.join(", ")}</span>
      </p>
      {entries.length === 0 && <div className="skills-empty"><h3>No project skills</h3>
        <p>Commit a regular <code>SKILL.md</code> under a supported root to see it here.</p>
      </div>}
      {entries.length > 0 && <ul className="skills-list" aria-label="Discovered project skills">
        {entries.map((entry) => <li key={entry.id} className="skill-row">
          <div className="skill-identity">
            <strong>{entry.name}</strong>
            <code title={entry.path}>{entry.path}</code>
            <span className="skill-version">v{entry.version} · {entry.content_hash.slice(0, 10)}</span>
          </div>
          <span className="skill-state" data-enabled={entry.enabled} data-stale={entry.review_required}>
            {entry.review_required ? "Review required" : entry.enabled ? "Enabled" : "Disabled"}
          </span>
          <div className="skill-actions">
            <button type="button" className="skills-button"
              aria-expanded={detailPath === entry.path}
              onClick={() => setDetailPath(detailPath === entry.path ? undefined : entry.path)}>
              {detailPath === entry.path ? "Close excerpt" : "Review"}
            </button>
            {!entry.review_required && <button type="button" className="skills-button"
              disabled={Boolean(pending)}
              aria-label={`${entry.enabled ? "Disable" : "Enable"} ${entry.name}`}
              onClick={() => decide(entry, !entry.enabled)}>
              {entry.enabled ? "Disable" : "Enable"}
            </button>}
          </div>
        </li>)}
      </ul>}
      {list.view.truncated && <p className="skills-warning" role="status">
        Discovery stopped at its configured limit. Only bounded, regular skill files are listed.
      </p>}
    </>}

    {detailPath && <aside className="skills-detail" aria-label="Skill instruction excerpt">
      <div className="skills-detail-head">
        <h3>{selected?.entry.name ?? detailPath}</h3>
        {detail && "error" in detail && <p role="alert">{detail.error}</p>}
      </div>
      {selected && <>
        <p className="skills-detail-meta">
          <code>{selected.entry.path}</code> · {selected.entry.content_hash.slice(0, 12)}
          {selected.redacted && <span>Credentials masked</span>}
        </p>
        <pre aria-label="Redacted skill excerpt">{selected.excerpt}</pre>
        {selected.truncated && <p className="skills-warning">Excerpt truncated at the bounded limit.</p>}
        {selected.entry.review_required && <button type="button" className="skills-button skills-primary"
          disabled={Boolean(pending)} onClick={() => decide(selected.entry, true)}>
          Confirm current revision
        </button>}
      </>}
    </aside>}

    <form className="skills-rank" onSubmit={submit}>
      <h3>Advisory ranking</h3>
      <label>Task purpose
        <input value={purpose} maxLength={256} required onChange={(event) => setPurpose(event.target.value)} />
      </label>
      <label className="skills-check">
        <input type="checkbox" checked={hosted} onChange={(event) => setHosted(event.target.checked)} />
        Ask Cloudflare Workers AI (opt-in System 1)
      </label>
      <button type="submit" className="skills-button skills-primary" disabled={Boolean(pending)}>
        {pending === "ranking" ? "Ranking…" : "Rank enabled skills"}
      </button>
      <p className="skills-note">Only bounded public metadata and opaque IDs leave the backend. No skill body,
        repository source or secret is sent. A failed or unconfigured provider falls back locally.</p>
    </form>

    {notice && <p className="skills-error" role="alert">{notice}</p>}
    {rank && "error" in rank && <div className="skills-empty skills-error" role="alert">
      <h3>Ranking unavailable</h3><p>{rank.error}</p>
    </div>}
    {rank && "view" in rank && <div className="skills-result" role="status">
      <strong>{rank.view.provider.source} · {rank.view.provider.state}</strong>
      <span>{rank.view.mode} · {rank.view.reason_code} · {rank.view.candidates} eligible</span>
      {rank.view.provider.model && <span>Model {rank.view.provider.model}</span>}
      {rank.view.selected_paths.length > 0 && <ul aria-label="Ranked skills">
        {rank.view.selected_paths.map((path) => <li key={path}><code>{path}</code></li>)}
      </ul>}
      {rank.view.selected_paths.length === 0 && <p>No enabled skill was selected.</p>}
    </div>}
  </section>;
}
