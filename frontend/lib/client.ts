import type {
  ApiError, BoardScope, BoardTask, BranchInventory, FixtureBoard, GraphSnapshot, Health, LiveBoard, Project,
  ProjectRegistration, Task, TaskActionInput, WorkspaceMode,
} from "./workspace";
import type { components } from "./api.generated";
import type {
  SkillDetailView, SkillListView, SkillRankInput, SkillRankView,
  SkillSelectionInput, SkillSelectionView, SkillSourceChange, SkillSourceInput,
} from "./skills";

export class WorkspaceError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
  }
}

export async function request<T>(path: string, signal?: AbortSignal, body?: object,
  method: "POST" | "PATCH" = "POST", headers?: Record<string, string>): Promise<T> {
  const response = await fetch(path, {
    signal,
    cache: "no-store",
    ...(body && { method, headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const problem: Partial<ApiError> = await response.json().catch(() => ({}));
    const message = typeof problem?.message === "string"
      ? problem.message
      : "The workspace request failed.";
    throw new WorkspaceError(response.status, message, problem?.code);
  }
  return response.json();
}

export function readHealth(signal: AbortSignal) {
  return request<Health>("/api/health", signal);
}

export function readProjects(signal: AbortSignal) {
  return request<Project[]>("/api/workspace/projects", signal);
}

export function registerProject(input: ProjectRegistration) {
  return request<Project>("/api/workspace/projects", undefined, input);
}

export function cloneProject(input: components["schemas"]["ProjectClone"]) {
  return request<Project>("/api/workspace/projects/clone", undefined, input);
}

function projectPath(id: string): string {
  return `/api/workspace/projects/${encodeURIComponent(id)}`;
}

type Plan = components["schemas"]["Plan"];
type PlanDraft = components["schemas"]["PlanDraft"];

export function plansFor(projectId: string) {
  const api = projectPath(projectId);
  const url = `${api}/plans`;
  const planUrl = (id: string) => `${url}/${encodeURIComponent(id)}`;
  return {
    list: (signal: AbortSignal) => request<Plan[]>(url, signal),
    save: (draft: PlanDraft, previous?: Plan) => previous
      ? request<Plan>(planUrl(previous.id), undefined, { draft, expected_version: previous.version }, "PATCH")
      : request<Plan>(url, undefined, draft),
    approve: (plan: Plan) => request<Plan>(`${planUrl(plan.id)}/approve`, undefined, { expected_version: plan.version }),
    start: (plan: Plan) => request<components["schemas"]["StartedRun"]>(`${api}/runs`, undefined,
        { plan_id: plan.id, expected_version: plan.version }, "POST",
        { "Idempotency-Key": `workspace-${plan.id}-${plan.version}` }),
  };
}

export function readBranches(id: string, signal: AbortSignal) {
  return request<BranchInventory>(`${projectPath(id)}/branches`, signal);
}

export function applyTaskAction(projectId: string, taskId: string, input: TaskActionInput) {
  return request<Task>(`${projectPath(projectId)}/tasks/${encodeURIComponent(taskId)}/actions`, undefined, input);
}

function scopeQuery(scope: BoardScope): URLSearchParams {
  return new URLSearchParams({
    snapshot: scope.id, ref: scope.ref, commit: scope.commit_sha,
  });
}

export async function readGraph(scope: BoardScope, signal: AbortSignal) {
  const endpoint = `${projectPath(scope.project_id)}/knowledge/graph?${scopeQuery(scope)}`;
  return assertGraphScope(await request<GraphSnapshot>(endpoint, signal), scope);
}

export async function indexGraph(scope: BoardScope, signal?: AbortSignal) {
  const endpoint = `${projectPath(scope.project_id)}/knowledge/graph/index`;
  const result = await request<GraphSnapshot>(endpoint, signal, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha,
  });
  return assertGraphScope(result, scope);
}

export async function readGraphSource(scope: BoardScope, evidenceId: string, signal: AbortSignal) {
  const query = scopeQuery(scope);
  query.set("evidence", evidenceId);
  const result = await request<components["schemas"]["GraphSourceView"]>(
    `${projectPath(scope.project_id)}/knowledge/graph/source?${query}`, signal);
  if (!sameScope(result?.scope, scope) || result.evidence?.id !== evidenceId ||
      result.evidence.snapshot_id !== scope.id || result.evidence.project_id !== scope.project_id) {
    throw new WorkspaceError(409, "The source response did not match the selected evidence.");
  }
  return result;
}

export async function previewGraphEdit(scope: BoardScope, evidenceId: string, hash: string, replacement: string,
  signal: AbortSignal) {
  const result = await request<components["schemas"]["GraphEditPreview"]>(
    `${projectPath(scope.project_id)}/knowledge/graph/edits/preview`, signal,
    { snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, evidence_id: evidenceId,
      expected_content_hash: hash, replacement } satisfies components["schemas"]["GraphEditPreviewRequest"]);
  if (!sameScope(result?.scope, scope) || result.evidence_id !== evidenceId) {
    throw new WorkspaceError(409, "The preview did not match the selected evidence.");
  }
  return result;
}

export async function commitGraphEdit(scope: BoardScope, evidenceId: string, hash: string, replacement: string,
  previewHash: string, signal: AbortSignal) {
  const input: components["schemas"]["GraphEditCommitRequest"] = {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, evidence_id: evidenceId,
    expected_content_hash: hash, replacement, expected_preview_hash: previewHash, approve: true,
  };
  const result = await request<components["schemas"]["GraphEditCommitResult"]>(
    `${projectPath(scope.project_id)}/knowledge/graph/edits/commit`, signal, input);
  if (!sameScope(result?.scope, scope) || result.preview_hash !== previewHash) {
    throw new WorkspaceError(409, "The branch response did not match the approved preview.");
  }
  return result;
}

export async function pushGraphOverlay(scope: BoardScope, evidenceId: string, hash: string, replacement: string,
  signal: AbortSignal, session?: { session_id: string; generation: number }) {
  const endpoint = `${projectPath(scope.project_id)}/knowledge/graph/overlays`;
  const result = await request<components["schemas"]["GraphOverlayView"]>(
    session ? `${endpoint}/${encodeURIComponent(session.session_id)}` : endpoint, signal,
    { snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, evidence_id: evidenceId,
      expected_content_hash: hash, replacement, ...(session && { expected_generation: session.generation }) });
  if (!sameScope(result?.scope, scope) || result.evidence_id !== evidenceId ||
      (session && (result.session_id !== session.session_id || result.generation !== session.generation + 1))) {
    throw new WorkspaceError(409, "The overlay response did not match the selected session.");
  }
  return result;
}

export async function searchGraph(scope: BoardScope, query: string, hosted: boolean, signal: AbortSignal) {
  const input: components["schemas"]["GraphSearchRequest"] = {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, query, hosted, limit: 12,
  };
  const result = await request<components["schemas"]["GraphSearchView"]>(
    `${projectPath(scope.project_id)}/knowledge/graph/search`, signal, input);
  if (!sameScope(result?.scope, scope) || !Array.isArray(result.hits) || result.hits.some(({ node }) =>
    node.evidence?.snapshot_id !== scope.id || node.evidence.project_id !== scope.project_id)) {
    throw new WorkspaceError(409, "The search response did not match the selected branch revision.");
  }
  return result;
}

function skillsUrl(scope: BoardScope): string {
  return `${projectPath(scope.project_id)}/skills`;
}

export async function readSkills(scope: BoardScope, signal: AbortSignal) {
  const view = await request<SkillListView>(`${skillsUrl(scope)}?${scopeQuery(scope)}`, signal);
  if (!sameScope(view?.scope, scope) || !Array.isArray(view.entries)) {
    throw new WorkspaceError(409, "The skill list did not match the selected branch revision.");
  }
  return view;
}

export async function readSkillDetail(scope: BoardScope, path: string, signal: AbortSignal) {
  const query = scopeQuery(scope);
  query.set("path", path);
  const view = await request<SkillDetailView>(`${skillsUrl(scope)}/detail?${query}`, signal);
  if (!sameScope(view?.scope, scope) || view.entry?.path !== path) {
    throw new WorkspaceError(409, "The skill detail did not match the selected path.");
  }
  return view;
}

export async function selectSkill(scope: BoardScope, input: SkillSelectionInput) {
  const view = await request<SkillSelectionView>(`${skillsUrl(scope)}/selection`, undefined, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, ...input,
  });
  if (!sameScope(view?.scope, scope) || view.entry?.path !== input.path) {
    throw new WorkspaceError(409, "The selection response did not match the selected skill.");
  }
  return view;
}

export async function rankSkills(scope: BoardScope, input: SkillRankInput) {
  const view = await request<SkillRankView>(`${skillsUrl(scope)}/rank`, undefined, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, ...input,
  });
  if (!sameScope(view?.scope, scope) || !Array.isArray(view.selected_paths) ||
      view.selected_paths.some((path) => !/^[^\s]+$/.test(path))) {
    throw new WorkspaceError(409, "The ranking response did not match the selected branch revision.");
  }
  return view;
}

