import type { UserRow } from "@/features/identity/users/types";
import { apiClient } from "@/lib/api";
import type { OffsetPage, PageQuery } from "@/lib/pagination";

export type UserEntityManagementContribution = {
  kind: "global" | "direct" | "role" | "group";
  subject_name?: string | null;
  capabilities: Array<"definition" | "access_policy">;
  effective: boolean;
  missing_permissions?: string[];
};

export type UserEntityManagementItem = {
  entity_id: string;
  name: string;
  table_name: string;
  effective_capabilities: Array<"definition" | "access_policy">;
  suspended_capabilities: Array<"definition" | "access_policy">;
  contributions: UserEntityManagementContribution[];
};

export type UserEntityManagement = {
  global_capabilities: Array<"definition" | "access_policy">;
  items: UserEntityManagementItem[];
};

export function getUserEntityManagement(userId: string) {
  return apiClient<UserEntityManagement>(`/users/${userId}/entity-management`);
}

export function replaceUserRoles(
  userId: string,
  roleIds: string[],
  baseRevision: number,
) {
  return apiClient<{ user: UserRow }>(`/users/${userId}/roles`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ role_ids: roleIds, base_revision: baseRevision }),
  });
}

export function patchUserRoleAssignments(body: {
  users: Array<{ id: string; base_revision: number }>;
  add_role_ids: string[];
  remove_role_ids: string[];
}) {
  return apiClient<{ items: UserRow[] }>("/users/role-assignments", {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type UserRoleAssignmentPreviewItem = {
  user_id: string;
  permissions_gained: string[];
  permissions_lost: string[];
  high_impact: string[];
  actor_self_risk: boolean;
};

export function previewUserRoleAssignments(body: Record<string, unknown>) {
  return apiClient<{ items: UserRoleAssignmentPreviewItem[] }>(
    "/users/role-assignments/preview",
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function getUserEffectivePermissions(userId: string) {
  return apiClient<{ items: Array<{ permission: string; role_ids: string[] }> }>(
    `/users/${userId}/effective-permissions`,
  );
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
