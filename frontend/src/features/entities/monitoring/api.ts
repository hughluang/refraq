import { apiClient } from "@/lib/api";

import type {
  EntityAccessLogDetail,
  EntityAccessLogPage,
  EntityMonitoringResponse,
  FleetMonitoringResponse,
  McpMonitoringResponse,
  MonitoringWindow,
  PillarName,
  PillarStatus,
} from "./types";

export function fetchFleetMonitoring(
  query: {
    window?: MonitoringWindow;
    pillar?: PillarName;
    status?: PillarStatus;
    domain_id?: string;
    tag?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal,
): Promise<FleetMonitoringResponse> {
  const params = new URLSearchParams();
  if (query.window) params.set("window", query.window);
  if (query.pillar) params.set("pillar", query.pillar);
  if (query.status) params.set("status", query.status);
  if (query.domain_id) params.set("domain_id", query.domain_id);
  if (query.tag) params.set("tag", query.tag);
  if (query.limit != null) params.set("limit", String(query.limit));
  if (query.offset != null) params.set("offset", String(query.offset));
  const qs = params.toString();
  return apiClient<FleetMonitoringResponse>(
    `/entities/monitoring${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function fetchEntityMonitoring(
  entityId: string,
  window: MonitoringWindow = "1h",
  signal?: AbortSignal,
): Promise<EntityMonitoringResponse> {
  return apiClient<EntityMonitoringResponse>(
    `/entities/monitoring/${encodeURIComponent(entityId)}?window=${window}`,
    { signal },
  );
}

export function fetchMcpMonitoring(
  window: MonitoringWindow = "1h",
  signal?: AbortSignal,
): Promise<McpMonitoringResponse> {
  return apiClient<McpMonitoringResponse>(
    `/entities/monitoring/mcp?window=${window}`,
    { signal },
  );
}

export function listEntityAccessLogs(
  query: {
    entity_id?: string;
    outcome?: string;
    verb?: string;
    request_id?: string;
    user_id?: string;
    pat_id?: string;
    window?: MonitoringWindow;
    since?: string;
    until?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal,
): Promise<EntityAccessLogPage> {
  const params = new URLSearchParams();
  if (query.entity_id) params.set("entity_id", query.entity_id);
  if (query.outcome) params.set("outcome", query.outcome);
  if (query.verb) params.set("verb", query.verb);
  if (query.request_id) params.set("request_id", query.request_id);
  if (query.user_id) params.set("user_id", query.user_id);
  if (query.pat_id) params.set("pat_id", query.pat_id);
  if (query.window && !query.since && !query.until) params.set("window", query.window);
  if (query.since) params.set("since", query.since);
  if (query.until) params.set("until", query.until);
  if (query.limit != null) params.set("limit", String(query.limit));
  if (query.offset != null) params.set("offset", String(query.offset));
  const qs = params.toString();
  return apiClient<EntityAccessLogPage>(
    `/entities/access-logs${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function getEntityAccessLogDetail(
  logId: string,
  signal?: AbortSignal,
): Promise<EntityAccessLogDetail> {
  return apiClient<EntityAccessLogDetail>(
    `/entities/access-logs/${encodeURIComponent(logId)}`,
    { signal },
  );
}
