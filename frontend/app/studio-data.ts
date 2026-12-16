"use client";

import { useEffect, useState } from "react";
import { request, WorkspaceError } from "@/lib/client";
import type { components } from "@/lib/api.generated";
import type { Snapshot } from "@/lib/workspace";

type Schema = components["schemas"];
export type Timeline = Schema["TimelineView"];
export type Detail = Schema["ChangeDetail"];
export type KnowledgeMap = Schema["MapView"];
export type MapItem = NonNullable<KnowledgeMap["items"]>[number];
export type ItemHistory = Schema["MapHistoryView"];
export type MapReview = Schema["ReviewMapItem"];
export type Answer = Schema["KnowledgeAnswer"];
export type Comparison = Schema["KnowledgeComparison"];
export type Models = Schema["LocalModels"];

export function api(snapshot: Snapshot, resource: string) {
  return `/api/workspace/projects/${snapshot.project_id}/${resource}`;
}

export function query(path: string, params: Record<string, string | number | null | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value) search.set(key, String(value));
  return path + "?" + search;
}

type Resource<T> = { url: string; data?: T; error?: string; code?: string };

export function useResource<T>(url?: string, interval = 0, revision = 0) {
  const [record, setRecord] = useState<Resource<T>>();
  useEffect(() => {
    if (!url) return;
    const target = url;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      try {
        const data = await request<T>(target, controller.signal);
        if (!controller.signal.aborted) setRecord({ url: target, data });
      } catch (error) {
        if (!controller.signal.aborted) setRecord({ url: target, error: (error as Error).message,
          code: error instanceof WorkspaceError ? error.code : undefined });
      } finally {
        if (interval && !controller.signal.aborted) timer = setTimeout(read, interval);
      }
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [url, interval, revision]);
  return record?.url === url ? record : undefined;
}

export type Focus = { commit: string; overlay?: string | null; generation?: number | null; path?: string | null };

