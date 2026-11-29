import type { ApiError, BoardScope, FixtureBoard, Health } from "./workspace";

export class WorkspaceError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal, cache: "no-store" });
  if (!response.ok) {
    const problem: Partial<ApiError> = await response.json().catch(() => ({}));
    const message = typeof problem?.message === "string"
      ? problem.message
      : "The workspace request failed.";
    throw new WorkspaceError(response.status, message);
  }
  return response.json();
}

export function readHealth(signal: AbortSignal) {
  return request<Health>("/api/health", signal);
}

export async function readFixtureBoard(scope: BoardScope, signal: AbortSignal): Promise<FixtureBoard> {
  const query = new URLSearchParams({
    snapshot: scope.id, ref: scope.ref, commit: scope.commit_sha,
  });
  const path = `/api/fixtures/projects/${encodeURIComponent(scope.project_id)}/board?${query}`;
  const board = await request<FixtureBoard>(path, signal);
  if (board.mode !== "fixture" || board.scope?.id !== scope.id ||
      board.scope.project_id !== scope.project_id || board.scope.ref !== scope.ref ||
      board.scope.commit_sha !== scope.commit_sha) {
    throw new WorkspaceError(409, "The response did not match the requested snapshot.");
  }
  return board;
}
