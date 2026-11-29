import type {
  ApiError, BoardScope, BoardTask, BranchInventory, FixtureBoard, GraphSnapshot, Health, LiveBoard, Project,
  ProjectRegistration, Task, TaskActionInput, WorkspaceMode,
} from "./workspace";
import type { components } from "./api.generated";

export class WorkspaceError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
  }
}

async function request<T>(path: string, signal?: AbortSignal, body?: object,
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
    start: async (plan: Plan) => {
      await request<components["schemas"]["StartedRun"]>(`${api}/runs`, undefined,
        { plan_id: plan.id, expected_version: plan.version }, "POST",
        { "Idempotency-Key": `workspace-${plan.id}-${plan.version}` });
    },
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

function assertGraphScope(graph: GraphSnapshot, scope: BoardScope): GraphSnapshot {
  if (graph?.scope?.id !== scope.id || graph.scope.project_id !== scope.project_id || graph.scope.ref !== scope.ref ||
      graph.scope.commit_sha !== scope.commit_sha || !Array.isArray(graph.nodes) || !Array.isArray(graph.edges) ||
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