export async function addSkillSource(scope: BoardScope, input: SkillSourceInput) {
  const view = await request<SkillListView>(`${skillsUrl(scope)}/sources`, undefined, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, ...input,
  });
  if (!sameScope(view?.scope, scope) || !Array.isArray(view.sources)) {
    throw new WorkspaceError(409, "The source response did not match the selected branch revision.");
  }
  return view;
}

export async function refreshSkillSource(scope: BoardScope, input: SkillSourceChange) {
  const view = await request<SkillListView>(`${skillsUrl(scope)}/sources/refresh`, undefined, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, ...input,
  });
  if (!sameScope(view?.scope, scope) || !Array.isArray(view.sources)) {
    throw new WorkspaceError(409, "The refreshed source did not match the selected branch revision.");
  }
  return view;
}

export async function removeSkillSource(scope: BoardScope, input: SkillSourceChange) {
  const view = await request<SkillListView>(`${skillsUrl(scope)}/sources/remove`, undefined, {
    snapshot_id: scope.id, ref: scope.ref, commit_sha: scope.commit_sha, ...input,
  });
  if (!sameScope(view?.scope, scope) || !Array.isArray(view.sources)) {
    throw new WorkspaceError(409, "The source response did not match the selected branch revision.");
  }
  return view;
}

