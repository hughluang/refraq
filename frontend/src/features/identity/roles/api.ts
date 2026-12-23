import type { RoleRow } from "@/features/identity/roles/types";
import { apiClient } from "@/lib/api";
import type { OffsetPage, PageQuery } from "@/lib/pagination";

export function listRoles(query: PageQuery & {
  q?: string;
  purpose?: "identity_provider_default";
  signal?: AbortSignal;
}) {
  const qs = new URLSearchParams({
    limit: String(query.limit),
    offset: String(query.offset),
  });
  if (query.q) qs.set("q", query.q);
  if (query.purpose) qs.set("purpose", query.purpose);
  return apiClient<OffsetPage<RoleRow>>(`/roles?${qs.toString()}`, {
    signal: query.signal,
  });
}

export function getRole(id: string, init?: { signal?: AbortSignal }) {
  return apiClient<{ role: RoleRow }>(`/roles/${id}`, { signal: init?.signal });
}

export function previewRole(id: string, permissions: string[]) {
  return apiClient<{
    user_count: number;
    high_impact: string[];
    actor_self_risk: boolean;
  }>(`/roles/${id}/preview`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ permissions }),
  });
}
