export const evidencePages = {
  workspace: { label: "Branches", title: "Branches",
    description: "Inspect checkouts, compare commits and track changes through local integration." },
  architecture: { label: "Architecture", title: "Living architecture",
    description: "Follow the connections from a system to a feature and its source code." },
  knowledge: { label: "Evidence & SQL", title: "Evidence & SQL",
    description: "Ask about this revision or query the records that support it." },
  verification: { label: "Verification", title: "Verification",
    description: "Inspect build results, test logs and browser captures for this revision." },
  agents: { label: "Workforce", title: "Workforce",
    description: "Follow Codex sessions, inspect the context for each turn and pick up interrupted work." },
  decisions: { label: "Decisions", title: "Decisions",
    description: "Resolve conflicting requirements and record which decisions Codex should follow." },
} as const;

export type EvidencePage = keyof typeof evidencePages;
