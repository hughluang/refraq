"use client";

import { useQuery } from "@tanstack/react-query";

import { useViewerScope } from "@/features/identity/useViewerScope";
import { useListQuery, type ListQuery } from "@/hooks/useListQuery";
import { pageToOffset } from "@/lib/pagination";
import { useSessionStore } from "@/providers/session-store";

import {
  fetchEntityMonitoring,
  fetchFleetMonitoring,
  fetchMcpMonitoring,
  listEntityAccessLogs,
} from "./api";
import { PILLAR_ORDER } from "./pillarPresentation";
import type { MonitoringWindow, PillarName, PillarStatus } from "./types";

export const PAGE_LIMIT = 25;

function activeRequest(list: ListQuery, tab: string, window: MonitoringWindow, entityId?: string) {
  const page = { limit: PAGE_LIMIT, offset: pageToOffset(list.page, PAGE_LIMIT) };
  if (tab === "logs") {
    return {
      kind: "logs",
      params: {
        window,
        entity_id: entityId ?? (list.select("entity_id") || undefined),
        outcome: list.select("outcome") || undefined,
        verb: list.select("verb") || undefined,
        request_id: list.select("request_id") || undefined,
        ...page,
      },
    } as const;
  }
  if (entityId !== undefined) return { kind: "detail", entityId, window } as const;
  if (tab === "mcp") return { kind: "mcp", window } as const;
  return {
    kind: "fleet",
    params: {
      window,
      pillar: (list.select("pillar") || undefined) as PillarName | undefined,
      status: (list.select("status") || undefined) as PillarStatus | undefined,
      domain_id: list.select("domain_id") || undefined,
      tag: list.select("tag") || undefined,
      ...page,
    },
  } as const;
}

async function readMonitoring(request: ReturnType<typeof activeRequest>, signal: AbortSignal) {
  switch (request.kind) {
    case "logs":
      return { logs: await listEntityAccessLogs(request.params, signal) };
    case "detail":
      return { detail: await fetchEntityMonitoring(request.entityId, request.window, signal) };
    case "mcp":
      return { mcp: await fetchMcpMonitoring(request.window, signal) };
    case "fleet":
      return { fleet: await fetchFleetMonitoring(request.params, signal) };
  }
}

export function useMonitoringPage(entityId?: string) {
  const scope = useViewerScope();
  const permissions = useSessionStore((state) => state.user?.permissions);
  const canAccessManage = !!(permissions?.includes("*") || permissions?.includes("entity:access_manage"));
  const canHostRead = !!(permissions?.includes("*") || permissions?.includes("host:read"));
  const listQuery = useListQuery({
    search: false,
    filters: [
      {
        key: "tab", type: "select", defaultValue: "overview",
        accept: entityId === undefined
          ? ["overview", "mcp", "logs"]
          : ["overview", "service", "freshness_volume", "structure_quality", "lineage", "logs"],
      },
      { key: "window", type: "select", defaultValue: "1h", accept: ["1h", "24h", "7d"] },
      { key: "pillar", type: "select", defaultValue: "", accept: ["", ...PILLAR_ORDER] },
      {
        key: "status", type: "select", defaultValue: "",
        accept: ["", "healthy", "attention", "unhealthy", "unknown"],
      },
      { key: "domain_id", type: "select", defaultValue: "" },
      { key: "tag", type: "select", defaultValue: "" },
      { key: "entity_id", type: "select", defaultValue: "" },
      { key: "outcome", type: "select", defaultValue: "" },
      { key: "verb", type: "select", defaultValue: "" },
      { key: "request_id", type: "select", defaultValue: "" },
    ],
  });
  const tab = listQuery.select("tab");
  const activeTab = tab === "logs" && !canAccessManage ? "overview" : tab;
  const windowSpan = listQuery.select("window") as MonitoringWindow;
  const request = activeRequest(listQuery, activeTab, windowSpan, entityId);
  // A single observer releases the previous request on tab, scope or filter changes.
  const queryKey = ["entity-monitoring", scope, request] as const;
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => readMonitoring(request, signal),
    // Refine defaults to keeping the previous key's data while this key loads.
    placeholderData: undefined,
    retry: false,
  });

  return {
    listQuery, windowSpan, activeTab, canAccessManage, canHostRead, queryKey, query,
    refresh: () => void query.refetch(),
  };
}

export type MonitoringPage = ReturnType<typeof useMonitoringPage>;
