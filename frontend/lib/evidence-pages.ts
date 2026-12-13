export const evidencePages = {
  architecture: { label: "Architecture", title: "Living architecture",
    description: "Follow the connections from a system to a feature and its source code." },
  knowledge: { label: "Evidence & SQL", title: "Evidence & SQL",
    description: "Ask about this revision or query the records that support it." },
  decisions: { label: "Decisions", title: "Decisions",
    description: "Resolve conflicting requirements and record which decisions Codex should follow." },
} as const;

export type EvidencePage = keyof typeof evidencePages;
