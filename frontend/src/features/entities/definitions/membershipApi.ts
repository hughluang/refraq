import { apiClient } from "@/lib/api";

export type MembershipSubject = {
  type: "user" | "role" | "group";
  id: string;
  display_name: string | null;
  missing: boolean;
  account?: string | null;
};

export type EntityMembership = {
  id: string;
  entity_id: string;
  subject: MembershipSubject;
  capabilities: Array<"definition" | "access_policy">;
  created_at: string;
  updated_at: string;
};

export function listEntityMemberships(entityId: string) {
  return apiClient<{ items: EntityMembership[] }>(`/entities/${entityId}/memberships`);
}

export function createEntityMembership(
  entityId: string,
  body: {
    subject: { type: "user" | "role" | "group"; id: string };
    capabilities: Array<"definition" | "access_policy">;
  },
) {
  return apiClient<{ membership: EntityMembership }>(`/entities/${entityId}/memberships`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function patchEntityMembership(
  entityId: string,
  membershipId: string,
  capabilities: Array<"definition" | "access_policy">,
) {
  return apiClient<{ membership: EntityMembership }>(
    `/entities/${entityId}/memberships/${membershipId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capabilities }),
    },
  );
}

export function deleteEntityMembership(entityId: string, membershipId: string) {
  return apiClient<void>(`/entities/${entityId}/memberships/${membershipId}`, {
    method: "DELETE",
  });
}
