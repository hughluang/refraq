import { apiClient } from "@/lib/api";
import type { OffsetPage } from "@/lib/pagination";

import type {
  Channel,
  ChannelDraft,
  ChannelFacets,
  ChannelHealth,
  ChannelHealthWindow,
  ChannelTag,
  ChannelRun,
  ChannelRunDetail,
  ChannelVersion,
  Confirmation,
  DatasetRowsPage,
  ExecutionOutputPage,
  NodeExecution,
  NodeSample,
  NodeSampleScopeInput,
  ContainerRound,
  ExpressionContext,
  Graph,
  GraphProblem,
  ChannelDatasetListItem,
  DatasetCapacity,
  NodeTypeSpec,
  RefinedPort,
  TemplatePreviewResult,
} from "@/features/channels/types";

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

export function listNodeTypes() {
  return apiClient<{ items: NodeTypeSpec[] }>("/channel-node-types");
}

export function getDatasetCapacity() {
  return apiClient<DatasetCapacity>("/channel-dataset-capacity");
}

export function listChannelDatasets(params?: { limit?: number; offset?: number }) {
  return apiClient<OffsetPage<ChannelDatasetListItem>>(
    `/channel-datasets${querySuffix(params)}`,
  );
}

export function listChannels(params?: {
  q?: string;
  active?: boolean;
  tag_id?: readonly string[];
  tag_match?: "all" | "any";
  published_trigger_type?: string;
  trigger_type?: string;
  domain_id?: string;
  include_subdomains?: boolean;
  uncategorized?: boolean;
  untagged?: boolean;
  health?: "failing" | "never_published" | "draft_ahead";
  entity_id?: string;
  sort?: "updated_desc" | "created_desc" | "name_asc";
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}) {
  const { signal, ...query } = params ?? {};
  return apiClient<OffsetPage<Channel>>(`/channels${querySuffix(query)}`, {
    signal,
  });
}

export function fetchChannelFacets(init?: { signal?: AbortSignal }) {
  return apiClient<ChannelFacets>("/channels/facets", {
    signal: init?.signal,
  });
}

export function fetchChannelHealth(params?: {
  channelId?: string;
  domainId?: string;
  window?: ChannelHealthWindow;
  signal?: AbortSignal;
}) {
  const path = params?.channelId
    ? `/channels/${params.channelId}/health`
    : "/channels/health";
  return apiClient<ChannelHealth>(
    `${path}${querySuffix({
      domain_id: params?.channelId ? undefined : params?.domainId,
      window: params?.window,
    })}`,
    { signal: params?.signal },
  );
}

export function setChannelDomain(channelId: string, domainId: string | null) {
  return apiClient<{ channel: Channel }>(`/channels/${channelId}/domain`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ domain_id: domainId }),
  });
}

export function bulkSetChannelDomain(
  channelIds: string[],
  domainId: string | null,
) {
  return apiClient<{ items: Channel[] }>("/channels/domain", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ channel_ids: channelIds, domain_id: domainId }),
  });
}

