export type MonitoringWindow = "1h" | "24h" | "7d";

export type PillarName =
  | "service"
  | "freshness"
  | "volume"
  | "structure"
  | "quality"
  | "lineage";

export type PillarStatus = "healthy" | "attention" | "unhealthy" | "unknown";

export type OutcomeClass = "service" | "caller";

export type EvidenceLink = {
  kind: "access_logs" | "service_events";
  entity_id?: string | null;
  outcome?: string | null;
  code?: string | null;
  surface?: string | null;
};

export type PillarReading = {
  pillar: PillarName;
  status: PillarStatus;
  sli_value: number | string | null;
  sli_unit: string | null;
  reason_code: string | null;
  detail: Record<string, unknown>;
  evidence: EvidenceLink | null;
};

export type PillarIssueSummary = {
  pillar: PillarName;
  healthy_count: number;
  attention_count: number;
  unhealthy_count: number;
  unknown_count: number;
};

export type EntityHealthRow = {
  entity_id: string;
  name: string;
  table_name: string;
  domain_id: string | null;
  overall_status: PillarStatus;
  pillars: Record<PillarName, PillarReading>;
  request_count: number;
  error_count: number;
  service_errors: number;
  caller_rejects: number;
  p95_duration_ms: number | null;
};

export type ConsumerUsageRow = {
  actor_key: string;
  user_id: string | null;
  user_label: string | null;
  pat_id: string | null;
  credential_kind: string | null;
  calls: number;
  errors: number;
  rows_read: number;
  anonymized: boolean;
};

export type FleetMonitoringResponse = {
  window: MonitoringWindow;
  visible_total: number;
  serving_count: number;
  not_serving_count: number;
  publish_failed_count: number;
  views_pending_count: number;
  healthy_count: number;
  attention_count: number;
  unhealthy_count: number;
  unknown_count: number;
  slo_attainment: number | null;
  entity_db_ready: boolean;
  entity_mcp_status: "ready" | "unreachable" | "in_process";
  entity_mcp_inconsistent: boolean;
  entity_mcp_probe_target: string | null;
  entity_index_ready: boolean;
  entity_index_written: number;
  entity_index_failed: number;
  entity_index_rebuild_owed: boolean;
  api_read_count: number;
  api_write_count: number;
  mcp_call_count: number;
  channel_io_count: number;
  error_count: number;
  service_errors: number;
  caller_rejects: number;
  access_pending_rejects: number;
  p95_duration_ms: number | null;
  pillar_summary: PillarIssueSummary[];
  items: EntityHealthRow[];
  total: number;
  limit: number;
  offset: number;
  consumers: ConsumerUsageRow[];
};

export type TimeSeriesPoint = {
  ts: string;
  calls: number;
  errors: number;
};

export type VolumePoint = {
  day: string;
  row_estimate: number;
  exact: boolean;
};

export type CodeBreakdown = {
  code: string;
  count: number;
  classification: OutcomeClass;
};

export type SurfaceBreakdown = {
  surface: string;
  calls: number;
  errors: number;
  service_errors: number;
  caller_rejects: number;
};

export type LineageEdge = {
  kind: "channel_write" | "channel_read" | "entity_ref";
  target_id: string;
  name: string | null;
  inaccessible: boolean;
  schedule_interval_seconds: number | null;
};

export type EntityMonitoringResponse = {
  window: MonitoringWindow;
  entity_id: string;
  name: string;
  table_name: string;
  domain_id: string | null;
  overall_status: PillarStatus;
  pillars: Record<PillarName, PillarReading>;
  request_count: number;
  error_count: number;
  service_errors: number;
  caller_rejects: number;
  p95_duration_ms: number | null;
  by_surface: SurfaceBreakdown[];
  top_codes: CodeBreakdown[];
  series: TimeSeriesPoint[];
  volume_history: VolumePoint[];
  lineage: LineageEdge[];
  consumers: ConsumerUsageRow[];
  index_advice?: IndexAdvice[];
};

export type IndexAdvice = {
  field: string;
  op: string;
  pattern: string;
  calls: number;
};

export type McpToolMetric = {
  tool: string;
  calls: number;
  errors: number;
  error_rate: number;
  p95_ms: number | null;
  top_codes: CodeBreakdown[];
  service_errors: number;
  caller_rejects: number;
  service_error_rate: number;
  caller_reject_rate: number;
};

export type McpSqlDigest = {
  sql_sha256: string;
  statement_summary: string | null;
  calls: number;
  errors: number;
  avg_duration_ms: number | null;
};

export type McpEntityRank = {
  entity_id: string;
  name: string;
  table_name: string;
  calls: number;
  errors: number;
};

export type McpMonitoringResponse = {
  window: MonitoringWindow;
  status: PillarStatus;
  reasons: string[];
  probe_status: "ready" | "unreachable" | "in_process";
  probe_target: string | null;
  prom_up: boolean | null;
  inconsistent: boolean;
  loop_lag_seconds: number | null;
  tools_list_ttl_ms: number;
  total_calls: number;
  error_calls: number;
  service_errors: number;
  caller_rejects: number;
  p95_ms: number | null;
  tools: McpToolMetric[];
  rejections: CodeBreakdown[];
  clients: ConsumerUsageRow[];
  sql_run_count: number;
  sql_digests: McpSqlDigest[];
  entities: McpEntityRank[];
};

export type EntityAccessLogItem = {
  id: string;
  created_at: string;
  entity_id: string;
  entity_name: string | null;
  table_name: string | null;
  verb: string;
  outcome_code: string;
  duration_ms: number | null;
  row_count: number | null;
  user_id: string;
  user_label: string | null;
  pat_id: string | null;
  request_id: string | null;
  view_name: string | null;
};

export type EntityAccessLogPage = {
  items: EntityAccessLogItem[];
  total: number;
  limit: number;
  offset: number;
};

export type EntityAccessLogDetail = EntityAccessLogItem & {
  effective_grant_ids: string[];
  narrowing: Record<string, unknown> | null;
  policy_revision: number;
  preview_subject_user_id: string | null;
  sql_sha256: string | null;
  statement_summary: string | null;
};
