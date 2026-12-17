import { apiClient } from "@/lib/api";

import type { ChannelMonitoring, FleetMonitoring, MonitoringWindow } from "./types";

function suffix(params: Record<string, string | number | boolean | undefined>) {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "" || value === false) continue;
    qs.set(key, String(value));
  }
  const text = qs.toString();
  return text ? `?${text}` : "";
}

export function fetchChannelFleetMonitoring(params?: {
  window?: MonitoringWindow;
  domainId?: string;
  tag?: string;
  q?: string;
  status?: string;
  pillar?: string;
  hadFailures?: boolean;
  queryFilter?: string;
  querySort?: string;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}) {
  return apiClient<FleetMonitoring>(
    `/channels/monitoring${suffix({
      window: params?.window,
      domain_id: params?.domainId,
      tag: params?.tag,
      q: params?.q,
      status: params?.status,
      pillar: params?.pillar,
      query_filter: params?.queryFilter,
      query_sort: params?.querySort,
      had_failures: params?.hadFailures ? true : undefined,
      limit: params?.limit,
      offset: params?.offset,
    })}`,
    { signal: params?.signal },
  );
}

export function fetchChannelMonitoring(
  channelId: string,
  params?: { window?: MonitoringWindow; signal?: AbortSignal },
) {
  return apiClient<ChannelMonitoring>(
    `/channels/monitoring/${channelId}${suffix({ window: params?.window })}`,
    { signal: params?.signal },
  );
}

export function fetchChangedFieldCounts(entityId: string, signal: AbortSignal) {
  return apiClient<{
    sampled_updates: number;
    fields: { name: string; count: number }[];
  }>(`/entities/${encodeURIComponent(entityId)}/change-log/field-counts`, { signal });
}
