import { projectIdPattern, type ApiError } from "@/lib/workspace";
import { workspaceApiOrigin, workspaceClientOrigin } from "@/lib/server-workspace";

type Context = { params: Promise<{ path: string[] }> };
const responseHeaders = { "Cache-Control": "no-store" };

function fail(status: number, code: string, message: string) {
  return Response.json({ code, message, details: null, retryable: status >= 500 } satisfies ApiError,
    { status, headers: responseHeaders });
}

function routeFor(path: string[], method: string): string | null {
  const [group, projectId, resource, recordId, action, operation] = path;
  if (group !== "projects") return null;
  if (path.length === 1 && (method === "GET" || method === "POST")) return "projects";
  if (method === "POST" && path.length === 2 && projectId === "clone") return "projects/clone";
  if (!projectIdPattern.test(projectId)) return null;
  if (method === "GET" && path.length === 3 && ["branches", "tasks", "events", "plans", "verification"].includes(resource)) {
    return `projects/${projectId}/${resource}`;
  }
  if (method === "POST" && path.length === 3 && ["workers", "access", "workforce", "workspace", "verification"].includes(resource)) {
    return `projects/${projectId}/${resource}`;
  }
  if (method === "GET" && resource === "artifacts" && path.length === 4 && projectIdPattern.test(recordId)) {
    return "projects/" + projectId + "/artifacts/" + recordId;
  }
  if (resource === "knowledge" && recordId === "graph") {
    if (method === "GET" && path.length === 4) return `projects/${projectId}/knowledge/graph`;
    if (method === "GET" && path.length === 5 && action === "source") {
      return `projects/${projectId}/knowledge/graph/source`;
    }
    if (method === "POST" && path.length === 5 && ["index", "search", "overlays", "architecture", "citation", "facts", "decide", "query"].includes(action)) {
      return `projects/${projectId}/knowledge/graph/${action}`;
    }
    if (method === "POST" && path.length === 6 && action === "edits" && (operation === "preview" || operation === "commit")) {
      return `projects/${projectId}/knowledge/graph/edits/${operation}`;
    }
    if ((method === "GET" || method === "POST") && path.length === 6 && action === "overlays" && projectIdPattern.test(operation)) {
      return `projects/${projectId}/knowledge/graph/overlays/${operation}`;
    }
  }
  if (method === "POST" && path.length === 5 && resource === "tasks" &&
      projectIdPattern.test(recordId) && (action === "actions" || action === "harness")) {
    return `projects/${projectId}/tasks/${recordId}/${action}`;
  }
  if (method === "POST" && path.length === 3 && (resource === "plans" || resource === "runs" || resource === "chat")) {
    return `projects/${projectId}/${resource}`;
  }
  if (resource === "skills") {
    if (method === "GET" && path.length === 3) return `projects/${projectId}/skills`;
    if (method === "GET" && path.length === 4 && recordId === "detail") {
      return `projects/${projectId}/skills/detail`;
    }
    if (method === "POST" && path.length === 4 && (recordId === "selection" || recordId === "rank")) {
      return `projects/${projectId}/skills/${recordId}`;
    }
  }
  if (resource === "plans" && projectIdPattern.test(recordId)) {
    if (method === "PATCH" && path.length === 4) return `projects/${projectId}/plans/${recordId}`;
    if (method === "POST" && path.length === 5 && action === "approve") {
      return `projects/${projectId}/plans/${recordId}/approve`;
    }
  }
  return null;
}

const eventHeaders = {
  "Content-Type": "text/event-stream; charset=utf-8",
  "Cache-Control": "no-cache, no-store",
  "X-Accel-Buffering": "no",
};

function retryStream() {
  return new Response("retry: 3000\n\n", { headers: eventHeaders });
}

