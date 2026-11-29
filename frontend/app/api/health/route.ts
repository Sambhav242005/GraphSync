import type { ApiError, Health } from "@/lib/workspace";
import { workspaceApiOrigin } from "@/lib/server-workspace";

export async function GET() {
  const origin = workspaceApiOrigin();
  if (origin) {
    try {
      const response = await fetch(new URL("/api/v1/health", origin), {
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(2_000),
      });
      if (response.ok) {
        const health = await response.json() as Partial<Health> | null;
        if (health?.status === "ok" && health.api_version === "v1") {
          return Response.json({ status: health.status, api_version: health.api_version } satisfies Health);
        }
      }
    } catch {
      // Connection and timeout errors share the unavailable state.
    }
  }
  return Response.json(
    { code: "api_unavailable", message: "The GraphSync API is unavailable.", details: null, retryable: true } satisfies ApiError,
    { status: 503 },
  );
}
