/** Wire types come from the generated OpenAPI contracts, not hand-copied mirrors. */

import type { components } from "./api.generated";

type Schema = components["schemas"];

export type SkillId = string;
export type SkillActor = "owner" | "operator";

export type SkillEntry = Schema["SkillEntry"];
export type SkillProviderState = Schema["ProviderState"];
export type SkillListView = Schema["SkillListView"];
export type SkillDetailView = Schema["SkillDetailView"];
export type SkillSelectionView = Schema["SkillSelectionView"];
export type SkillRankView = Schema["SkillRankView"];
export type SkillSourceView = Schema["SkillSourceView"];

/** Scope fields are supplied by the selected branch snapshot in the client, not by callers. */
export type SkillSelectionInput = Omit<
  Schema["SkillSelectionRequest"], "snapshot_id" | "ref" | "commit_sha"
>;
export type SkillRankInput = Omit<Schema["SkillRankRequest"], "snapshot_id" | "ref" | "commit_sha">;

/** External sources are registered per project and refreshed independently of a branch. */
export type SkillSourceInput = Omit<Schema["AddSkillSource"], "snapshot_id" | "ref" | "commit_sha">;
export type SkillSourceChange = Omit<Schema["ChangeSkillSource"], "snapshot_id" | "ref" | "commit_sha">;
