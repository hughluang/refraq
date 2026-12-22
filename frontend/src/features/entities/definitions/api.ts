import { apiClient } from "@/lib/api";

import type { EntityStatus } from "@/features/entities/definitions/publishStatus";

import type {
  BusinessEntity,
  ChangeLogEntrySummary,
  ChangeLogPage,
  EntityCreate,
  EntityFacets,
  EntityJobEnqueue,
  EntityPatch,
  EntityTag,
  EntityVersion,
  ShapeWrite,
} from "./types";

export type OffsetPage<T> = {
  items: T[];
  total: number;
  limit: number;
  offset: number;
};

function querySuffix(
  params?: Record<
    string,
    string | number | boolean | readonly string[] | undefined
  >,
) {
  const qs = new URLSearchParams();
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === "") continue;
      if (Array.isArray(value)) {
        for (const item of value) {
          if (item !== "") qs.append(key, item);
        }
        continue;
      }
      qs.set(key, String(value));
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

export function listEntities(params?: {
  q?: string;
  status?: readonly EntityStatus[];
  tag_id?: readonly string[];
  tag_match?: "all" | "any";
  domain_id?: string;
  include_subdomains?: boolean;
  uncategorized?: boolean;
  untagged?: boolean;
  publish_status?: readonly string[];
  sort?: "created_desc" | "updated_desc" | "name_asc";
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}) {
  const { signal, ...query } = params ?? {};
  return apiClient<OffsetPage<BusinessEntity>>(`/entities${querySuffix(query)}`, {
    signal,
  });
}

export function fetchEntityFacets(init?: { signal?: AbortSignal }) {
  return apiClient<EntityFacets>("/entities/facets", { signal: init?.signal });
}

export function setEntityDomain(entityId: string, domainId: string | null) {
  return apiClient<{ entity: BusinessEntity }>(`/entities/${entityId}/domain`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ domain_id: domainId }),
  });
}

export function bulkSetEntityDomain(
  entityIds: string[],
  domainId: string | null,
) {
  return apiClient<{ items: BusinessEntity[] }>("/entities/domain", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entity_ids: entityIds, domain_id: domainId }),
  });
}