export function createChannel(body: {
  name: string;
  description: string | null;
  tags?: { tag_ids: string[]; names: string[] };
  domain_id?: string | null;
}) {
  return apiClient<{ channel: Channel }>("/channels", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getChannel(id: string) {
  return apiClient<{ channel: Channel }>(`/channels/${id}`);
}

export function addChannelTags(body: { channel_ids: string[]; tag_ids: string[] }) {
  return apiClient<{ subjects: { id: string; tags: ChannelTag[]; tag_revision: number }[] }>(
    "/channels/tags/add",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function removeChannelTags(body: { channel_ids: string[]; tag_ids: string[] }) {
  return apiClient<{ subjects: { id: string; tags: ChannelTag[]; tag_revision: number }[] }>(
    "/channels/tags/remove",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function replaceChannelTags(
  id: string,
  body: { base_revision: number; tag_ids: string[]; names: string[] },
) {
  return apiClient<{ tags: ChannelTag[]; tag_revision: number }>(
    `/channels/${id}/tags`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function patchChannel(
  id: string,
  body: { name?: string; description?: string | null },
) {
  return apiClient<{ channel: Channel }>(`/channels/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function activateChannel(id: string) {
  return apiClient<{ channel: Channel }>(`/channels/${id}/activate`, {
    method: "POST",
  });
}

export function deactivateChannel(id: string) {
  return apiClient<{ channel: Channel }>(`/channels/${id}/deactivate`, {
    method: "POST",
  });
}

export function deleteChannel(id: string) {
  return apiClient<void>(`/channels/${id}`, { method: "DELETE" });
}

export function getDraft(id: string) {
  return apiClient<ChannelDraft>(`/channels/${id}/draft`);
}

export function saveDraft(
  id: string,
  body: { base_revision: number; graph: Graph },
) {
  return apiClient<ChannelDraft>(`/channels/${id}/draft`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type DraftValidation = {
  valid: boolean;
  problems: GraphProblem[];
  ports: RefinedPort[];
  context: ExpressionContext;
};

export function validateDraft(id: string, graph: Graph) {
  return apiClient<DraftValidation>(`/channels/${id}/draft/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ graph }),
  });
}

export function previewPublish(id: string) {
  return apiClient<Confirmation>(`/channels/${id}/publish/preview`, {
    method: "POST",
  });
}

export function publishChannel(id: string, { draft_revision }: Confirmation) {
  return apiClient<{ version: ChannelVersion; confirmation: Confirmation }>(
    `/channels/${id}/publish`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        draft_revision,
      }),
    },
  );
}

export function getVersion(id: string, number: number) {
  return apiClient<{ version: ChannelVersion }>(`/channels/${id}/versions/${number}`);
}

export function rerunRun(id: string, jobId: string) {
  return apiClient<{ run: ChannelRun }>(`/channels/${id}/runs/${jobId}/rerun`, {
    method: "POST",
  });
}

export function startRun(
  id: string,
  body: {
    target: "draft" | "published";
    ignore_checkpoints?: boolean;
    stop_at_node_id?: string | null;
  },
) {
  return apiClient<{ run: ChannelRun }>(`/channels/${id}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function listRuns(
  id: string,
  params?: { status?: string; target?: string; limit?: number; offset?: number },
  init?: { signal?: AbortSignal },
) {
  return apiClient<OffsetPage<ChannelRun>>(
    `/channels/${id}/runs${querySuffix(params)}`,
    init,
  );
}

export type InboundRejection = {
  id: string;
  channel_id: string;
  node_id: string;
  path: string;
  received_at: string;
  reason: string;
  method: string;
  headers: Record<string, string>;
  query: Record<string, string>;
  body: string | null;
};

export type InboundRejectionPage = OffsetPage<InboundRejection> & {
  hit_count: number;
};

export function listInboundRejections(
  id: string,
  params?: { limit?: number; offset?: number },
  init?: { signal?: AbortSignal },
) {
  return apiClient<InboundRejectionPage>(
    `/channels/${id}/inbound-rejections${querySuffix(params)}`,
    init,
  );
}

export function getRun(id: string, jobId: string, init?: { signal?: AbortSignal }) {
  return apiClient<ChannelRunDetail>(`/channels/${id}/runs/${jobId}`, init);
}

export function listExecutions(
  id: string,
  jobId: string,
  params?: {
    node_id?: string;
    container_seq?: number;
    round?: number;
    status?: string;
    limit?: number;
    offset?: number;
  },
  init?: { signal?: AbortSignal },
) {
  return apiClient<OffsetPage<NodeExecution>>(
    `/channels/${id}/runs/${jobId}/executions${querySuffix(params)}`,
    init,
  );
}

export function listDatasetRows(
  id: string,
  jobId: string,
  datasetId: string,
  params?: { after_ord?: number; limit?: number },
  init?: { signal?: AbortSignal },
) {
  return apiClient<DatasetRowsPage>(
    `/channels/${id}/runs/${jobId}/datasets/${datasetId}/rows${querySuffix(params)}`,
    init,
  );
}

export function nodeSample(
  id: string,
  jobId: string,
  body: {
    graph: Graph;
    node_id: string;
    scope?: readonly NodeSampleScopeInput[];
    container_round?: number;
  },
) {
  return apiClient<NodeSample>(`/channels/${id}/runs/${jobId}/node-sample`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function listRounds(
  id: string,
  jobId: string,
  seq: number,
  params?: { limit?: number; offset?: number },
) {
  return apiClient<OffsetPage<ContainerRound>>(
    `/channels/${id}/runs/${jobId}/executions/${seq}/rounds${querySuffix(params)}`,
  );
}

export function getExecutionOutput(
  id: string,
  jobId: string,
  seq: number,
  params?: { path?: string; limit?: number; offset?: number },
) {
  return apiClient<ExecutionOutputPage>(
    `/channels/${id}/runs/${jobId}/executions/${seq}/output${querySuffix(params)}`,
  );
}

export function previewTemplate(
  id: string,
  jobId: string,
  body: {
    graph: Graph;
    node_id: string;
    path: readonly (string | number)[];
    scope?: readonly NodeSampleScopeInput[];
  },
) {
  return apiClient<TemplatePreviewResult>(`/channels/${id}/runs/${jobId}/template-preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type ChannelVariable = {
  name: string;
  value: unknown;
  expires_at: string | null;
  updated_at: string;
};

export function listChannelVariables(
  id: string,
  params?: { limit?: number; offset?: number },
) {
  return apiClient<OffsetPage<ChannelVariable>>(
    `/channels/${id}/variables${querySuffix(params)}`,
  );
}

export function deleteChannelVariable(id: string, name: string) {
  return apiClient<void>(`/channels/${id}/variables/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
}

export function listVersions(
  id: string,
  params?: { limit?: number; offset?: number },
) {
  return apiClient<OffsetPage<ChannelVersion>>(
    `/channels/${id}/versions${querySuffix(params)}`,
  );
}
