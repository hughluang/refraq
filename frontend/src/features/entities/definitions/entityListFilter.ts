import type { EntityStatus } from "@/features/entities/definitions/publishStatus";
import { apiClient } from "@/lib/api";

export const DEFAULT_ENTITY_LIST_STATUSES = [
  "not_serving",
  "serving",
] as const satisfies readonly EntityStatus[];

const ENTITY_LIST_STATUS_SET = new Set<string>([
  ...DEFAULT_ENTITY_LIST_STATUSES,
  "deprecated",
]);

/** Empty selection matches nothing, so the list must not call the API. */
export function entityListShouldFetch(statuses: readonly string[]): boolean {
  return statuses.length > 0;
}

/**
 * The opening selection is the default. A search term, a Tag, or any other
 * status set is a filter that is off that default.
 */
export function entityListIsFiltered(
  q: string,
  statuses: readonly string[],
  tagIds: readonly string[] = [],
): boolean {
  if (q.trim() !== "") return true;
  if (tagIds.some((id) => id !== "")) return true;
  if (statuses.length !== DEFAULT_ENTITY_LIST_STATUSES.length) return true;
  const selected = new Set(statuses);
  return DEFAULT_ENTITY_LIST_STATUSES.some((status) => !selected.has(status));
}

export type EntityListRequest = {
  q?: string;
  status: EntityStatus[];
  tag_id?: string[];
  tag_match?: "all" | "any";
  domain_id?: string;
  include_subdomains?: boolean;
  uncategorized?: boolean;
  untagged?: boolean;
  publish_status?: string[];
  sort?: "created_desc" | "updated_desc" | "name_asc";
  limit: number;
  offset: number;
};

/** Query the list sends. Null means the empty status selection must not fetch. */
export function entityListRequest(input: {
  q: string;
  statuses: readonly string[];
  tagIds: readonly string[];
  tagMatch?: "all" | "any";
  domainId?: string | null;
  uncategorized?: boolean;
  untagged?: boolean;
  publishStatus?: readonly string[];
  sort?: "created_desc" | "updated_desc" | "name_asc";
  limit: number;
  offset: number;
}): EntityListRequest | null {
  const status = entityListStatuses(input.statuses);
  if (!entityListShouldFetch(status)) return null;
  const request: EntityListRequest = {
    status,
    limit: input.limit,
    offset: input.offset,
  };
  const q = input.q.trim();
  if (q !== "") request.q = q;
  const tagIds = input.tagIds.filter((id) => id !== "");
  if (tagIds.length > 0) {
    request.tag_id = [...tagIds];
    if (input.tagMatch) request.tag_match = input.tagMatch;
  }
  if (input.uncategorized) {
    request.uncategorized = true;
  } else if (input.domainId) {
    request.domain_id = input.domainId;
    request.include_subdomains = true;
  }
  if (input.untagged) request.untagged = true;
  if (input.publishStatus && input.publishStatus.length > 0) {
    request.publish_status = [...input.publishStatus];
  }
  if (input.sort) request.sort = input.sort;
  return request;
}

export function entityListStatuses(values: readonly string[]): EntityStatus[] {
  return values.filter((value): value is EntityStatus =>
    ENTITY_LIST_STATUS_SET.has(value),
  );
}

export type EntitySavedQuery = {
  q: string;
  status: EntityStatus[];
  tag_ids: string[];
  tag_match?: "all" | "any";
  domain_id?: string | null;
  uncategorized?: boolean;
  untagged?: boolean;
  publish_status?: string[];
  group_by?: "none" | "domain";
  sort?: "created_desc" | "updated_desc" | "name_asc";
};

export type EntitySavedFilter = {
  id: string;
  name: string;
  query: EntitySavedQuery;
};

type EntitySavedFilterWire = EntitySavedFilter & {
  list: string;
  created_at: string;
  updated_at: string;
};

function asEntityFilter(record: EntitySavedFilterWire): EntitySavedFilter {
  return { id: record.id, name: record.name, query: record.query };
}

/** The caller's Entity filters and the one remembered for the next visit. */
export async function loadEntitySavedFilters(): Promise<{
  filters: EntitySavedFilter[];
  rememberedId: string | null;
}> {
  const [page, memory] = await Promise.all([
    apiClient<{ items: EntitySavedFilterWire[] }>(
      "/saved-filters?list=entities&limit=50",
    ),
    apiClient<{ saved_filter_id: string | null }>(
      "/saved-filters/default?list=entities",
    ),
  ]);
  const filters = page.items.map(asEntityFilter);
  const rememberedId = filters.some((item) => item.id === memory.saved_filter_id)
    ? memory.saved_filter_id
    : null;
  return { filters, rememberedId };
}

export function createEntitySavedFilter(name: string, query: EntitySavedQuery) {
  return apiClient<{ saved_filter: EntitySavedFilterWire }>("/saved-filters", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ list: "entities", name, query }),
  });
}

export function patchEntitySavedFilter(
  id: string,
  body: { name?: string; query: EntitySavedQuery },
) {
  return apiClient<{ saved_filter: EntitySavedFilterWire }>(
    `/saved-filters/${id}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function rememberEntitySavedFilter(id: string | null) {
  return apiClient<{ saved_filter_id: string | null }>("/saved-filters/default", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ list: "entities", saved_filter_id: id }),
  });
}

export function deleteEntitySavedFilter(id: string) {
  return apiClient<void>(`/saved-filters/${id}`, { method: "DELETE" });
}
