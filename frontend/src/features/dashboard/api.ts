import { ApiError, apiClient } from "@/lib/api";

import type {
  AuditEventRow,
  DashboardLayout,
  DashboardSignal,
  EntityServingHealth,
  JobFacets,
  LayoutItem,
  MetadataMcpHealth,
  SourceCollectionHealth,
  UserFacets,
} from "./types";

export function fetchDashboardLayout(signal?: AbortSignal) {
  return apiClient<DashboardLayout>("/console/dashboard", { signal });
}

export function saveDashboardLayout(items: LayoutItem[]) {
  return apiClient<DashboardLayout>("/console/dashboard", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ schema_version: 1, items }),
  });
}

export function resetDashboardLayout() {
  return apiClient<DashboardLayout>("/console/dashboard", { method: "DELETE" });
}

export function fetchDashboardSignals(signal?: AbortSignal) {
  return apiClient<{ total: number; items: DashboardSignal[] }>(
    "/console/dashboard/signals",
    { signal },
  );
}

export function fetchEntityServingHealth(
  window: "1h" | "24h",
  signal?: AbortSignal,
) {
  return apiClient<EntityServingHealth>(
    `/entities/serving-health?window=${window}`,
    { signal },
  );
}

export function fetchMetadataMcpHealth(signal?: AbortSignal) {
  return apiClient<MetadataMcpHealth>("/mcp/metadata/health", { signal });
}

export function fetchSourceCollectionHealth(
  sourceId: string | undefined,
  signal?: AbortSignal,
) {
  const query = sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : "";
  return apiClient<SourceCollectionHealth>(`/sources/collection-health${query}`, {
    signal,
  });
}

export function fetchUserFacets(signal?: AbortSignal) {
  return apiClient<UserFacets>("/users/facets", { signal });
}

export function fetchJobFacets(kind: string | undefined, signal?: AbortSignal) {
  const query = kind ? `?kind=${encodeURIComponent(kind)}` : "";
  return apiClient<JobFacets>(`/jobs/facets${query}`, { signal });
}

export function queryEntityPeek(
  tableName: string,
  body: {
    limit: number;
    include_total: boolean;
    fields?: string[];
    filters?: Record<string, unknown>;
    sort?: { field: string; direction: "asc" | "desc" };
  },
) {
  return apiClient<{
    items: Record<string, unknown>[];
    total: number | null;
  }>(`/entities/${encodeURIComponent(tableName)}/query`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function fetchGovernanceFeed(
  resourceType: string | undefined,
  signal?: AbortSignal,
) {
  let users: UserFacets | null = null;
  let events: AuditEventRow[] | null = null;
  let failure: unknown = null;

  try {
    users = await fetchUserFacets(signal);
  } catch (error) {
    failure = error;
    if (!(error instanceof ApiError) || error.status !== 403) throw error;
  }

  try {
    const query = new URLSearchParams({ limit: "8" });
    if (resourceType) query.set("resource_type", resourceType);
    const page = await apiClient<{ items: AuditEventRow[] }>(
      `/audit/events?${query.toString()}`,
      { signal },
    );
    events = page.items;
  } catch (error) {
    failure = failure ?? error;
    if (!(error instanceof ApiError) || error.status !== 403) throw error;
    events = null;
  }

  if (!users && (events == null || events.length === 0)) {
    throw failure instanceof Error ? failure : new Error("Governance feed unavailable");
  }
  return { users, events };
}
