"use client";

import { useEffect, useState, type FormEvent } from "react";
import { request, WorkspaceError } from "@/lib/client";
import "./chat.css";

const settingsPath = "/api/workspace/settings/models";
const testPath = "/api/workspace/settings/models/test";
export const modelSettingsChangedEvent = "graphsync:model-settings-changed";
const provider = "openai-compatible" as const;

type Provider = typeof provider;

/** Server-owned settings. The API key is never part of this view. */
export type ModelSettingsView = {
  configured: boolean;
  provider: Provider | null;
  base_url: string | null;
  model: string | null;
  key_hint: string | null;
  updated_at: string | null;
};

type ProviderProbe = { ok: boolean; detail: string; latency_ms: number };
type Notice = { kind: "error" | "success"; text: string };
type ViewResult = { view: ModelSettingsView } | { error: string };

function describeError(error: unknown, action: string): string {
  const status = error instanceof WorkspaceError ? error.status : 0;
  const detail = error instanceof Error && error.message ? error.message : "Unexpected error.";
  if (status === 401) return `${action} failed (401): the provider rejected the API key.`;
  if (status === 403) return `${action} failed (403): access was denied by the provider or workspace policy.`;
  if (status === 503) return `${action} failed (503): the provider is unavailable. Try again later.`;
  return `${action} failed: ${detail}`;
}

function normalizeBaseUrl(value: string): string | null {
  try {
    const url = new URL(value.trim());
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return url.toString().replace(/\/$/, "");
  } catch {
    return null;
  }
}

/**
 * `request` in lib/client.ts only expresses GET/POST/PATCH, and that shared file is
 * lead-owned. The contract uses DELETE for removal, so this one local call uses fetch
 * with the same no-store policy and error shape. Everything else uses `request`.
 */
async function removeSettings(signal?: AbortSignal): Promise<ModelSettingsView> {
  const response = await fetch(settingsPath, { method: "DELETE", cache: "no-store", signal });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({})) as { message?: unknown; code?: string };
    throw new WorkspaceError(response.status,
      typeof problem?.message === "string" ? problem.message : "The settings could not be removed.", problem?.code);
  }
  return response.json() as Promise<ModelSettingsView>;
}

