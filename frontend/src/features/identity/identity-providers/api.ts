import { apiClient } from "@/lib/api";
import type { OffsetPage, PageQuery } from "@/lib/pagination";
import type {
  ClaimPendingBody,
  IdentityProvider,
  IdentityProviderTestResult,
  IdentityProviderWrite,
  PendingFederatedIdentity,
  ScimToken,
} from "@/features/identity/identity-providers/types";

function pageSuffix(
  params?: PageQuery & { q?: string; enabled?: boolean },
): string {
  const qs = new URLSearchParams();
  if (params?.limit != null) qs.set("limit", String(params.limit));
  if (params?.offset != null) qs.set("offset", String(params.offset));
  if (params?.q) qs.set("q", params.q);
  if (params?.enabled != null) qs.set("enabled", String(params.enabled));
  const query = qs.toString();
  return query ? `?${query}` : "";
}

export function listIdentityProviders(
  params?: PageQuery & { q?: string; enabled?: boolean },
) {
  return apiClient<OffsetPage<IdentityProvider>>(
    `/identity-providers${pageSuffix(params)}`,
  );
}

export function getIdentityProvider(id: string) {
  return apiClient<{ provider: IdentityProvider }>(`/identity-providers/${id}`);
}

export function discoverIdentityProviderPreview(issuer: string) {
  return apiClient<IdentityProviderTestResult>(
    "/identity-providers/discover-preview",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ issuer }),
    },
  );
}

export function createIdentityProvider(body: IdentityProviderWrite) {
  return apiClient<{ provider: IdentityProvider }>("/identity-providers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function patchIdentityProvider(
  id: string,
  body: Partial<IdentityProviderWrite>,
  options?: { disableBoundUsers?: boolean },
) {
  const suffix = options?.disableBoundUsers ? "?disable_bound_users=true" : "";
  return apiClient<{ provider: IdentityProvider }>(
    `/identity-providers/${id}${suffix}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function testIdentityProvider(id: string) {
  return apiClient<IdentityProviderTestResult>(
    `/identity-providers/${id}/test`,
    { method: "POST" },
  );
}

export function deleteIdentityProvider(
  id: string,
  options?: { disableBoundUsers?: boolean },
) {
  const suffix = options?.disableBoundUsers ? "?disable_bound_users=true" : "";
  return apiClient<{ bound_user_count: number }>(
    `/identity-providers/${id}${suffix}`,
    { method: "DELETE" },
  );
}

export function listScimTokens(providerId: string) {
  return apiClient<{ items: ScimToken[] }>(
    `/identity-providers/${providerId}/scim-tokens`,
  );
}

export function createScimToken(providerId: string, name: string) {
  return apiClient<{ scim_token: ScimToken; token: string }>(
    `/identity-providers/${providerId}/scim-tokens`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
  );
}

export function revokeScimToken(providerId: string, tokenId: string) {
  return apiClient<void>(
    `/identity-providers/${providerId}/scim-tokens/${tokenId}`,
    { method: "DELETE" },
  );
}

export function listPendingFederatedIdentities(params?: PageQuery) {
  return apiClient<OffsetPage<PendingFederatedIdentity>>(
    `/users/pending-federated-identities${pageSuffix(params)}`,
  );
}

export function claimPendingFederatedIdentity(
  id: string,
  body: ClaimPendingBody,
) {
  return apiClient<{ user: { id: string } }>(
    `/users/pending-federated-identities/${id}/claim`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function unfederateUser(id: string, password: string) {
  return apiClient<{ user: { id: string } }>(`/users/${id}/unfederate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
}
