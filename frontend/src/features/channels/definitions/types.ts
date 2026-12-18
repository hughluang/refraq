import type { SchemaObject } from "@/features/channels/definitions/configSchemaForm";
import type { DomainRef } from "@/features/domains/types";

export type GraphNode = {
  id: string;
  ref: string;
  type: string;
  name: string;
  position: { x: number; y: number };
  /** For node id whose frame contains this node. Position is then relative to that frame. Absent when the node is on the canvas root. */
  parent?: string;
  config: Record<string, unknown>;
  on_error: "stop" | "continue" | "error_output";
  retry: { max_tries: number; wait_sec: number } | null;
  type_version?: number;
  execution_order?: number;
};

export type GraphEdge = {
  id: string;
  source: { node_id: string; port: string };
  target: { node_id: string; port: string };
};

/** A canvas note. It is not an executable node and is omitted from `nodes`. */
export type GraphNote = {
  id: string;
  position: { x: number; y: number };
  size: { width: number; height: number };
  text: string;
};

export type GraphSettings = {
  run_timeout_sec: number | null;
  run_retry_limit?: number | null;
  error_channel_id: string | null;
  /** Absent means keep. A published run uses the version's values. */
  keep_succeeded_runs?: boolean;
  keep_failed_runs?: boolean;
  keep_test_runs?: boolean;
  concurrency?: "allow" | "forbid";
};

export type Graph = {
  layout?: { mode: "auto" | "manual" };
  nodes: GraphNode[];
  edges: GraphEdge[];
  settings: GraphSettings;
  /** Absent when the stored graph has no notes. An empty list is not written. */
  notes?: GraphNote[];
};

export type ChannelTag = {
  id: string;
  name: string;
};

export type ChannelEntityTarget = {
  entity_id: string;
  name?: string | null;
  table_name?: string | null;
  inaccessible?: boolean;
};

export type ChannelEntityTargets = {
  writes: ChannelEntityTarget[];
  reads: ChannelEntityTarget[];
};

export type ChannelFacets = {
  total: number;
  by_state: Record<string, number>;
  by_trigger: Record<string, number>;
  by_domain: { domain_id: string; count: number }[];
  uncategorized_count: number;
  untagged_count: number;
  top_tags: { id: string; name: string; count: number }[];
};

export type Channel = {
  id: string;
  name: string;
  description: string | null;
  active: boolean;
  draft_revision: number;
  draft_updated_at: string;
  latest_version: {
    number: number;
    published_at: string;
    trigger_type?: string | null;
  } | null;
  failure_streak: number;
  persistently_failing: boolean;
  tags: ChannelTag[];
  tag_revision: number;
  domain?: DomainRef | null;
  effective_trigger_type?: string | null;
  draft_ahead?: boolean;
  entity_targets?: ChannelEntityTargets;
  created_at: string;
  updated_at: string;
};

/** Response-only Source label. An inaccessible marker has neither key nor name. */
export type SourceDisplay = {
  source_id: string;
  key?: string;
  name?: string;
  inaccessible?: boolean;
};

export type ChannelDraft = {
  draft_revision: number;
  draft_updated_at: string;
  graph: Graph;
  source_displays?: SourceDisplay[];
};

export type RunNodeLabel = {
  id: string;
  name: string;
  ref?: string;
};

export type ChannelRun = {
  is_delayed_recovery: boolean;
  scheduled_for: string | null;
  job_id: string;
  status: string;
  outcome: string | null;
  target: "draft" | "published";
  version: number | null;
  draft_revision: number | null;
  trigger_kind: string | null;
  trigger_ref: string | null;
  trigger_node_id: string;
  trigger_actor_name: string | null;
  trigger_schedule_name: string | null;
  caller?: {
    channel_id: string;
    channel_name: string;
    job_id: string;
  } | null;
  ignore_checkpoints: boolean;
  stop_at_node_id?: string | null;
  failed_node_id: string | null;
  stopped_node_id?: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
  error_message: string | null;
  /** Snapshot node labels. Present on a run list item; absent on other run reads. */
  nodes?: RunNodeLabel[];
};

export type NodeStatusName = "running" | "succeeded" | "failed" | "skipped" | "cancelled";