function sameScope(received: BoardScope | undefined, expected: BoardScope): boolean {
  return received?.id === expected.id && received.project_id === expected.project_id &&
    received.ref === expected.ref && received.commit_sha === expected.commit_sha;
}

function assertGraphScope(graph: GraphSnapshot, scope: BoardScope): GraphSnapshot {
  if (!sameScope(graph?.scope, scope) || !Array.isArray(graph.nodes) || !Array.isArray(graph.edges) ||
      graph.nodes.some(({ evidence }) => evidence && (evidence.project_id !== scope.project_id || evidence.snapshot_id !== scope.id)) ||
      graph.edges.some(({ evidence }) => evidence?.project_id !== scope.project_id || evidence.snapshot_id !== scope.id)) {
    throw new WorkspaceError(409, "The graph response did not match the selected branch revision.");
  }
  return graph;
}

export function openBoardEvents(scope: BoardScope) {
  return new EventSource(`${projectPath(scope.project_id)}/events?${scopeQuery(scope)}`);
}

export function parseBoardSnapshot(data: string, scope: BoardScope) {
  return boardTasks(JSON.parse(data) as LiveBoard, "live", scope);
}

export async function readBoard(mode: WorkspaceMode, scope: BoardScope, signal: AbortSignal): Promise<BoardTask[]> {
  const path = mode === "fixture" ? `/api/fixtures/projects/${encodeURIComponent(scope.project_id)}/board` :
    `${projectPath(scope.project_id)}/tasks`;
  const board = await request<FixtureBoard | LiveBoard>(`${path}?${scopeQuery(scope)}`, signal);
  return boardTasks(board, mode, scope);
}

