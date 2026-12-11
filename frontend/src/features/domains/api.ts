import { apiClient } from "@/lib/api";

import type {
  Domain,
  DomainCreateBody,
  DomainLandscapeActivityResponse,
  DomainLandscapeResponse,
  DomainPatchBody,
  DomainRelationsResponse,
  DomainReorderBody,
  DomainReorderResponse,
  DomainTransferBody,
  DomainTransferResponse,
  DomainTreeResponse,
} from "@/features/domains/types";

export function fetchDomainTree(init?: { signal?: AbortSignal }) {
  return apiClient<DomainTreeResponse>("/domains/tree", {
    signal: init?.signal,
  });
}

export function fetchDomainLandscape(init?: { signal?: AbortSignal }) {
  return apiClient<DomainLandscapeResponse>("/domains/landscape", {
    signal: init?.signal,
  });
}

export function fetchDomainLandscapeActivity(init?: { signal?: AbortSignal }) {
  return apiClient<DomainLandscapeActivityResponse>("/domains/landscape/activity", {
    signal: init?.signal,
  });
}

export function getDomain(id: string, init?: { signal?: AbortSignal }) {
  return apiClient<{ domain: Domain }>(`/domains/${id}`, {
    signal: init?.signal,
  });
}

export function createDomain(body: DomainCreateBody) {
  return apiClient<{ domain: Domain }>("/domains", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function patchDomain(id: string, body: DomainPatchBody) {
  return apiClient<{ domain: Domain }>(`/domains/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteDomain(id: string) {
  return apiClient<void>(`/domains/${id}`, { method: "DELETE" });
}

export function reorderDomains(body: DomainReorderBody) {
  return apiClient<DomainReorderResponse>("/domains/reorder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function transferDomain(id: string, body: DomainTransferBody) {
  return apiClient<DomainTransferResponse>(`/domains/${id}/transfer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchDomainRelations(
  id: string,
  params?: { include_subdomains?: boolean; include_isolated?: boolean },
  init?: { signal?: AbortSignal },
) {
  const search = new URLSearchParams();
  if (params?.include_subdomains !== undefined) {
    search.set("include_subdomains", String(params.include_subdomains));
  }
  if (params?.include_isolated !== undefined) {
    search.set("include_isolated", String(params.include_isolated));
  }
  const qs = search.toString();
  return apiClient<DomainRelationsResponse>(
    `/domains/${id}/relations${qs ? `?${qs}` : ""}`,
    { signal: init?.signal },
  );
}