export type NodeSummary = {
  node_id: string;
  execution_count: number;
  status_counts: Partial<Record<NodeStatusName, number>>;
};

export type NodeExecution = {
  seq: number;
  node_id: string;
  container_seq: number | null;
  round: number | null;
  status: NodeStatusName;
  started_at: string | null;
  finished_at: string | null;
  input_preview: Record<string, { value?: unknown; error?: SampleError }> | null;
  input_truncated: boolean;
  input_totals: Record<string, number> | null;
  output_bytes: number;
  output_preview: unknown;
  output_truncated: boolean;
  preview_only: boolean;
  preview_totals: Record<string, number>;
  error_code: string | null;
  error_message: string | null;
  error_detail: Record<string, unknown> | null;
};

export type DatasetRowsPage = {
  items: Record<string, unknown>[];
  limit: number;
  next_after_ord: number | null;
};

export type ChannelRunDetail = {
  run: ChannelRun;
  graph: Graph | null;
  node_summaries: NodeSummary[];
};

export type ExecutionOutputPage =
  | { value: unknown }
  | { items: unknown[]; total: number; limit: number; offset: number };

export type TemplatePreviewBinding = {
  node_id: string;
  seq?: number;
  source: "execution" | "round_step";
};

/** One template field evaluated against a recorded run. */
export type TemplatePreviewResult =
  | {
      state: "ok";
      value: unknown;
      truncated: boolean;
      scope?: NodeSampleScopeLevel[];
      bindings?: TemplatePreviewBinding[];
    }
  | {
      state: "failed";
      code: string;
      message: string;
      scope?: NodeSampleScopeLevel[];
      bindings?: TemplatePreviewBinding[];
    }
  | {
      state: "missing";
      node_ids: string[];
      context: boolean;
      scope?: NodeSampleScopeLevel[];
      bindings?: TemplatePreviewBinding[];
    };

export type ChannelVersion = {
  channel_id: string;
  number: number;
  graph?: Graph;
  source_displays?: SourceDisplay[];
  published_at: string;
  published_by_user_id: string;
  published_by_name: string | null;
};

export type Confirmation = {
  draft_revision: number;
  runs_to_cancel: { job_id: string; version: number; started_at: string }[];
  missing_run_timeout: boolean;
};

export type GraphProblem = {
  code: string;
  node_id: string | null;
  edge_id: string | null;
  path: readonly (string | number)[];
  detail: string;
  severity?: "error" | "warning";
};

export type RefinedPort = {
  node_id: string;
  port: string;
  direction: "input" | "output";
  coarse_type: string;
  schema: SchemaObject | null;
};

export type ExpressionContext = {
  channel: SchemaObject;
  run: SchemaObject;
  platform: SchemaObject;
};

export type NodeTypePort = {
  port: string;
  description: string;
  coarse_type?: string;
};

/** How a node type's stored success output is shown. */
export type OutputViewKind = "record" | "rows" | "dataset" | "counts" | "container" | "value";

export type OutputView = {
  kind: OutputViewKind;
  /** List key when `kind` is `rows`. */
  rows?: string;
  /** Dataset Reference key when `kind` is `dataset`. */
  dataset?: string;
  /** Round-step key that holds the round's data when `kind` is `container`. */
  item?: string;
  /** Top-level measure keys, in display order. */
  metrics: string[];
};

/** One frame of a Node Sample scope, as the server returns it. */
export type NodeSampleScopeLevel = {
  container_node_id: string;
  container_seq: number | null;
  round: number;
  rounds_total: number;
};

/** One frame sent to Node Sample. `round` counts from 0. */
export type NodeSampleScopeInput = {
  container_node_id: string;
  round: number;
};

export type SampleError = {
  code: string;
  message: string;
};

export type NodeSampleUpstream = {
  node_id: string;
  ref: string;
  name: string;
  type_id: string;
  referenced: boolean;
  state: "ok" | "not_recorded" | "failed" | "cancelled";
  source: "execution" | "round_step";
  seq: number | null;
  value: unknown;
  truncated: boolean;
  totals: Record<string, number>;
  error: SampleError | null;
  /** True when this execution stored only a preview. Round steps are false. */
  preview_only: boolean;
};

