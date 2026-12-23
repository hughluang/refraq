import type { JsonSchemaProperty } from "@/lib/json-schema";
export type { JsonSchemaProperty };

export type Engine = "postgresql" | "mssql" | "oracle" | "mysql";

export type SourceAccess = Record<string, unknown>;

export type CaptureTransport = {
  bootstrap_servers: string;
  connect_origin: string;
  connector_name: string;
  topic_prefix: string;
};

type TransportService = "reachable" | "unavailable" | "denied" | "timeout" | "invalid" | "profileError";

type RequestEvidence = {
  status: number | null;
  issue: "timeout" | "tls" | "unavailable" | "profileError" | "encoding" | "tooLarge"
    | "invalidJson" | "invalid" | "skipped" | "deadline" | null;
};

type VerificationSettings = {
  verify_certificate: boolean | null;
  verify_hostname: boolean | null;
};

export type TransportEvidence = CaptureTransport & {
  expected_class: string;
  expected_version: string;
  kafka: VerificationSettings & {
    brokers: number | null;
    matches: number | null;
    cluster_id_present: boolean;
    issue: "timeout" | "tls" | "unavailable" | "authentication" | "authorization" | "empty" | null;
  };
  connect: VerificationSettings & {
    valid_version: boolean | null;
    valid_cluster_field: boolean | null;
    root: RequestEvidence;
    plugins: RequestEvidence;
    status: RequestEvidence;
    version: string | null;
    cluster_id_present: boolean;
    versions: string[];
    matched_plugins: number | null;
    connector_state: string | null;
    tasks: Record<string, number> | null;
  };
};

export type TransportCheck = {
  evidence?: TransportEvidence | null;
  kafka_tls?: "verified" | "unknown";
  connect_tls?: "verified" | "unknown";
  cluster?: "match" | "mismatch" | "unknown";
  checked_at: string;
  kafka: TransportService;
  connect: TransportService;
  plugin: "installed" | "missingPlugin" | "wrongVersion" | "unknown";
  connector: "running" | "failed" | "paused" | "stopped" | "noTasks" | "notRunning" | "notCreated" | "notApplicable" | "unknown";
  topic: "prefixSeen" | "prefixMissing" | "notApplicable" | "unknown";
};

export type CaptureCredential = { username: string; password: string };
export type SnapshotWindow = { start: string; end: string };

export type CaptureCheckResultName = "pass" | "fail" | "blocked" | "not_applicable";

export type CaptureCheckStageKey = "connectivity" | "privileges" | "changelog" | "tables";

export type CaptureCheckStageStatus = "pass" | "fail" | "blocked";

export type CaptureCheckSnippet = {
  kind: "sql" | "shell" | "config";
  platform?: "windows" | "linux" | null;
  text: string;
  grant_login_issue?: "missing" | "unsupported";
};

export type CaptureCheckItem = {
  key: string;
  result: CaptureCheckResultName;
  expected?: string | null;
  observed?: string | null;
  action?: string | null;
  note?: "access_credential" | null;
  blocked_by?: string | null;
  snippets?: CaptureCheckSnippet[];
};

export type CaptureCheckTable = {
  name: string;
  result: Exclude<CaptureCheckResultName, "not_applicable">;
  cause?: "schema" | "permission" | null;
  observed?: string | null;
  note?: "access_credential" | null;
  blocked_by?: string | null;
};

export type CaptureCheckTables = {
  total: number;
  truncated: boolean;
  limit: number;
  items: CaptureCheckTable[];
  cause_snippets?: {
    permission: CaptureCheckSnippet[];
    schema: CaptureCheckSnippet[];
  };
};

export type CaptureCheckStage = {
  key: CaptureCheckStageKey;
  status: CaptureCheckStageStatus;
  blocked_by?: string | null;
  items: CaptureCheckItem[];
  tables?: CaptureCheckTables | null;
};

export type CaptureCheckResult = {
  ok: boolean;
  code?: string | null;
  message?: string | null;
  advisory: true;
  credential: "request" | "stored" | "access";
  engine: Engine;
  stages: CaptureCheckStage[];
};

export type ConnectorSpec = {
  $id?: string;
  title?: string;
  type?: string;
  required?: string[];
  additionalProperties?: boolean;
  properties?: Record<string, JsonSchemaProperty>;
};

export type Source = {
  id: string;
  key: string;
  /** Omitted on an identity row. The route handle stays `id`. */
  locator_key?: string;
  name: string;
  kind: string;
  status: string;
  /** Omitted on an identity row. */
  description?: string | null;
  engine: string | null;
  /** Omitted when the caller has no level. Do not treat absence as an empty document. */
  access?: SourceAccess | null;
  write_target_fingerprint?: string | null;
  can_read_jobs?: boolean;
  can_write?: boolean;
  has_access?: boolean;
  access_updated_at?: string | null;
  capture_credential_set?: boolean;
  capture_credential_updated_at?: string | null;
  capture_state?: "disabled" | "configured";
  snapshot_window?: SnapshotWindow | null;
  schedule_timezone?: string;
};

export type ObjectCategory =
  | "transaction_fact"
  | "master_data"
  | "dimension"
  | "reference"
  | "event";

export type ColumnSemantics = {
  semantic_type?: string | null;
  value_pattern?: string | null;
  unit?: string | null;
};

export type EnumCatalogEntry = {
  code: string;
  label: string;
  description?: string | null;
};

export type ObjectSemanticsPatch = {
  business_name?: string | null;
  business_description?: string | null;
  object_category?: ObjectCategory | null;
  grain_description?: string | null;
  business_primary_key?: string[] | null;
  evidence_summary?: string[] | null;
  open_questions?: string[] | null;
};

