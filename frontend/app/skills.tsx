"use client";

import { useEffect, useState, type FormEvent } from "react";
import {
  addSkillSource, rankSkills, readSkillDetail, readSkills, refreshSkillSource, removeSkillSource, selectSkill,
} from "@/lib/client";
import type {
  SkillDetailView, SkillEntry, SkillListView, SkillRankView, SkillSourceView,
} from "@/lib/skills";
import type { Snapshot } from "@/lib/workspace";
import "./skills.css";

type ListResult = { view: SkillListView } | { error: string };
type DetailResult = { view: SkillDetailView } | { error: string };
type RankResult = { view: SkillRankView } | { error: string };
type Provider = "rules" | "ollama" | "cloudflare";

const providerLabels: Record<Provider, string> = {
  rules: "Local keyword rules",
  ollama: "Ollama · local model",
  cloudflare: "Cloudflare Workers AI · hosted",
};

export function Skills({ snapshot }: { snapshot: Snapshot }) {
  const [list, setList] = useState<ListResult>();
  const [revision, setRevision] = useState(0);
  const [detailPath, setDetailPath] = useState<string>();
  const [detail, setDetail] = useState<DetailResult>();
  const [pending, setPending] = useState("");
  const [notice, setNotice] = useState("");
  const [purpose, setPurpose] = useState("Review the enabled skills for this task.");
  const [provider, setProvider] = useState<Provider>("ollama");
  const [rank, setRank] = useState<RankResult>();
  const [sourceKind, setSourceKind] = useState<"folder" | "github">("folder");
  const [sourceLocation, setSourceLocation] = useState("");
  const [sourceBranch, setSourceBranch] = useState("");
  const [sourceSubfolder, setSourceSubfolder] = useState("");
  const [sourcePending, setSourcePending] = useState("");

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

  const view = list && "view" in list ? list.view : undefined;
  const entries = view?.entries ?? [];
  const selected = detail && "view" in detail ? detail.view : undefined;

  useEffect(() => {
    if (view && !view.local_folders_enabled) setSourceKind("github");
  }, [view]);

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
      setRank({ view: await rankSkills(snapshot, {
        purpose, max_selected: 3, hosted: provider === "cloudflare", decision_provider: provider,
      }) });
    } catch (error) {
      setRank({ error: (error as Error).message });
    } finally {
      setPending("");
    }
  }

  async function addSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sourcePending) return;
    setSourcePending("add");
    setNotice("");
    try {
      const updated = await addSkillSource(snapshot, {
        kind: sourceKind, location: sourceLocation.trim(), branch: sourceBranch.trim(),
        subfolder: sourceSubfolder.trim(),
      });
      setList({ view: updated });
      setSourceLocation("");
      setSourceBranch("");
      setSourceSubfolder("");
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setSourcePending("");
    }
  }

  async function refreshSource(source: SkillSourceView) {
    if (sourcePending) return;
    setSourcePending(source.id);
    setNotice("");
    try {
      setList({ view: await refreshSkillSource(snapshot, {
        source_id: source.id, expected_version: source.version,
      }) });
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setSourcePending("");
    }
  }

  async function removeSource(source: SkillSourceView) {
    if (sourcePending) return;
    setSourcePending(source.id);
    setNotice("");
    try {
      setList({ view: await removeSkillSource(snapshot, {
        source_id: source.id, expected_version: source.version,
      }) });
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setSourcePending("");
    }
  }

  return <section className="skills-view" aria-label="Project skills">
    <div className="skills-toolbar">
      <h2>Committed skills</h2>
      <button type="button" className="skills-button" disabled={Boolean(pending)}
        onClick={() => { setRank(undefined); setRevision((value) => value + 1); }}>Refresh skills</button>
    </div>
    <p className="skills-note">
      Instructions come from committed <code>SKILL.md</code> files and approved skill sources.
      Board chat and Codex tasks show which reviewed skills were loaded for this revision.
      Skills provide guidance and cannot grant permissions.
    </p>
    {!list && <div className="skills-empty" role="status"><h3>Loading skills…</h3></div>}
    {list && "error" in list && <div className="skills-empty skills-error" role="alert">
      <h3>Skills unavailable</h3><p>{list.error}</p>
    </div>}
    {view && <>
      <p className="skills-meta" role="status">
        {entries.length} {entries.length === 1 ? "skill" : "skills"} at this revision
        <span>Discovery roots: {view.roots.join(", ")}</span>
      </p>

      <section className="skills-sources" aria-label="External skill sources">
        <div className="skills-toolbar">
          <h3>External sources</h3>
          <span className="skills-meta">{view.sources.length} registered</span>
        </div>
        <p className="skills-note">
          Read public GitHub repositories at a pinned commit or local folders beneath the configured skill roots.
          Source text is bounded, redacted and never executed.
        </p>
        {view.sources.length === 0 && <p className="skills-meta">No external source is registered for this project.</p>}
        {view.sources.length > 0 && <ul className="skills-source-list">
          {view.sources.map((source) => <li key={source.id} className="skills-source-row">
            <div className="skill-identity">
              <strong>{source.kind === "github" ? "GitHub repository" : "Local folder"}</strong>
              <code title={source.location}>{source.location}</code>
              <span className="skill-version">
                {source.kind === "github" && `${source.branch || "default branch"}${source.subfolder ? ` / ${source.subfolder}` : ""} · `}
                revision {source.revision.slice(0, 10)} · v{source.version}
              </span>
              {source.issue && <span className="skills-warning">{source.issue}</span>}
            </div>
            <span className="skill-state" data-enabled={source.available}>
              {source.available ? "Available" : "Unavailable"}
            </span>
            <div className="skill-actions">
              <button type="button" className="skills-button" disabled={Boolean(sourcePending)}
                onClick={() => void refreshSource(source)}>
                {sourcePending === source.id ? "Working…" : "Refresh"}
              </button>
              <button type="button" className="skills-button" disabled={Boolean(sourcePending)}
                onClick={() => void removeSource(source)}>Remove</button>
            </div>
          </li>)}
        </ul>}

        <details className="skills-source-add">
          <summary>Add a source</summary>
          <form className="skills-source-form" onSubmit={addSource}>
            <label>Source type
              <select value={sourceKind} onChange={(event) => setSourceKind(event.target.value as "folder" | "github")}>
                <option value="folder" disabled={!view.local_folders_enabled}>Local folder</option>
                <option value="github">Public GitHub repository</option>
              </select>
            </label>
            <label>{sourceKind === "folder" ? "Absolute folder path" : "Repository URL"}
              <input value={sourceLocation} required maxLength={512}
                placeholder={sourceKind === "folder" ? "C:\\Users\\me\\.agents\\skills" : "https://github.com/owner/repo"}
                onChange={(event) => setSourceLocation(event.target.value)} />
            </label>
            {sourceKind === "github" && <>
              <label>Branch<input value={sourceBranch} maxLength={200} placeholder="main (repository default)"
                onChange={(event) => setSourceBranch(event.target.value)} /></label>
              <label>Subfolder<input value={sourceSubfolder} maxLength={256} placeholder="skills (repository root)"
                onChange={(event) => setSourceSubfolder(event.target.value)} /></label>
            </>}
            {sourceKind === "folder" && !view.local_folders_enabled && <p className="skills-warning" role="status">
              Local folders are disabled on this host. Set <code>GRAPHSYNC_SKILL_ROOTS</code> to allow an absolute root.
            </p>}
            <button type="submit" className="skills-button skills-primary" disabled={Boolean(sourcePending)}>
              {sourcePending === "add" ? "Adding…" : "Add source"}
            </button>
          </form>
        </details>
      </section>

      {entries.length === 0 && <div className="skills-empty"><h3>No project skills</h3>
        <p>Commit a regular <code>SKILL.md</code> under a supported root, or add an external source above.</p>
      </div>}
      {entries.length > 0 && <ul className="skills-list" aria-label="Discovered project skills">
        {entries.map((entry) => <li key={entry.id} className="skill-row">
          <div className="skill-identity">
            <strong>{entry.name}</strong>
            <code title={entry.path}>{entry.path}</code>
            <span className="skill-version">
              v{entry.version} · {entry.content_hash.slice(0, 10)}
              {entry.source_id ? " · external source" : ""}
            </span>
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
      {view.truncated && <p className="skills-warning" role="status">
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
      <label>Decision provider
        <select value={provider} onChange={(event) => setProvider(event.target.value as Provider)}>
          {(Object.keys(providerLabels) as Provider[]).map((value) => <option key={value} value={value}>
            {providerLabels[value]}
          </option>)}
        </select>
      </label>
      <button type="submit" className="skills-button skills-primary" disabled={Boolean(pending)}>
        {pending === "ranking" ? "Ranking…" : "Rank enabled skills"}
      </button>
      <p className="skills-note">
        {provider === "rules" && "Deterministic keyword matching runs offline and never leaves this machine."}
        {provider === "ollama" && "Only bounded labels and opaque IDs are sent to Ollama on 127.0.0.1."}
        {provider === "cloudflare" && "Opt-in hosted routing sends only bounded labels and opaque IDs. No skill body, repository source or secret leaves the backend."}
        {" "}A failed or unconfigured provider falls back locally.
      </p>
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
