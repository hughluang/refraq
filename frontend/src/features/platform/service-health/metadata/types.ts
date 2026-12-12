export type MetadataServiceWindow = "1h" | "24h" | "7d";

export type MetadataServiceStatus = "healthy" | "attention" | "unhealthy";

export type MetadataCapability =
  | "search"
  | "catalog_read"
  | "join_path"
  | "query"
  | "semantics_write";

export type MetadataCodeCount = {
  code: string;
  count: number;
  classification: "service" | "caller";
};

export type MetadataTargetMetric = {
  surface: string;
  target: string;
  calls: number;
  service_errors: number;
  caller_rejects: number;
  service_error_rate: number;
  caller_reject_rate: number;
  p95_ms: number | null;
  top_codes: MetadataCodeCount[];
};

export type MetadataCapabilityMetric = {
  capability: MetadataCapability;
  calls: number;
  service_errors: number;
  caller_rejects: number;
  service_error_rate: number;
  caller_reject_rate: number;
  p95_ms: number | null;
  targets: MetadataTargetMetric[];
};

export type MetadataClientUsage = {
  actor_key: string;
  user_id: string | null;
  user_label: string | null;
  pat_id: string | null;
  credential_kind: string | null;
  calls: number;
  errors: number;
  service_errors: number;
  caller_rejects: number;
  anonymized: boolean;
};

export type MetadataServiceHealth = {
  window: MetadataServiceWindow;
  status: MetadataServiceStatus;
  reasons: string[];
  total_calls: number;
  service_errors: number;
  caller_rejects: number;
  service_error_rate: number;
  caller_reject_rate: number;
  p95_ms: number | null;
  slo: {
    availability_target: number;
    latency_target_ms: number;
    attainment: number | null;
    error_budget_remaining: number;
    budget_exhausted: boolean;
    latency_compliant: boolean | null;
  };
  series: {
    ts: string;
    calls: number;
    service_errors: number;
    caller_rejects: number;
  }[];
  capabilities: MetadataCapabilityMetric[];
  top_codes: MetadataCodeCount[];
  clients: MetadataClientUsage[];
  dependencies: {
    mcp_probe_status: "ready" | "unreachable" | "in_process";
    mcp_probe_target: string | null;
    mcp_prom_up: boolean | null;
    mcp_inconsistent: boolean;
    mcp_loop_lag_seconds: number | null;
    prom_available: boolean;
    index: {
      search_mode: "vector" | "lexical";
      index_ready: boolean;
      objects_written: number;
      objects_failed: number;
      columns_written: number;
      columns_failed: number;
      rebuild_owed: boolean;
      failure_summary: string | null;
    };
    embedding_service: {
      vector_searches: number;
      lexical_searches: number;
      vector_ratio: number | null;
      neighbor_embed_p95_ms: number | null;
      vector_errors: { reason: string; count: number }[];
    } | null;
    admission: {
      slots_occupied: number | null;
      slots_limit: number | null;
      rejects: { code: string; count: number }[];
    } | null;
  };
};