export type ColumnSemanticsPatch = {
  business_name?: string | null;
  business_description?: string | null;
  column_semantics?: ColumnSemantics | null;
  enum_catalog?: EnumCatalogEntry[] | null;
};

export type CatalogSourceSummary = {
  id: string;
  key: string;
  name: string;
  engine: string | null;
};

export type CatalogObject = {
  mirror?: {
    enabled: boolean; can_enable: boolean; can_disable: boolean; mirror_id: string | null;
    delete_token?: string | null; deletion_pending?: boolean;
  } | null;
  source?: CatalogSourceSummary | null;
  id: string;
  locator_key: string;
  source_id: string;
  object_type: string;
  schema_name: string;
  name: string;
  comment?: string | null;
  primary_key?: string[] | null;
  business_name: string | null;
  business_description: string | null;
  object_category?: ObjectCategory | string | null;
  grain_description?: string | null;
  business_primary_key?: string[] | null;
  evidence_summary?: string[] | null;
  open_questions?: string[] | null;
  semantic_source?: string | null;
  business_semantics_ready?: boolean;
  semantics_updated_at?: string | null;
  columns: CatalogColumn[];
  foreign_keys?: CatalogForeignKey[];
  indexes?: CatalogIndex[];
  ddl: string | null;
  is_present: boolean;
  collected_at: string | null;
  source_size_bytes?: number | null;
  estimated_rows?: number | null;
};

export type CatalogColumn = {
  id: string;
  locator_key: string;
  name: string;
  data_type: string;
  nullable: boolean;
  default_value?: string | null;
  comment?: string | null;
  business_name: string | null;
  business_description: string | null;
  column_semantics?: ColumnSemantics | null;
  enum_catalog?: EnumCatalogEntry[] | null;
  semantic_source?: string | null;
  field_kind?: string;
  ordinal: number;
  is_present: boolean;
  normalized_type?: string | null;
};

export type CatalogForeignKey = {
  name: string;
  columns: string[];
  ref_schema: string;
  ref_table: string;
  ref_columns: string[];
  is_present: boolean;
  ref_object_id?: string | null;
};

export type CatalogIndex = {
  name: string;
  columns: string[];
  is_unique: boolean;
  is_present: boolean;
};

export type CatalogJoin = {
  id: string;
  from_column_id: string;
  to_column_id: string;
  from_column_locator_key?: string | null;
  to_column_locator_key?: string | null;
  evidence: string;
  join_kind?: string;
  join_expression?: string | null;
  created_by_user_id: string | null;
  created_at: string;
  is_rejected?: boolean;
  rejected_at?: string | null;
  rejected_by_user_id?: string | null;
};

export type JoinPathHop = {
  from_column_id: string;
  to_column_id: string;
  from_column_locator_key?: string | null;
  to_column_locator_key?: string | null;
  join_id: string;
  join_kind: string;
  join_expression?: string | null;
  evidence: string;
};

export type JoinPath = {
  target_object_id?: string | null;
  target_column_id?: string | null;
  hops: JoinPathHop[];
  path_summary: string;
};

export type JoinPathResult = {
  paths_found: number;
  paths: JoinPath[];
  direct_joins: CatalogJoin[];
  reason?: string | null;
  rank_mode?: "vector" | "lexical" | null;
};

export type ColumnDeclaration = {
  name: string;
  temporal_kind: string | null;
  precision: number | null;
  nullable: boolean | null;
};

export type QueryResult = {
  columns: string[];
  declarations: ColumnDeclaration[];
  rows: unknown[][];
  truncated: boolean;
  duration_ms: number;
};

export type SampleResult = {
  columns: string[];
  declarations: ColumnDeclaration[];
  rows: unknown[][];
  truncated: boolean;
  duration_ms: number;
  offset: number;
  limit: number;
  has_more: boolean;
  sql?: string | null;
};

export type SampleFilterOp =
  | "eq"
  | "ne"
  | "neq"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "between"
  | "in"
  | "not_in"
  | "contains"
  | "not_contains"
  | "starts_with"
  | "ends_with"
  | "is_null"
  | "is_not_null";

export type SampleRequestBody = {
  columns?: string[] | null;
  filters?: Array<{
    column: string | null;
    op: SampleFilterOp;
    value?: string | string[];
  }>;
  order_by?: Array<{ column: string; direction: "asc" | "desc" }>;
  offset?: number;
  limit?: number;
  include_sql?: boolean;
};

export type ColumnSemanticsBatchItem = {
  column_name: string;
  business_name?: string | null;
  business_description?: string | null;
  column_semantics?: ColumnSemantics | null;
  enum_catalog?: EnumCatalogEntry[] | null;
};

export type StructureDiffChange = {
  change: string;
  locator_key: string;
  [key: string]: unknown;
};

export type StructureDiff = {
  id: string;
  source_id: string;
  job_id: string;
  can_read_jobs?: boolean;
  class: string;
  counts: Record<string, number>;
  created_at: string;
  changes?: StructureDiffChange[];
};

export type SemanticsChange = {
  id: string;
  object_id: string;
  column_id: string | null;
  column_name?: string | null;
  field_name: string;
  old_value: unknown;
  new_value: unknown;
  semantic_source: string;
  actor_user_id: string | null;
  actor_display_name?: string | null;
  created_at: string;
};

export type SemanticsChangeQuery = {
  scope?: "object" | "column" | null;
  column_id?: string | null;
  field_name?: string | null;
  semantic_source?: string | null;
  limit?: number;
  offset?: number;
};

