"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import type { Snapshot } from "@/lib/workspace";
import { api, query, useResource, type Models, type Timeline } from "./studio-data";
import { AskKnowledge } from "./studio-ask";
import { FeatureMap } from "./feature-map";
import { Changes } from "./studio-changes";
import { SemanticMap } from "./studio-map";
import "./studio.css";

export const studioPages = {
  "feature-map": { title: "Feature map", description: "Explore the features the local model inferred and inspect their implementation." },
  changes: { title: "Changes", description: "Follow Git history and worktree edits to their evidence." },
  map: { title: "Knowledge map", description: "Explore features, source relationships, and the evidence behind each inference." },
  ask: { title: "Ask Knowledge", description: "Ask about this revision and inspect the sources used to answer." },
  models: { title: "Local models", description: "Inspect the Ollama models available to this workspace." },
} as const;

export type StudioView = keyof typeof studioPages;

export function Studio({ view, snapshot, onHeadChange }: { view: StudioView; snapshot: Snapshot; onHeadChange: () => void }) {
  const params = useSearchParams();
  const live = view === "changes" || view === "map";
  const timeline = useResource<Timeline>(live ? query(api(snapshot, "changes"), { ref: snapshot.ref }) : undefined, 4500);
  const head = timeline?.data?.head;
  useEffect(() => {
    if (head && head !== snapshot.commit_sha) onHeadChange();
  }, [head, snapshot.commit_sha, onHeadChange]);
  if (view === "feature-map") return <FeatureMap key={snapshot.ref + snapshot.commit_sha} snapshot={snapshot} />;
  if (view === "models") return <LocalModels />;
  if (view === "ask") return <AskKnowledge snapshot={snapshot} focus={{ commit: snapshot.commit_sha }} />;
  if (timeline?.error) return <p className="studio-notice" role="alert">{timeline.error}</p>;
  if (!timeline?.data || head !== snapshot.commit_sha) return <p className="studio-notice" role="status">Reading branch history…</p>;
  if (view === "changes") return <Changes snapshot={snapshot} timeline={timeline.data} task={params.get("task")} />;
  return <SemanticMap snapshot={snapshot} timeline={timeline.data} />;
}

function LocalModels() {
  const [probe, setProbe] = useState(0);
  const state = useResource<Models>("/api/workspace/models/local", 0, probe);
  return <section className="studio">
    <header className="studio-bar"><h2>Ollama providers</h2><button onClick={() => setProbe(x => x + 1)}>Check availability</button></header>
    {state?.error && <p role="alert">{state.error}</p>}
    {!state && <p role="status">Checking the local service…</p>}
    <div className="model-grid">{state?.data?.models.map(model => <article className="model-card" key={model.role}>
      <span className="studio-label">{model.role}</span><h3>{model.tag}</h3>
      <dl><div><dt>Health</dt><dd>{model.health}</dd></div><div><dt>Parameters</dt><dd>{model.size || "Unreported"}</dd></div>
        <div><dt>Digest</dt><dd><code>{model.digest || "Unavailable"}</code></dd></div>
        <div><dt>Last check</dt><dd>{model.last_probe ? new Date(model.last_probe).toLocaleString() : "Unavailable"}</dd></div></dl>
    </article>)}</div>
  </section>;
}
