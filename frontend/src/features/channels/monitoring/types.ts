export type MonitoringStatus = "healthy" | "attention" | "unhealthy" | "unknown";
export type MonitoringWindow = "24h" | "7d" | "30d";
export type MonitoringPillar = "runs" | "cadence" | "checkpoint" | "admission";

export type MonitoringPosture = {
  unhealthy: number;
  attention: number;
  running: number;
  healthy: number;
  unknown: number;
};

export type MonitoringTotals = {
  succeeded: number;
  failed: number;
  retried: number;
  cancelled: number;
  skipped: number;
  success_rate: number | null;
  rows_written: number;
  p95_ms: number | null;
  running: number;
  queued: number;
};

export type MonitoringTrendPoint = {
  bucket_start: string;
  succeeded: number;
  failed: number;
};

type WriteCounts = {
  updated: number;
  unchanged: number;
  matched: number;
};

type MatchedWrites = WriteCounts & { update_ratio: number };

export type QueryPerformance = {
  query_count: number;
  query_duration_ms: number;
  max_query_duration_ms: number;
  slow_query_count: number;
  rows_returned: number;
  measured_count: number;
  temp_read_bytes: number | null;
  temp_written_bytes: number | null;
};

export type MonitoringRow = {
  query_performance: QueryPerformance;
  channel_id: string;
  name: string;
  domain_id: string | null;
  active: boolean;
  trigger_type: string | null;
  draft_ahead: boolean;
  overall_status: MonitoringStatus;
  primary_pillar: MonitoringPillar | null;
  primary_reason_code: string | null;
  issue_since: string | null;
  primary_evidence_href: string | null;
  running: boolean;
  queued: boolean;
  next_run_at: string | null;
  last_success_at: string | null;
  unconsumed: number | null;
  success_rate: number | null;
  p95_ms: number | null;
  retried: number;
  failed: number;
  succeeded: number;
  runs_unhealthy: boolean;
  write_quality: WriteCounts & {
    update_ratio: number | null;
    version: number | null;
    runs: number;
    full_update_streak: number;
  };
};

export type PillarReading = {
  pillar: MonitoringPillar;
  status: MonitoringStatus;
  reason_code: string;
  issue_since: string | null;
  evidence_href: string | null;
  detail: Record<string, unknown>;
};

export type FleetMonitoring = {
  query_since: string;
  generated_at: string;
  window: MonitoringWindow;
  posture: MonitoringPosture;
  pillars: Record<MonitoringPillar, number>;
  totals: MonitoringTotals;
  trend: MonitoringTrendPoint[];
  items: MonitoringRow[];
  total: number;
};

export type ChannelMonitoring = MonitoringRow & {
  query_since: string;
  query_nodes: (QueryPerformance & { node_id: string; version: number | null })[];
  query_runs: (QueryPerformance & {
    job_id: string;
    version: number | null;
    finished_at: string;
    evidence_href: string | null;
  })[];
  generated_at: string;
  window: MonitoringWindow;
  pillars: PillarReading[];
  draft_runs: number;
  rows_written: number;
  write_trend: (MatchedWrites & { bucket_start: string })[];
  write_runs: (MatchedWrites & {
    job_id: string;
    finished_at: string;
    evidence_href: string | null;
  })[];
  trend: MonitoringTrendPoint[];
  errors: { key: string; count: number }[];
  failed_nodes: { key: string; count: number }[];
  inbound: { key: string; count: number }[];
  entities: { entity_id: string; role: string; name: string; status: string }[];
  checkpoints: Record<string, unknown>[];
};
