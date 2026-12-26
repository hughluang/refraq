import type { DataSchemaBody } from "@/features/entities/definitions/accessLogic";
import type {
  AccessGrant,
  AccessLadder,
  AccessProfile,
  ProfileCellChange,
  AccessRestriction,
  AccessSubject,
  AccessSummary,
  DataReferenceMap,
  DataSchema,
  DataSort,
  PreviewAccessResponse,
} from "@/features/entities/definitions/accessTypes";
import { parseEntityDataJson, stringifyEntityDataJson } from "./entityDataJson";
import { entityDataPath } from "./dataPath";
import type { DataFilter } from "@/features/entities/definitions/entityDataQuery";
import { apiClient } from "@/lib/api";
import type { OffsetPage, PageQuery } from "@/lib/pagination";

export function getAccessSummary(entityId: string) {
  return apiClient<AccessSummary>(`/entities/${entityId}/access`);
}

type SubjectOption = Pick<AccessSubject, "type" | "id"> & {
  display_name: string;
  account?: string;
};

export function searchAccessSubjects(
  entityId: string,
  { type, q, limit, offset, signal }: PageQuery & {
    type: AccessSubject["type"];
    q?: string;
    signal?: AbortSignal;
  },
) {
  const params = new URLSearchParams({ type, limit: String(limit), offset: String(offset) });
  if (q?.trim()) params.set("q", q.trim());
  return apiClient<OffsetPage<SubjectOption>>(
    `/entities/${entityId}/access/subjects?${params}`,
    { signal },
  );
}

export function putLadder(
  entityId: string,
  attributeId: string,
  levels: AccessLadder["levels"],
) {
  return apiClient<{ ladder: AccessLadder; policy_revision: number }>(
    `/entities/${entityId}/access/ladders/${attributeId}`,
    {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ levels }),
    },
  );
}

export function createProfile(
  entityId: string,
  body: {
    key: string;
    name: string;
    description?: string | null;
    columns: { attribute_id: string; level: string }[];
  },
) {
  return apiClient<{ profile: AccessProfile; policy_revision: number }>(
    `/entities/${entityId}/access/profiles`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function patchProfiles(entityId: string, changes: ProfileCellChange[]) {
  return apiClient<{ policy_revision: number }>(`/entities/${entityId}/access/profiles`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ changes }),
  });
}

export function patchProfile(
  entityId: string,
  profileId: string,
  body: {
    name?: string;
    description?: string | null;
    columns?: { attribute_id: string; level: string }[];
  },
) {
  return apiClient<{ profile: AccessProfile; policy_revision: number }>(
    `/entities/${entityId}/access/profiles/${profileId}`,
    {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function deleteProfile(entityId: string, profileId: string) {
  return apiClient<void>(`/entities/${entityId}/access/profiles/${profileId}`, {
    method: "DELETE",
  });
}

export function copyProfile(
  entityId: string,
  body: { source_entity_id: string; source_profile_id: string; key: string; name: string },
) {
  return apiClient<{
    profile: AccessProfile;
    dropped_columns: { attribute_name: string; reason: string }[];
    policy_revision: number;
  }>(`/entities/${entityId}/access/profiles/copy`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function createGrant(
  entityId: string,
  body: {
    subject: { type: string; id: string };
    profile_id: string;
    row_rule: Record<string, unknown> | null;
    actions: string[];
    status?: string;
    valid_until?: string | null;
  },
) {
  return apiClient<{ grant: AccessGrant; policy_revision: number }>(
    `/entities/${entityId}/access/grants`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function patchGrant(
  entityId: string,
  grantId: string,
  body: {
    profile_id?: string;
    row_rule?: Record<string, unknown> | null;
    actions?: string[];
    status?: "active" | "disabled";
    valid_until?: string | null;
  },
) {
  return apiClient<{ grant: AccessGrant; policy_revision: number }>(
    `/entities/${entityId}/access/grants/${grantId}`,
    {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function deleteGrant(entityId: string, grantId: string) {
  return apiClient<void>(`/entities/${entityId}/access/grants/${grantId}`, {
    method: "DELETE",
  });
}

export function createRestriction(
  entityId: string,
  body: {
    applies_to: { mode: string; subjects?: { type: string; id: string }[] };
    row_rule: Record<string, unknown> | null;
    deny_columns: string[];
    ceilings: { attribute_id: string; level: string }[];
    actions: string[];
  },
) {
  return apiClient<{ restriction: AccessRestriction; policy_revision: number }>(
    `/entities/${entityId}/access/restrictions`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function patchRestriction(
  entityId: string,
  restrictionId: string,
  body: {
    applies_to?: { mode: string; subjects?: { type: string; id: string }[] };
    row_rule?: Record<string, unknown> | null;
    deny_columns?: string[];
    ceilings?: { attribute_id: string; level: string }[];
    actions?: string[];
  },
) {
  return apiClient<{ restriction: AccessRestriction; policy_revision: number }>(
    `/entities/${entityId}/access/restrictions/${restrictionId}`,
    {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function deleteRestriction(entityId: string, restrictionId: string) {
  return apiClient<void>(
    `/entities/${entityId}/access/restrictions/${restrictionId}`,
    { method: "DELETE" },
  );
}

export function previewAccess(
  entityId: string,
  body: {
    subject: { type: "user"; id: string };
    narrow?: { type: "user" | "role" | "group"; id?: string } | null;
    include_rows: boolean;
    resolve_references?: boolean;
    filters?: Record<string, unknown> | null;
    limit?: number;
    offset?: number;
  },
) {
  return apiClient<PreviewAccessResponse>(`/entities/${entityId}/access/preview`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: stringifyEntityDataJson(body),
    parseJson: parseEntityDataJson,
  });
}

export type DataQueryBody = DataSchemaBody & {
  filters?: DataFilter;
  sort?: DataSort;
  fields?: string[];
  limit?: number;
  offset?: number;
  total_mode: "none" | "exact";
  resolve_references?: boolean;
  include_clear_user_fields?: boolean;
};

export type CountedDataQuery = DataQueryBody & { total_mode: "exact" };

export function loadDataSchema(tableName: string, body: DataSchemaBody) {
  return apiClient<DataSchema>(entityDataPath(tableName, "schema"), {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

type DataPage = {
  items: Record<string, unknown>[];
  total: number | null;
  has_more: boolean;
  limit: number;
  offset: number;
  references?: DataReferenceMap;
  clear_user_fields?: string[];
};

export function queryDataRows(
  tableName: string,
  body: CountedDataQuery,
): Promise<DataPage & { total: number }>;
export function queryDataRows(tableName: string, body: DataQueryBody): Promise<DataPage>;
export async function queryDataRows(tableName: string, body: DataQueryBody) {
  const page = await apiClient<DataPage>(entityDataPath(tableName, "query"), {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: stringifyEntityDataJson(body),
    parseJson: parseEntityDataJson,
  });
  if (
    body.total_mode === "exact" &&
    (page.total == null || !Number.isSafeInteger(page.total) || page.total < 0)
  ) {
    throw new Error("Entity query did not return a valid exact total");
  }
  return page;
}

export type DataRowLocator =
  | { row_id: number | bigint }
  | { business_key: string | number | bigint };

export function getDataRow(
  tableName: string,
  body: DataSchemaBody & DataRowLocator & { resolve_references?: boolean; include_clear_user_fields?: boolean },
) {
  return apiClient<{ row: Record<string, unknown>; references?: DataReferenceMap; clear_user_fields?: string[] }>(
    entityDataPath(tableName, "get"),
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: stringifyEntityDataJson(body),
      parseJson: parseEntityDataJson,
    },
  );
}
