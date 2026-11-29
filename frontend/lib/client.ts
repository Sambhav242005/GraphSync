import type {
  ApiError, BoardScope, BoardTask, BranchInventory, FixtureBoard, Health, LiveBoard, Project,
  ProjectRegistration, Task, TaskActionInput, WorkspaceMode,
} from "./workspace";

export class WorkspaceError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
  }
}

async function request<T>(path: string, signal?: AbortSignal, body?: ProjectRegistration | TaskActionInput): Promise<T> {
  const response = await fetch(path, {
    signal,
    cache: "no-store",
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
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