export function createEntity(body: EntityCreate) {
  return apiClient<{ entity: BusinessEntity }>("/entities", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type EntitySummary = {
  id: string;
  name: string;
  table_name: string;
  status: "not_serving" | "serving" | "deprecated";
  change_log_enabled: boolean;
  management_capabilities?: {
    definition: boolean;
    access_policy: boolean;
    view_memberships: boolean;
    manage_memberships: boolean;
  };
};

export function listEntitySummaries(params?: {
  limit?: number;
  offset?: number;
  q?: string;
  purpose?: "browse" | "membership" | "access_policy";
  signal?: AbortSignal;
}) {
  const { signal, ...query } = params ?? {};
  return apiClient<OffsetPage<EntitySummary>>(
    `/entities/summaries${querySuffix(query)}`,
    { signal },
  );
}

export function getEntitySummary(
  id: string,
  init?: { signal?: AbortSignal; purpose?: "browse" | "membership" | "access_policy" },
) {
  const { signal, purpose } = init ?? {};
  return apiClient<EntitySummary>(
    `/entities/${id}/summary${querySuffix({ purpose })}`,
    { signal },
  );
}

export function getEntity(id: string, init?: { signal?: AbortSignal }) {
  return apiClient<{ entity: BusinessEntity }>(`/entities/${id}`, {
    signal: init?.signal,
  });
}

export function listEntityChangeLog(
  entityId: string,
  params?: {
    cursor?: string;
    operation?: string;
    source?: string;
    subject?: string;
    row_identity?: string;
    version_id?: string;
    row_id?: string;
    occurred_from?: string;
    occurred_to?: string;
    signal?: AbortSignal;
  },
) {
  const { signal, ...query } = params ?? {};
  return apiClient<ChangeLogPage>(
    `/entities/${entityId}/change-log${querySuffix(query)}`,
    { signal },
  );
}

export function getEntityChangeLogEntry(
  entityId: string,
  sequence: number,
  init?: { signal?: AbortSignal },
) {
  return apiClient<ChangeLogEntrySummary>(
    `/entities/${entityId}/change-log/${sequence}`,
    { signal: init?.signal },
  );
}

export function patchEntity(id: string, body: EntityPatch) {
  return apiClient<{ entity: BusinessEntity }>(`/entities/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function setEntityTitleAttribute(id: string, titleAttribute: string | null) {
  return apiClient<{ entity: BusinessEntity }>(`/entities/${id}/title-attribute`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title_attribute: titleAttribute }),
  });
}

export function addEntityTags(body: { entity_ids: string[]; tag_ids: string[] }) {
  return apiClient<{ subjects: { id: string; tags: EntityTag[]; tag_revision: number }[] }>(
    "/entities/tags/add",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function removeEntityTags(body: { entity_ids: string[]; tag_ids: string[] }) {
  return apiClient<{ subjects: { id: string; tags: EntityTag[]; tag_revision: number }[] }>(
    "/entities/tags/remove",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function replaceEntityTags(
  id: string,
  body: { base_revision: number; tag_ids: string[]; names: string[] },
) {
  return apiClient<{ tags: EntityTag[]; tag_revision: number }>(
    `/entities/${id}/tags`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function deleteEntity(id: string) {
  return apiClient<void>(`/entities/${id}`, { method: "DELETE" });
}

export function listVersions(
  entityId: string,
  params?: { limit?: number; offset?: number },
) {
  return apiClient<OffsetPage<EntityVersion>>(
    `/entities/${entityId}/versions${querySuffix(params)}`,
  );
}

export function openVersion(entityId: string, body: ShapeWrite) {
  return apiClient<{ version: EntityVersion }>(
    `/entities/${entityId}/versions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function getVersion(entityId: string, versionId: string) {
  return apiClient<{ version: EntityVersion }>(
    `/entities/${entityId}/versions/${versionId}`,
  );
}

export type IncompatibleWriteNode = {
  channel_id: string;
  channel_name: string;
  node_id: string;
  node_name: string;
  on_incompatible_head: string;
  reasons: string[];
};

export type ChangeLogPublishEffect = "delete_all" | "delete_expired" | "none";

type PreserveRowsPreview = {
  eligible: boolean;
  blockers: string[];
  removed_attributes: string[];
  affected_channels: {
    channel_id: string | null;
    name: string | null;
    role: "read" | "write";
    sql_only: boolean;
  }[];
  affected_policies: Partial<Record<"profiles" | "grants" | "restrictions", string[]>>;
};

export type AllClearPublishEffect = {
  added_attributes: string[];
  removed_attributes: string[];
  expands_access: boolean;
};

export type PublishPreview = {
  incompatible_write_nodes: IncompatibleWriteNode[];
  change_log_effect: ChangeLogPublishEffect;
  preserve_rows: PreserveRowsPreview;
  all_clear_effect?: AllClearPublishEffect;
};

export function previewEntityPublish(entityId: string, versionId: string) {
  return apiClient<PublishPreview>(`/entities/${entityId}/versions/${versionId}/publish/preview`, {
    method: "POST",
  });
}

export function publishVersion(
  entityId: string,
  versionId: string,
  preserveRows?: boolean,
) {
  const path = `/entities/${entityId}/versions/${versionId}/publish`;
  // A retry without a selection reuses the active attempt's copy mode.
  if (preserveRows === undefined) {
    return apiClient<EntityJobEnqueue>(path, { method: "POST" });
  }
  return apiClient<EntityJobEnqueue>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ preserve_rows: preserveRows }),
  });
}

export function deprecateEntity(entityId: string) {
  return apiClient<{ entity: BusinessEntity }>(
    `/entities/${entityId}/deprecate`,
    { method: "POST" },
  );
}

export function enqueueDropTable(entityId: string, versionId: string) {
  return apiClient<EntityJobEnqueue>(
    `/entities/${entityId}/versions/${versionId}/drop-table`,
    { method: "POST" },
  );
}
