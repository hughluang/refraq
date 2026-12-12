export type ServiceProcess = "api" | "mcp" | "entity_mcp";
export type ServiceHealthWindow = "1h" | "24h";

export interface ServiceSeriesPoint {
  ts: string;
  v: number | null;
}

export interface ProcessSummary {
  process: ServiceProcess;
  up: boolean | null;
  loop_lag_seconds: number | null;
  request_rate_rps: number | null;
  error_rate: number | null;
  p95_seconds: number | null;
  event_count: number;
}

export interface ProcessTrend {
  process: ServiceProcess;
  request_rate: ServiceSeriesPoint[];
  error_rate: ServiceSeriesPoint[];
  p95_seconds: ServiceSeriesPoint[];
}

export interface TopCodeItem {
  code: string;
  count: number;
}

export interface TopTargetItem {
  process: string;
  surface: string;
  target: string;
  count: number;
  max_duration_ms: number;
}

export interface ReadCapacity {
  threads: number;
  api_workers: number;
  derived_api_workers: number;
  fast_pool_size: number;
  derived_fast_pool_size: number;
  slow_pool_size: number;
  reader_occupied: number;
  slow_occupied: number;
  share_limit: number;
  target_read_rps: number;
  target_p95_ms: number;
  active_query_budget: number;
  pgbouncer_pool_size: number;
  request_budget_ms: number;
  lane_mode: string;
  checkout_wait_p95_ms: number | null;
  rejects: TopCodeItem[];
}

export interface ServiceHealthResponse {
  window: ServiceHealthWindow;
  prometheus_available: boolean;
  processes: ProcessSummary[];
  trends: ProcessTrend[];
  top_codes: TopCodeItem[];
  top_targets: TopTargetItem[];
  capacity?: ReadCapacity | null;
}

export interface ServiceEventItem {
  id: string;
  created_at: string;
  request_id: string;
  process: string;
  surface: string;
  route_or_tool: string;
  method: string | null;
  status_code: number | null;
  user_id: string | null;
  actor_token_id: string | null;
  code: string;
  message: string | null;
  duration_ms: number;
}

export interface ServiceEventsPage {
  items: ServiceEventItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface EntityAccessCorrelation {
  id: string;
  created_at: string;
  entity_id: string;
  verb: string;
  outcome_code: string;
  duration_ms: number | null;
  row_count: number | null;
  pat_id: string | null;
  view_name: string | null;
}

export interface ServiceEventDetail {
  request_id: string;
  events: ServiceEventItem[];
  entity_access_logs: EntityAccessCorrelation[];
}
