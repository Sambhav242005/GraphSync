import type { ApiError, Health } from "@/lib/workspace";

export async function GET() {
  const port = process.env.GRAPHSYNC_API_PORT ?? "8000";
  if (/^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65535) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/v1/health`, {
        cache: "no-store",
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