function boardTasks(board: FixtureBoard | LiveBoard, mode: WorkspaceMode, scope: BoardScope): BoardTask[] {
  if (board?.mode !== mode || board.scope?.id !== scope.id ||
      board.scope.project_id !== scope.project_id || board.scope.ref !== scope.ref ||
      board.scope.commit_sha !== scope.commit_sha || !Array.isArray(board.tasks)) {
    throw new WorkspaceError(409, "The response did not match the requested snapshot.");
  }
  if (board.mode === "fixture") return board.tasks;
  if (board.tasks.some((task) => task.project_id !== scope.project_id || task.target_ref !== scope.ref)) {
    throw new WorkspaceError(409, "The response contained tasks outside the requested branch.");
  }
  return board.tasks.map((task) => ({ key: task.id.slice(0, 8), task }));
}

export function workerAccess(project: string, input: components["schemas"]["AccessCommand"], signal?: AbortSignal) {
  return request<components["schemas"]["AccessView"]>(projectPath(project) + "/access", signal, input);
}

export function workerQueue(project: string, input: components["schemas"]["QueueCommand"], signal?: AbortSignal) {
  return request<components["schemas"]["QueueView"]>(`${projectPath(project)}/workers`, signal, input);
}

export function harnessCommand(project: string, task: string, input: components["schemas"]["HarnessCommand"]) {
  return request<components["schemas"]["HarnessResult"]>(
    `${projectPath(project)}/tasks/${encodeURIComponent(task)}/harness`, undefined, input,
  );
}

export function boardChat(project: string, input: components["schemas"]["Conversation"]) {
  return request<components["schemas"]["ChatResult"]>(`${projectPath(project)}/chat`, undefined, input);
}

type EvidenceApi = components["schemas"];
type EvidenceMethods = {
  architecture: [EvidenceApi["ArchitectureRequest"], EvidenceApi["Architecture"]];
  citation: [EvidenceApi["CitationRequest"], EvidenceApi["GraphSourceView"]];
  facts: [EvidenceApi["IndexGraphRequest"], EvidenceApi["Facts"]];
  decide: [EvidenceApi["Decision"], EvidenceApi["Facts"]];
  query: [EvidenceApi["ReadQuery"], EvidenceApi["QueryResult"]];
};

export function scopeInput(snapshot: BoardScope): EvidenceApi["IndexGraphRequest"] {
  return { snapshot_id: snapshot.id, ref: snapshot.ref, commit_sha: snapshot.commit_sha };
}

export async function evidenceRequest<K extends keyof EvidenceMethods>(
  snapshot: BoardScope, action: K, input: Omit<EvidenceMethods[K][0], keyof EvidenceApi["IndexGraphRequest"]>,
  signal?: AbortSignal,
): Promise<EvidenceMethods[K][1]> {
  const response = await request<EvidenceMethods[K][1]>(projectPath(snapshot.project_id) + "/knowledge/graph/" + action,
    signal, { ...input, ...scopeInput(snapshot) });
  const asOf = "as_of" in input && input.as_of;
  const valid = asOf ? response.scope.id === asOf && response.scope.project_id === snapshot.project_id &&
    response.scope.ref === snapshot.ref : sameScope(response.scope, snapshot);
  if (!valid || ("evidence" in response && (response.evidence.snapshot_id !== response.scope.id ||
      response.evidence.project_id !== snapshot.project_id || !("evidence_id" in input) || input.evidence_id !== response.evidence.id)) ||
      ("units" in response && response.units.some(unit => unit.snapshot_id !== response.scope.id))) {
    throw new WorkspaceError(409, "The evidence does not match the selected branch revision. Refresh branches.");
  }
  return response;
}