export function Settings() {
  const [result, setResult] = useState<ViewResult>();
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  // The key lives in component state only while the operator types. It is cleared
  // synchronously on submit and is never written to storage or shown after that.
  const [apiKey, setApiKey] = useState("");
  const [probe, setProbe] = useState<ProviderProbe>();
  const [notice, setNotice] = useState<Notice>();
  const [pending, setPending] = useState<"" | "save" | "test" | "clear">("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    request<ModelSettingsView>(settingsPath, controller.signal)
      .then((view) => {
        if (controller.signal.aborted) return;
        setResult({ view });
        setBaseUrl(view.base_url ?? "");
        setModel(view.model ?? "");
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setResult({ error: error.message });
      });
    return () => controller.abort();
  }, [revision]);

  const view = result && "view" in result ? result.view : undefined;
  const health = !probe ? "Not tested" : probe.ok ? `Reachable · ${probe.latency_ms} ms` : `Unreachable · ${probe.detail}`;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const url = normalizeBaseUrl(baseUrl);
    if (!url || !model.trim() || !apiKey) {
      setNotice({ kind: "error", text: "Enter an http(s) base URL, a model id and an API key." });
      return;
    }
    const body = { provider, base_url: url, model: model.trim(), api_key: apiKey };
    setApiKey("");
    setPending("save");
    setNotice(undefined);
    setProbe(undefined);
    try {
      const updated = await request<ModelSettingsView>(settingsPath, undefined, body);
      setResult({ view: updated });
      setBaseUrl(updated.base_url ?? "");
      setModel(updated.model ?? "");
      setNotice({ kind: "success", text: "Settings saved. The key is stored server-side only." });
      window.dispatchEvent(new Event(modelSettingsChangedEvent));
    } catch (error) {
      setNotice({ kind: "error", text: describeError(error, "Saving settings") });
    } finally {
      setPending("");
    }
  }

  async function test() {
    if (pending) return;
    setPending("test");
    setNotice(undefined);
    setProbe(undefined);
    try {
      // Empty body forces POST through the shared request helper; the server
      // probes the saved settings and never accepts a key from the browser here.
      const result = await request<ProviderProbe>(testPath, undefined, {});
      setProbe(result);
      if (!result.ok) setNotice({ kind: "error", text: `Connection check failed: ${result.detail}` });
    } catch (error) {
      setNotice({ kind: "error", text: describeError(error, "Connection check") });
    } finally {
      setPending("");
    }
  }

  async function clear() {
    if (pending) return;
    setPending("clear");
    setNotice(undefined);
    try {
      const updated = await removeSettings();
      setResult({ view: updated });
      setBaseUrl("");
      setModel("");
      setApiKey("");
      setProbe(undefined);
      setNotice({ kind: "success", text: "Stored key and settings removed." });
      window.dispatchEvent(new Event(modelSettingsChangedEvent));
    } catch (error) {
      setNotice({ kind: "error", text: describeError(error, "Removing settings") });
    } finally {
      setPending("");
    }
  }

  return <section className="settings-view" aria-label="Hosted model settings">
    <header className="settings-head">
      <div>
        <h2>Hosted model</h2>
        <p className="settings-note">
          Optional large model for the project chatbot. The API key is write-only: it is sent once when you
          save, stored server-side and never returned to the browser.
        </p>
      </div>
      <button type="button" className="settings-button settings-primary" disabled={pending === "test"} onClick={() => void test()}>
        {pending === "test" ? "Testing…" : "Test connection"}
      </button>
    </header>

    {!result && <div className="settings-empty" role="status">Loading model settings…</div>}
    {result && "error" in result && <div className="settings-empty settings-alert" role="alert">
      <h3>Settings unavailable</h3><p>{result.error}</p>
      <button type="button" className="settings-button" onClick={() => setRevision((value) => value + 1)}>Retry</button>
    </div>}

    {view && <>
      <dl className="settings-status" role="status" aria-label="Stored model status">
        <div><dt>Configured</dt><dd data-configured={view.configured}>{view.configured ? "Configured" : "Not configured"}</dd></div>
        <div><dt>Provider</dt><dd>{view.provider ?? "None"}</dd></div>
        <div><dt>Base URL</dt><dd><code>{view.base_url ?? "—"}</code></dd></div>
        <div><dt>Model</dt><dd><code>{view.model ?? "—"}</code></dd></div>
        <div><dt>Key hint</dt><dd>{view.key_hint ? `•••• ${view.key_hint}` : "No key stored"}</dd></div>
        <div><dt>Updated at</dt><dd>{view.updated_at ?? "—"}</dd></div>
        <div><dt>Health</dt><dd><span className="settings-health" data-health={probe ? (probe.ok ? "healthy" : "unhealthy") : "untested"}>{health}</span></dd></div>
      </dl>
      {!view.configured && <div className="settings-empty" role="status">
        <h3>No hosted model is configured</h3>
        <p>Local models still handle routing and extraction. Add a key below to enable the large-model chatbot.</p>
      </div>}
    </>}

    <form className="settings-form" onSubmit={(event) => void save(event)}>
      <label>Provider<input name="provider" value={provider} readOnly aria-label="Provider" /></label>
      <label>Base URL<input name="base_url" type="url" required maxLength={512} autoComplete="off" spellCheck={false}
        placeholder="https://api.provider.example" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} /></label>
      <label>Model id<input name="model" required maxLength={200} autoComplete="off" spellCheck={false}
        placeholder="gpt-4o-mini" value={model} onChange={(event) => setModel(event.target.value)} /></label>
      <label>API key<input name="api_key" type="password" required maxLength={512} autoComplete="new-password" spellCheck={false}
        aria-label="API key" placeholder="Paste a new key to save" value={apiKey}
        onChange={(event) => setApiKey(event.target.value)} /></label>
      <p className="settings-note">Leaving this field empty after save is expected: the stored key is represented only by its hint.</p>
      <div className="settings-actions">
        <button type="submit" className="settings-button settings-primary" disabled={Boolean(pending) || !result}>
          {pending === "save" ? "Saving…" : "Save settings"}
        </button>
        <button type="button" className="settings-button settings-danger" disabled={Boolean(pending) || !view?.configured}
          onClick={() => void clear()}>{pending === "clear" ? "Removing…" : "Remove settings"}</button>
      </div>
    </form>

    {notice && <p className={notice.kind === "error" ? "settings-alert" : "settings-notice"}
      role={notice.kind === "error" ? "alert" : "status"}>{notice.text}</p>}
  </section>;
}
