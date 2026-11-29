import { fixtureBoard, fixtureProjects } from "@/lib/fixtures";
import type { ApiError } from "@/lib/workspace";

export async function GET(request: Request, context: { params: Promise<{ id: string }> }) {
  if (fixtureProjects().length === 0) {
    return Response.json(
      { code: "fixtures_disabled", message: "Fixture mode is disabled.", details: null, retryable: false } satisfies ApiError,
      { status: 404 },
    );
  }
  const { id } = await context.params;
  const query = new URL(request.url).searchParams;
  const board = fixtureBoard(id, query.get("snapshot"), query.get("ref"), query.get("commit"));
  if (!board) {
    return Response.json(
      { code: "snapshot_scope", message: "This snapshot is unavailable for the selected project.", details: null, retryable: false } satisfies ApiError,
      { status: 403 },
    );
  }
  return Response.json(board, { headers: { "Cache-Control": "no-store" } });
}
