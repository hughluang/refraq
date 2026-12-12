import { apiClient } from "@/lib/api";

export type ChannelListRequest = {
  q?: string;
  active?: boolean;
  tag_id?: string[];
  tag_match?: "all" | "any";
  domain_id?: string;
  include_subdomains?: boolean;
  uncategorized?: boolean;
  untagged?: boolean;
  trigger_type?: string;
  health?: "failing" | "never_published" | "draft_ahead";
  entity_id?: string;
  sort?: "updated_desc" | "created_desc" | "name_asc";
  limit: number;
  offset: number;
};

/** Query the Channel list sends. Activation and Tags stay omitted until chosen. */
export function channelListRequest(input: {
  q: string;
  active: string;
  tagIds: readonly string[];
  tagMatch?: "all" | "any";
  domainId?: string | null;
  uncategorized?: boolean;
  untagged?: boolean;
  triggerType?: string | null;
  health?: "failing" | "never_published" | "draft_ahead" | null;
  entityId?: string | null;
  sort?: "updated_desc" | "created_desc" | "name_asc";
  limit: number;
  offset: number;
}): ChannelListRequest {
  const request: ChannelListRequest = {
    limit: input.limit,
    offset: input.offset,
  };
  const q = input.q.trim();
  if (q !== "") request.q = q;
  if (input.active === "true") request.active = true;
  else if (input.active === "false") request.active = false;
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
  if (input.triggerType) request.trigger_type = input.triggerType;
  if (input.health) request.health = input.health;
  if (input.entityId) request.entity_id = input.entityId;
  if (input.sort) request.sort = input.sort;
  return request;
}

export type ChannelSavedQuery = {
  q: string;
  active: boolean | null;
  tag_ids: string[];
  tag_match?: "all" | "any";
  domain_id?: string | null;
  uncategorized?: boolean;
  untagged?: boolean;
  trigger_type?: string | null;
  health?: "failing" | "never_published" | "draft_ahead" | null;
  group_by?: "none" | "domain";
  sort?: "updated_desc" | "created_desc" | "name_asc";
};

export type ChannelSavedFilter = {
  id: string;
  name: string;
  query: ChannelSavedQuery;
};

type ChannelSavedFilterWire = ChannelSavedFilter & {
  list: string;
  created_at: string;
  updated_at: string;
};

function asChannelFilter(record: ChannelSavedFilterWire): ChannelSavedFilter {
  return { id: record.id, name: record.name, query: record.query };
}

/** The caller's Channel filters and the one remembered for the next visit. */
export async function loadChannelSavedFilters(): Promise<{
  filters: ChannelSavedFilter[];
  rememberedId: string | null;
}> {
  const [page, memory] = await Promise.all([
    apiClient<{ items: ChannelSavedFilterWire[] }>(
      "/saved-filters?list=channels&limit=50",
    ),
    apiClient<{ saved_filter_id: string | null }>(
      "/saved-filters/default?list=channels",
    ),
  ]);
  const filters = page.items.map(asChannelFilter);
  const rememberedId = filters.some((item) => item.id === memory.saved_filter_id)
    ? memory.saved_filter_id
    : null;
  return { filters, rememberedId };
}

export function createChannelSavedFilter(name: string, query: ChannelSavedQuery) {
  return apiClient<{ saved_filter: ChannelSavedFilterWire }>("/saved-filters", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ list: "channels", name, query }),
  });
}

export function patchChannelSavedFilter(
  id: string,
  body: { name?: string; query: ChannelSavedQuery },
) {
  return apiClient<{ saved_filter: ChannelSavedFilterWire }>(
    `/saved-filters/${id}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function rememberChannelSavedFilter(id: string | null) {
  return apiClient<{ saved_filter_id: string | null }>("/saved-filters/default", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ list: "channels", saved_filter_id: id }),
  });
}

export function deleteChannelSavedFilter(id: string) {
  return apiClient<void>(`/saved-filters/${id}`, { method: "DELETE" });
}