async function forward(request: Request, context: Context) {
  const clientOrigin = workspaceClientOrigin(request);
  if (!clientOrigin || request.headers.get("sec-fetch-site") === "cross-site") {
    return fail(403, "workspace_host_denied", "Workspace access requires an authorized application address.");
  }
  const origin = request.headers.get("origin");
  const writes = request.method === "POST" || request.method === "PATCH";
  if ((writes || origin !== null) && origin !== clientOrigin) {
    return fail(403, "workspace_origin_denied", "Workspace requests must come from the application origin.");
  }
  const endpoint = routeFor((await context.params).path, request.method);
  if (!endpoint) return fail(404, "workspace_route_unavailable", "Workspace route unavailable.");

  const artifact = endpoint.includes("/artifacts/");
  const verification = endpoint.endsWith("/verification");
  const localWorker = artifact || verification || endpoint.endsWith("/harness") || endpoint.endsWith("/chat") || endpoint.endsWith("/workers") ||
    endpoint.endsWith("/access") || endpoint.endsWith("/workforce") || endpoint.endsWith("/workspace");
  if (localWorker && (process.env.GRAPHSYNC_PUBLIC_ORIGIN || process.env.GRAPHSYNC_HOSTED === "1")) {
    return fail(403, "local_only", "Harness runs require the local workspace.");
  }
  const token = process.env.GRAPHSYNC_API_TOKEN;
  const apiOrigin = workspaceApiOrigin();
  if (!token || !apiOrigin) {
    return fail(503, "workspace_not_configured", "The workspace API is not configured.");
  }
  const upstream = new URL(`/api/v1/${endpoint}`, apiOrigin);
  const isEvents = endpoint.endsWith("/events");
  const isGraph = endpoint.endsWith("/knowledge/graph");
  const isGraphSource = endpoint.endsWith("/knowledge/graph/source");
  const isOverlayRead = request.method === "GET" && endpoint.includes("/knowledge/graph/overlays/");
  const isGraphIndex = /\/knowledge\/graph\/(index|architecture|query)$/.test(endpoint);
  const isSkills = endpoint.includes("/skills");
  const isSkillDetail = endpoint.endsWith("/skills/detail");
  const timeout = localWorker ? 280_000 : endpoint === "projects/clone" ? 100_000 : isGraphIndex ? 60_000 : 10_000;
  const headers = new Headers({
    Authorization: `Bearer ${token}`,
    Accept: isEvents ? "text/event-stream" : "application/json",
  });
  if (isEvents) {
    const cursor = request.headers.get("last-event-id");
    if (cursor && cursor.length > 128) {
      return fail(400, "workspace_cursor_invalid", "The event cursor exceeds the supported length.");
    }
    if (cursor) headers.set("Last-Event-ID", cursor);
  }
  const search = new URL(request.url).searchParams;
  if (isEvents || isGraph || isGraphSource || isOverlayRead ||
      (request.method === "GET" && (verification || artifact || isSkills || endpoint.endsWith("/tasks")))) {
    for (const key of ["snapshot", "ref", "commit"]) {
      const values = search.getAll(key);
      if (values.length !== 1 || values[0].length > 1024) {
        return fail(400, "workspace_scope_required", "Select a branch and its immutable revision.");
      }
      upstream.searchParams.set(key, values[0]);
    }
  }
  if (!writes && (artifact || verification)) {
    for (const key of ["run", "candidate"]) {
      const values = search.getAll(key);
      if (!values.length && !(artifact && key === "run")) continue;
      if (values.length !== 1 || !projectIdPattern.test(values[0])) {
        return fail(400, "workspace_artifact_required", "Select a valid verification record.");
      }
      upstream.searchParams.set(key, values[0]);
    }
  }
  if (isGraphSource) {
    const evidence = search.getAll("evidence");
    if (evidence.length !== 1 || !projectIdPattern.test(evidence[0])) {
      return fail(400, "workspace_evidence_required", "Select a source evidence record.");
    }
    upstream.searchParams.set("evidence", evidence[0]);
  }
  if (isSkillDetail) {
    const values = search.getAll("path");
    if (values.length !== 1 || values[0].length > 512 || values[0].includes("..") ||
        !/^[A-Za-z0-9._+/ -]+$/.test(values[0])) {
      return fail(400, "workspace_skill_path_required", "Select a discovered skill path.");
    }
    upstream.searchParams.set("path", values[0]);
  }
  let body: string | undefined;
  if (writes) {
    if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") {
      return fail(415, "workspace_content_type", "Workspace writes require JSON.");
    }
    headers.set("Content-Type", "application/json");
    if (endpoint.endsWith("/runs")) {
      const key = request.headers.get("idempotency-key") ?? "";
      if (!/^[A-Za-z0-9_.-]{1,128}$/.test(key)) {
        return fail(400, "workspace_run_key_required", "Run requests require a valid idempotency key.");
      }
      headers.set("Idempotency-Key", key);
    }
    const stream = request.body?.getReader();
    if (!stream) return fail(400, "workspace_body_required", "A request body is required.");
    const decoder = new TextDecoder();
    body = "";
    const isGraphDraft = endpoint.includes("/knowledge/graph/edits/") || endpoint.includes("/knowledge/graph/overlays");
    const maxBytes = endpoint.split("/")[2] === "plans" ? 262_144 : isGraphDraft ? 65_536 : 16_384;
    let total = 0;
    for (let part = await stream.read(); !part.done; part = await stream.read()) {
      total += part.value.byteLength;
      if (total > maxBytes) {
        await stream.cancel();
        return fail(413, "workspace_body_limit", "Workspace request is too large.");
      }
      body += decoder.decode(part.value, { stream: true });
    }
    body += decoder.decode();
  }
  try {
    const response = await fetch(upstream, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "error",
      signal: isEvents ? request.signal : AbortSignal.any([request.signal, AbortSignal.timeout(timeout)]),
    });
    if (isEvents && response.ok) {
      if (!response.body || !/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get("content-type") ?? "")) {
        await response.body?.cancel();
        return fail(502, "workspace_stream_invalid", "The local API did not provide an event stream.");
      }
      return new Response(response.body, { headers: eventHeaders });
    }
    if (isEvents && response.status === 503) {
      await response.body?.cancel();
      return retryStream();
    }
    const data = await response.json();
    if (response.ok) return Response.json(data, { status: response.status, headers: responseHeaders });
    const problem = data?.detail ?? data;
    const code = typeof problem?.code === "string" ? problem.code : "workspace_request_failed";
    const message = typeof problem?.message === "string" ? problem.message :
      typeof problem === "string" ? problem : response.status === 422 ? "Check the submitted values and try again." :
        "The workspace request failed.";
    return fail(response.status, code, message);
  } catch {
    if (isEvents && !request.signal.aborted) return retryStream();
    return fail(503, "workspace_unavailable", "The local workspace API is unavailable.");
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
