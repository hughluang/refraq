export type DashboardCategory = "health" | "signals" | "business" | "operations";

export type WindowSpec = {
  kind: string;
  category: DashboardCategory;
  title_key: string;
  description_key: string;
  allow_multiple: boolean;
  default_w: number;
  default_h: number;
  min_w: number;
  min_h: number;
  max_w: number;
  max_h: number;
};

export type LayoutItem = {
  id: string;
  kind: string;
  x: number;
  y: number;
  w: number;
  h: number;
  config: Record<string, unknown>;
};

export type DashboardLayout = {
  is_customized: boolean;
  schema_version: 1;
  updated_at: string | null;
  items: LayoutItem[];
  catalog: WindowSpec[];
};

export type DashboardSignal = {
  id: string;
  domain: string;
  severity: "danger" | "warning" | "info";
  code: string;
  title: string;
  meta: string | null;
  href: string;
  occurred_at: string | null;
};

export type EntityServingHealth = {
  window: "1h" | "24h";
  readiness: {
    visible_total: number;
    serving_count: number;
    not_serving_count: number;
    publish_failed_count: number;
    views_pending_count: number;
    entity_db_ready: boolean;
    entity_mcp_status: "ready" | "unreachable" | "in_process";
    entity_index: {
      ready: boolean;
      written: number;
      failed: number;
      rebuild_owed: boolean;
    };
  };
  traffic: {
    api_read_count: number;
    api_write_count: number;
    mcp_call_count: number;
    channel_io_count: number;
    error_count: number;
    access_pending_rejects: number;
    p95_duration_ms: number | null;
  };
  issues: {
    entity_id: string;
    name: string;
    table_name: string;
    reason: "views_pending" | "publish_failed" | "high_error_rate";
    detail_count: number;
  }[];
};

export type MetadataMcpHealth = {
  endpoint_status: "ready" | "unreachable" | "in_process";
  tool_surface: {
    total: number;
    read_tools: number;
    write_tools: number;
    query_tools: number;
    active_pat_count: number;
  };
  search: {
    mode: "vector" | "lexical";
    index_ready: boolean;
    objects_written: number;
    objects_failed: number;
    rebuild_owed: boolean;
    failure_summary: string | null;
  };
  activity: {
    catalog_scoped: boolean;
    semantics_changes_24h: number;
    semantics_changes_7d: number;
    join_changes_7d: number;
    mcp_join_changes_7d: number;
    open_questions_objects: number;
  };
};

export type SourceCollectionHealth = {
  summary: {
    visible_sources: number;
    enabled_sources: number;
    structure_healthy_sources: number;
    structure_failed_sources: number;
    join_healthy_sources: number;
    join_failed_sources: number;
    stale_sources: number;
    capture_configured_sources: number;
    present_objects_total: number;
    semantics_ready_objects_total: number;
    recent_structure_diffs_24h: number;
  };
  items: {
    source_id: string;
    source_key: string;
    source_name: string;
    kind: "structure" | "join_detection" | "structure_diff";
    status: "failed" | "changed";
    error_code: string | null;
    summary: string;
    occurred_at: string | null;
  }[];
};

export type UserFacets = {
  total: number;
  active: number;
  disabled: number;
  federated_bound_users: number;
  pending_identities_active: number;
};

export type JobFacets = {
  queued: number;
  running: number;
  succeeded_24h: number;
  failed_24h: number;
  by_kind: Record<string, number>;
};

export type AuditEventRow = {
  id: string;
  created_at: string;
  resource_type: string;
  resource_id: string;
  action: string;
  result: string;
};