export async function workforce(snapshot: BoardScope, signal: AbortSignal) {
  const data = await request<EvidenceApi["Workforce"]>(projectPath(snapshot.project_id) + "/workforce",
    signal, scopeInput(snapshot));
  if (!sameScope(data?.scope, snapshot) || !Array.isArray(data.workers) || data.workers.some(worker =>
      (worker.access && (worker.access.attempt !== worker.attempt_id || worker.access.task !== worker.task_id)) ||
      !Array.isArray(worker.receipts) || worker.receipts.some(receipt => receipt.task_id !== worker.task_id ||
        receipt.attempt_id !== worker.attempt_id || receipt.snapshot_id !== snapshot.id ||
        (worker.access && receipt.grant_id !== worker.access.id)))) {
    throw new WorkspaceError(409, "Worker activity does not match this revision. Refresh the workspace.");
  }
  return data;
}

export async function branchOverview(snapshot: BoardScope, target: BoardScope | undefined, path: string,
  signal: AbortSignal) {
  const data = await request<EvidenceApi["WorkspaceOverview"]>(projectPath(snapshot.project_id) + "/workspace",
    signal, {...scopeInput(snapshot), ...(target && {compare_to:scopeInput(target)}), ...(path && {path})});
  if (!sameScope(data?.scope, snapshot) || !Array.isArray(data.branches) ||
      data.branches.some(b => b.snapshot.project_id !== snapshot.project_id) ||
      !Array.isArray(data.queue) || data.queue.some(row => ![row.target_ref,row.source_ref].includes(snapshot.ref)) ||
      (target ? !sameScope(data.comparison?.target, target) || data.comparison?.path !== (path || null) : data.comparison)) {
    throw new WorkspaceError(409, "The comparison does not match this branch. Refresh branches.");
  }
  return data;
}

export async function verification(snapshot: BoardScope, signal: AbortSignal, options: {
  start?: boolean; candidate?: string;
} = {}) {
  const query = scopeQuery(snapshot);
  if (options.candidate) query.set("candidate", options.candidate);
  const path = projectPath(snapshot.project_id) + "/verification";
  const response = await request<EvidenceApi["VerificationHistory"]>(
    options.start ? path : path + "?" + query, signal, options.start ? scopeInput(snapshot) : undefined);
  if (!sameScope(response?.scope, snapshot) || response?.revision?.project_id !== snapshot.project_id ||
      (!options.candidate && !sameScope(response.revision, snapshot)) || !Array.isArray(response.runs) ||
      response.runs.some(run => run.project_id !== snapshot.project_id || run.commit_sha !== response.revision.commit_sha)) {
    throw new WorkspaceError(409, "The checks do not match the selected revision.");
  }
  return response;
}

export async function verificationArtifact(view: EvidenceApi["VerificationHistory"], run: string, id: string,
  kind: "log" | "png", signal: AbortSignal, candidate?: string) {
  const query = scopeQuery(view.scope);
  query.set("run", run);
  if (candidate) query.set("candidate", candidate);
  const url = projectPath(view.scope.project_id) + "/artifacts/" + encodeURIComponent(id) + "?" + query;
  const data = await request<EvidenceApi["VerificationArtifact"]>(url, signal);
  if (!sameScope(data?.scope, view.scope) || !sameScope(data?.revision, view.revision) ||
      data.run_id !== run || data.id !== id || data.kind !== kind || typeof data.content !== "string" ||
      (kind === "png" && (!data.content.startsWith("iVBORw0KGgo") || data.content.length > 2_700_000))) {
    throw new WorkspaceError(409, "The artifact does not match this verification run.");
  }
  return data;
}
