import type { components, paths } from "./api.generated";

type Schema = components["schemas"];

export type ApiError = Schema["ApiError"];
export type Health = paths["/api/v1/health"]["get"]["responses"][200]["content"]["application/json"];
export type Snapshot = Schema["Snapshot"];
export type Task = Schema["Task"];
export type Stage = Schema["Stage"];

export type BoardScope = Pick<Snapshot, "id" | "project_id" | "ref" | "commit_sha">;
export type FixtureProject = {
  project: Schema["Project"];
  name: string;
  initials: string;
  snapshots: Snapshot[];
};
export type FixtureTask = { key: string; task: Task };
export type FixtureBoard = { mode: "fixture"; scope: BoardScope; tasks: FixtureTask[] };

export function shortRef(ref: string): string {
  return ref.replace(/^refs\/heads\//, "");
}
