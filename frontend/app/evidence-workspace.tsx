"use client";

import type { Snapshot } from "@/lib/workspace";
import type { EvidencePage } from "@/lib/evidence-pages";
import { ArchitectureBrowser } from "./architecture";
import { Decisions, EvidenceSearch } from "./evidence";
import { Verification } from "./verification";
import { Branches } from "./branches";
import { WorkforcePanel } from "./workforce";
import "./evidence.css";

export { evidencePages, type EvidencePage } from "@/lib/evidence-pages";

export function EvidenceWorkspace({ page, snapshot, snapshots, inspect }: {
  page: EvidencePage; snapshot: Snapshot; snapshots: Snapshot[]; inspect: (snapshot: Snapshot) => void;
}) {
  return <div className="evidence-workspace">
    {page === "verification" ? <Verification snapshot={snapshot} snapshots={snapshots}/> :
      page === "workspace" ? <Branches snapshot={snapshot} snapshots={snapshots} inspect={inspect} /> :
      page === "architecture" ? <ArchitectureBrowser snapshot={snapshot} snapshots={snapshots} /> :
      page === "agents" ? <WorkforcePanel snapshot={snapshot} /> :
      page === "decisions" ? <Decisions snapshot={snapshot} /> : <EvidenceSearch snapshot={snapshot} />}
  </div>;
}
