import type { FixtureBoard, FixtureProject, FixtureTask, Snapshot, Task } from "./workspace";

const inventory = "a1000000-0000-4000-8000-000000000001";
const storefront = "a1000000-0000-4000-8000-000000000002";
const main = "refs/heads/main";
const feature = "refs/heads/feature/stock-alerts";

function snapshot(
  id: string, project: string, ref: string, commit: string, overlay = false,
): Snapshot {
  return {
    id, project_id: project, ref, commit_sha: commit,
    worktree_id: overlay ? "c1000000-0000-4000-8000-000000000001" : null,
    overlay_hash: overlay ? "a".repeat(64) : null,
    overlay_generation: overlay ? 2 : null,
    graph_revision: overlay ? 3 : 6,
    state: overlay ? "partial" : "ready",
  };
}

const inventoryMain = snapshot(
  "b1000000-0000-4000-8000-000000000001", inventory, main,
  "9fc18bdc72161a2e2b0481ce6b57241d925b10cf",
);
const inventoryFeature = snapshot(
  "b1000000-0000-4000-8000-000000000002", inventory, feature,
  "e1b4ad76c48492628732cc9a7fba46d0ea910518", true,
);
const storefrontMain = snapshot(
  "b1000000-0000-4000-8000-000000000003", storefront, main,
  "4f08a0b9a474c98cc2c7e210a17435a410d5e6be",
);

const projects: FixtureProject[] = [
  {
    project: {
      id: inventory, repo_root: "fixtures/inventory", integration_ref: main, policy_version: 1,
      goal: "Keep inventory accurate and notify operators when stock runs low.",
    },
    name: "Inventory Service", initials: "IS", snapshots: [inventoryMain, inventoryFeature],
  },
  {
    project: {
      id: storefront, repo_root: "fixtures/storefront", integration_ref: main, policy_version: 1,
      goal: "Make checkout reliable and make shipping options easier to understand.",
    },
    name: "Storefront", initials: "SF", snapshots: [storefrontMain],
  },
];

function card(
  source: Snapshot, number: number, title: string, acceptance: string, stage: Task["stage"],
  state: Task["execution_state"], overrides: Partial<Task> = {},
): FixtureTask {
  return {
    key: `GS-${String(number).padStart(3, "0")}`,
    task: {
      id: `d1000000-0000-4000-8000-${String(number).padStart(12, "0")}`,
      project_id: source.project_id, target_ref: source.ref, run_id: null,
      harness: "ollama", title, acceptance: [acceptance], planned_paths: [], dependency_ids: [], owner_id: null,
      stage, execution_state: state, integration_state: "pending", version: 1, blocker: null,
      ...overrides,
    },
  };
}

const boards: Record<string, FixtureTask[]> = {
  [inventoryMain.id]: [
    card(inventoryMain, 24, "Define restock thresholds", "Record thresholds and confirm the alert recipients.", "identify", "ready"),
    card(inventoryMain, 28, "Plan stale SKU cleanup", "List stale SKUs and agree on retention rules.", "identify", "queued"),
    card(inventoryMain, 19, "Implement low-stock alerts", "Send one alert when inventory crosses its threshold.", "build", "running",
      { owner_id: "worker-02", planned_paths: ["inventory/alerts.py"] }),
    card(inventoryMain, 16, "Verify inventory adjustments", "Verify concurrent adjustments preserve the inventory total.", "test", "ready",
      { owner_id: "worker-01", integration_state: "checking" }),
    card(inventoryMain, 21, "Measure stock lookup latency", "Record p95 latency after the lookup changes.", "optimize", "blocked",
      { blocker: "Waiting for a representative fixture dataset." }),
    card(inventoryMain, 12, "Expose stock levels API", "Return location and stock quantity for each available SKU.", "done", "completed",
      { integration_state: "merged" }),
  ],
  [inventoryFeature.id]: [
    card(inventoryFeature, 32, "Add alert retry handling", "Deduplicate retry delivery on a failed notification.", "build", "running",
      { owner_id: "worker-02", planned_paths: ["inventory/notifications.py"] }),
    card(inventoryFeature, 33, "Verify alert deduplication", "A retry with the same key delivers one alert.", "test", "ready",
      { integration_state: "proposed" }),
  ],
  [storefrontMain.id]: [
    card(storefrontMain, 41, "Define shipping estimates", "Show available dates before payment.", "identify", "ready"),
    card(storefrontMain, 42, "Verify checkout recovery", "A declined payment preserves the shopper's cart.", "test", "ready"),
  ],
};

export function fixtureProjects(): FixtureProject[] {
  return process.env.NODE_ENV === "development" && process.env.GRAPHSYNC_FIXTURES === "1"
    ? projects
    : [];
}

export function fixtureBoard(projectId: string, id: string | null, ref: string | null, commit: string | null): FixtureBoard | null {
  const source = fixtureProjects().find(({ project }) => project.id === projectId)?.snapshots
    .find((item) => item.id === id && item.ref === ref && item.commit_sha === commit);
  if (!source) return null;
  const { project_id, ref: snapshotRef, commit_sha } = source;
  return {
    mode: "fixture",
    scope: { id: source.id, project_id, ref: snapshotRef, commit_sha },
    tasks: boards[source.id],
  };
}
