import { apiClient } from "@/lib/api";

import type {
  Domain,
  DomainCreateBody,
  DomainPanorama,
  DomainPatchBody,
  DomainTreeResponse,
} from "@/features/domains/types";

export function fetchDomainTree(init?: { signal?: AbortSignal }) {
  return apiClient<DomainTreeResponse>("/domains/tree", {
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

export function fetchDomainPanorama(
  id: string,
  params?: { includeSubdomains?: boolean; signal?: AbortSignal },
) {
  const qs = new URLSearchParams();
  if (params?.includeSubdomains === false) {
    qs.set("include_subdomains", "false");
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiClient<DomainPanorama>(`/domains/${id}/panorama${suffix}`, {
    signal: params?.signal,
  });
}
