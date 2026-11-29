const loopbackHost = /^(127\.0\.0\.1|localhost)(:[1-9][0-9]{0,4})?$/;
const embarkoOrigin = /^https:\/\/[a-z0-9][a-z0-9-]*\.embarko\.app$/;

export function workspaceApiOrigin(): string | undefined {
  const hosted = process.env.GRAPHSYNC_UPSTREAM_ORIGIN;
  if (process.env.GRAPHSYNC_PUBLIC_ORIGIN || hosted) {
    return hosted && embarkoOrigin.test(hosted) ? hosted : undefined;
  }
  const port = process.env.GRAPHSYNC_API_PORT ?? "8000";
  if (/^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65_535) return `http://127.0.0.1:${port}`;
}

export function workspaceClientOrigin(request: Request): string | undefined {
  const host = request.headers.get("host") ?? "";
  const hosted = process.env.GRAPHSYNC_PUBLIC_ORIGIN;
  if (!hosted && !process.env.GRAPHSYNC_UPSTREAM_ORIGIN) {
    return loopbackHost.test(host) ? `http://${host}` : undefined;
  }
  if (hosted && embarkoOrigin.test(hosted) && new URL(hosted).host === host &&
      request.headers.get("x-embarko-visitor") === "member" && request.headers.get("x-embarko-user-id")) {
    return hosted;
  }
}
