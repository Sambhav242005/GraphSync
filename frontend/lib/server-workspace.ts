const loopbackHost = /^(127\.0\.0\.1|localhost)(:[1-9][0-9]{0,4})?$/;
const embarkoOrigin = /^https:\/\/[a-z0-9][a-z0-9-]*\.embarko\.app$/;

export function workspaceApiOrigin(): string | undefined {
  const port = process.env.GRAPHSYNC_API_PORT ?? "8000";
  if (/^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65_535) return `http://127.0.0.1:${port}`;
}

/**
 * The browser origin allowed to use the workspace proxy.
 *
 * Embarko is the access gate: a Private app requires an authorized member
 * sign-in before the app is reached, while a Public app is open to anyone
 * with the link. Embarko omits its member identity headers on a Public app,
 * so the proxy must not depend on them. It still binds to the configured app
 * host and the proxy rechecks same-origin requests, which keeps loopback
 * development and hosted deployments isolated from unrelated hosts.
 */
export function workspaceClientOrigin(request: Request): string | undefined {
  const host = request.headers.get("host") ?? "";
  const hosted = process.env.GRAPHSYNC_PUBLIC_ORIGIN;
  if (!hosted) {
    return loopbackHost.test(host) ? `http://${host}` : undefined;
  }
  if (embarkoOrigin.test(hosted) && new URL(hosted).host === host) {
    return hosted;
  }
}