export type NodeSampleNode = {
  state: "ok" | "not_recorded" | "running" | "failed" | "skipped" | "cancelled";
  seq: number | null;
  status: string | null;
  output: unknown;
  output_truncated: boolean;
  totals: Record<string, number>;
  input: Record<string, unknown> | null;
  input_totals: Record<string, number> | null;
  error: SampleError | null;
  error_detail?: NodeExecution["error_detail"];
  /** True when this execution stored only a preview. */
  preview_only: boolean;
};

export type InspectionSelector = {
  seq?: number;
  container_seq?: number;
  round?: number;
  container_round?: number;
};

export type InspectionFocus = InspectionSelector & { nodeId: string; token: number };

export type NodeInspection = {
  execution: NodeExecution | null;
  scope: NodeSampleScopeLevel[];
  upstream: NodeSampleUpstream[];
  round_input: Record<string, unknown> | null;
  output_totals: Record<string, number>;
};

export type NodeSample = {
  scope: NodeSampleScopeLevel[];
  config_changed: boolean;
  upstream: NodeSampleUpstream[];
  node: NodeSampleNode;
};

export type ContainerRound = {
  round: number;
  step_preview: unknown;
  step_truncated: boolean;
  step_totals: Record<string, number>;
  status_counts: Record<string, number>;
};

/** Catalog declaration of a Container. `null` means the node type is not a Container. */
export type ContainerDeclaration = {
  round_templates: string[];
};

export type DatasetCapacity = {
  used_bytes: number;
  ceiling_bytes: number;
  active_count?: number;
  ceiling_count?: number;
};

export type ChannelDatasetListItem = {
  id: string;
  job_id: string;
  channel_id: string | null;
  channel_name: string;
  node_id: string;
  node_name: string;
  status: "loading" | "ready";
  size_bytes: number;
  row_count: number;
  created_at: string;
  expires_at: string | null;
};

export type NodeTypeSpec = {
  type: string;
  family: string;
  label: string;
  summary: string;
  description: string;
  trigger: boolean;
  container: ContainerDeclaration | null;
  inputs: NodeTypePort[];
  outputs: NodeTypePort[];
  config_schema: Record<string, unknown>;
  permission: string | null;
  type_version?: number;
  output_view?: OutputView;
};

export type ChannelHealthWindow = "24h" | "7d" | "30d";

export type ChannelHealth = {
  window: ChannelHealthWindow;
  since: string;
  until: string;
  bucket: "hour" | "day";
  population: {
    total: number;
    active: number;
    inactive: number;
    never_published: number;
    draft_ahead: number;
  };
  runs: {
    total: number;
    succeeded: number;
    failed: number;
    cancelled: number;
    skipped: number;
    success_rate: number | null;
    p95_duration_ms: number | null;
    rows_inserted: number;
    rows_updated: number;
    rows_deleted: number;
    rows_unchanged: number;
  };
  by_trigger: Array<{
    trigger_kind: string;
    total: number;
    succeeded: number;
    failed: number;
    cancelled: number;
    skipped: number;
    success_rate: number | null;
  }>;
  inbound: Array<{ outcome: string; count: number }>;
  trend: Array<{ bucket_start: string; succeeded: number; failed: number }>;
  errors: Array<{ code: string; count: number }>;
  attention: Array<{
    channel_id: string;
    name: string;
    reason: "persistent_failure" | "high_failure_rate" | "no_success";
    failure_streak: number;
    failed: number;
    succeeded: number;
    total: number;
  }>;
  channel: {
    id: string;
    name: string;
    last_succeeded_at: string | null;
    last_failed_at: string | null;
    last_run_at: string | null;
    next_run_at: string | null;
    queued: number;
    running: number;
    failure_streak: number;
    failed_nodes: Array<{ node_id: string; name: string; count: number }>;
    checkpoint_advanced_at: string | null;
  } | null;
};

export const EMPTY_GRAPH: Graph = {
  nodes: [],
  edges: [],
  settings: { run_timeout_sec: null, run_retry_limit: null, error_channel_id: null },
};
