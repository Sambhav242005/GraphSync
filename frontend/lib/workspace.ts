import type { components, paths } from "./api.generated";

type Schema = components["schemas"];

export type ApiError = Schema["ApiError"];
export type Health = paths["/api/v1/health"]["get"]["responses"][200]["content"]["application/json"];
export type Snapshot = Schema["Snapshot"];
export type Task = Schema["Task"];
export type Stage = Schema["Stage"];
export type Project = Schema["Project"];
export type WorkspaceMode = "fixture" | "live";

export type BoardScope = Pick<Snapshot, "id" | "project_id" | "ref" | "commit_sha">;
export type WorkspaceProject = {
  project: Project;
  name: string;
  initials: string;
  snapshots: Snapshot[];
  checkoutDirty?: boolean;
};
export type FixtureProject = WorkspaceProject;
export type BoardTask = { key: string; task: Task };
export type FixtureTask = BoardTask;
export type FixtureBoard = { mode: "fixture"; scope: BoardScope; tasks: BoardTask[] };
export type LiveBoard = Schema["Board"];
export type WorkspaceEvent = Schema["Event"];
export type BranchInventory = Schema["BranchList"];
export type ProjectRegistration = Schema["ProjectRegistration"];
export type TaskActionInput = Schema["TaskAction"];
export type TaskAction = TaskActionInput["action"];

export type GraphNode = Schema["GraphNode"];
export type GraphEdge = Schema["GraphEdge"];
export type GraphSnapshot = Schema["GraphView"];

export const projectIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function shortRef(ref: string): string {
  return ref.replace(/^refs\/heads\//, "");
}
