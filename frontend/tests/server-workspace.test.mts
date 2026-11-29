import assert from "node:assert/strict";
import { test } from "node:test";
import { workspaceClientOrigin } from "../lib/server-workspace.ts";

const hostedOrigin = "https://graphsync.embarko.app";

/** Minimal Request stand-in: the helper only reads headers. */
function request(host: string, headers: Record<string, string> = {}): Request {
  return {
    headers: {
      get: (key: string) => key === "host" ? host : headers[key.toLowerCase()] ?? null,
    },
  } as unknown as Request;
}

function withHostedOrigin(value: string | undefined, check: () => void): void {
  const previous = process.env.GRAPHSYNC_PUBLIC_ORIGIN;
  if (value === undefined) delete process.env.GRAPHSYNC_PUBLIC_ORIGIN;
  else process.env.GRAPHSYNC_PUBLIC_ORIGIN = value;
  try {
    check();
  } finally {
    if (previous === undefined) delete process.env.GRAPHSYNC_PUBLIC_ORIGIN;
    else process.env.GRAPHSYNC_PUBLIC_ORIGIN = previous;
  }
}

test("loopback development accepts only local hosts without a hosted origin", () => {
  withHostedOrigin(undefined, () => {
    assert.equal(workspaceClientOrigin(request("127.0.0.1:3042")), "http://127.0.0.1:3042");
    assert.equal(workspaceClientOrigin(request("localhost:3000")), "http://localhost:3000");
    assert.equal(workspaceClientOrigin(request("example.com")), undefined);
  });
});

test("a hosted public app works without Embarko member identity headers", () => {
  withHostedOrigin(hostedOrigin, () => {
    assert.equal(workspaceClientOrigin(request("graphsync.embarko.app")), hostedOrigin);
    assert.equal(workspaceClientOrigin(request("graphsync.embarko.app", {
      "x-embarko-visitor": "member",
      "x-embarko-user-id": "user-1",
    })), hostedOrigin);
    assert.equal(workspaceClientOrigin(request("other.embarko.app")), undefined);
    assert.equal(workspaceClientOrigin(request("127.0.0.1:3042")), undefined);
  });
});

test("an invalid hosted origin configuration fails closed", () => {
  withHostedOrigin("https://example.com", () => {
    assert.equal(workspaceClientOrigin(request("example.com")), undefined);
  });
});
