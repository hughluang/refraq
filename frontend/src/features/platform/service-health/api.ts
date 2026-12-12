import { apiClient } from "@/lib/api";

import type {
  ServiceEventDetail,
  ServiceEventsPage,
  ServiceHealthResponse,
  ServiceHealthWindow,
} from "./types";

export function readServiceHealth(window: ServiceHealthWindow = "1h") {
  const params = new URLSearchParams({ window });
  return apiClient<ServiceHealthResponse>(`/console/service-health?${params.toString()}`);
}

export interface ServiceEventsQuery {
  process?: string;
  surface?: string;
  target?: string;
  code?: string;
  request_id?: string;
  limit?: number;
  offset?: number;
}

export function listServiceEvents(query: ServiceEventsQuery = {}) {
  const params = new URLSearchParams();
  if (query.process) params.set("process", query.process);
  if (query.surface) params.set("surface", query.surface);
  if (query.target) params.set("target", query.target);
  if (query.code) params.set("code", query.code);
  if (query.request_id) params.set("request_id", query.request_id);
  if (query.limit != null) params.set("limit", String(query.limit));
  if (query.offset != null) params.set("offset", String(query.offset));
  const qs = params.toString();
  return apiClient<ServiceEventsPage>(`/console/service-events${qs ? `?${qs}` : ""}`);
}

export function readServiceEventDetail(requestId: string) {
  return apiClient<ServiceEventDetail>(
    `/console/service-events/${encodeURIComponent(requestId)}`,
  );
}
