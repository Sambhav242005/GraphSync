export const studioPages = {
  "feature-map": { title: "Feature map", description: "Explore the features the local model inferred and inspect their implementation." },
  changes: { title: "Changes", description: "Follow Git history and worktree edits to their evidence." },
  map: { title: "Knowledge map", description: "Explore features, source relationships, and the evidence behind each inference." },
  ask: { title: "Ask Knowledge", description: "Ask about this revision and inspect the sources used to answer." },
  models: { title: "Local models", description: "Inspect the Ollama models available to this workspace." },
} as const;

export type StudioView = keyof typeof studioPages;
