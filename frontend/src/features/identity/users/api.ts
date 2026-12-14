import type { UserRow } from "@/features/identity/users/types";
import { apiClient } from "@/lib/api";
import type { OffsetPage, PageQuery } from "@/lib/pagination";

export function updateUserRole(userId: string, roleId: string | null) {
  return apiClient<{ user: UserRow }>(`/users/${userId}/role`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ role_id: roleId }),
  });
}

export function listUsers(
  query: PageQuery & {
    q?: string;
    identity_source?: UserRow["identity_source"];
    signal?: AbortSignal;
  },
) {
  const qs = new URLSearchParams({
    limit: String(query.limit),
    offset: String(query.offset),
  });
  if (query.q) qs.set("q", query.q);
  if (query.identity_source) qs.set("identity_source", query.identity_source);
  return apiClient<OffsetPage<UserRow>>(`/users?${qs.toString()}`, {
    signal: query.signal,
  });
}

export type UserLabel = Pick<UserRow, "id" | "display_name" | "account">;

/** Resolve the current selection in bounded batches. Preserve successes on partial failure. */
export async function loadUserLabels(ids: readonly string[], signal: AbortSignal) {
  const distinct = [...new Set(ids.filter(Boolean))];
  const found = new Map<string, UserLabel>();
  const errors = new Map<string, unknown>();
  let offset = 0;
  async function worker() {
    while (offset < distinct.length) {
      if (signal.aborted) return;
      const batch = distinct.slice(offset, offset + 200);
      offset += batch.length;
      try {
        const result = await apiClient<{ items: UserLabel[] }>("/users/labels", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ids: batch }),
          signal,
        });
        for (const user of result.items) found.set(user.id, user);
      } catch (error) {
        if (signal.aborted) return;
        for (const id of batch) errors.set(id, error);
      }
    }
  }
  await Promise.all([worker(), worker()]);
  return { found, errors };
}
