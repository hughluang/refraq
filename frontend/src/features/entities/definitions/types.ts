import type { AttributeType } from "@/features/entities/definitions/attributeTypes.generated";
import type { DomainRef } from "@/features/domains/types";
export type { AttributeType };

export type DictionaryRef = {
  id: string;
  name: string;
  display_name: string;
  deprecated: boolean;
};

export type AttributeConfig = {
  max_length?: number;
  precision?: number;
  scale?: number;
  dictionary_id?: string;
  target_entity_id?: string;
};

export type ReferenceTarget = {
  entity_id: string;
  name: string;
  table_name: string;
  business_key: string | null;
  title_attribute?: string | null;
};

export type ReferenceSnapshot = {
  attribute: string;
  type: "string" | "integer";
  max_length?: number;
};

export type EntityAttribute = {
  name: string;
  display_name?: string | null;
  type: AttributeType;
  required: boolean;
  unique: boolean;
  indexed: boolean;
  access_patterns?: string[];
  business_key: boolean;
  description: string | null;
  config: AttributeConfig;
  target?: ReferenceTarget | null;
  reference_snapshot?: ReferenceSnapshot | null;
  dictionary?: DictionaryRef | null;
  behind?: boolean;
};

export type EntityRecordFormValues = {
  table_name: string;
  name: string;
  description: string;
  title_attribute: string | null;
  attributes: AttributeDraft[];
  change_log_enabled: boolean;
  /** Empty means never-expire. Any other draft is the text in the box. */
  change_log_retention_days: string;
};

export type AttributeDraft = {
  type: AttributeType;
  name: string;
  display_name: string;
  required: boolean;
  unique: boolean;
  indexed: boolean;
  access_patterns?: string[];
  business_key: boolean;
  description: string;
  max_length: string;
  precision: string;
  scale: string;
  dictionary_id: string;
  dictionary_name: string;
  dictionary_display_name: string;
  dictionary_deprecated: boolean;
  behind: boolean;
  target_entity_id: string;
  target_name: string;
  target_table_name: string;
  reference_key_type: "" | "string" | "integer";
  reference_max_length: string;
};

export type InboundReference = {
  entity_id: string;
  table_name: string;
  attribute_name: string;
};

export type Alignment = {
  table_present: boolean;
  latest_job_id: string | null;
  latest_job_status: string | null;
  change_log_policy_pending?: boolean;
  retry_action?: "publish" | "retry_change_log_policy" | null;
  is_serving_head?: boolean;
  can_drop_table?: boolean;
};

export type PublishStatus = "unpublished" | "publishing" | "published";

export type CurrentVersionSummary = {
  id: string;
  version: number;
  publish_status: PublishStatus;
  attribute_count?: number;
  table_name: string | null;
  alignment: Alignment;
};

export type EntityTag = {
  id: string;
  name: string;
};

export type EffectiveChangeLog = {
  enabled: boolean;
  retention_days: number | null;
};

export type ChangeLogOperation = "insert" | "update" | "delete";

export type ChangeLogSource = "user" | "channel_run";

export type ChangeLogSideState = "absent" | "unavailable" | "visible";

export type ChangeLogSide = {
  state: ChangeLogSideState;
  values?: Record<string, unknown>;
};

export type ChangeLogEntrySummary = {
  sequence: number;
  occurred_at: string;
  operation: ChangeLogOperation;
  version_id: string;
  version_number: number;
  source: ChangeLogSource | null;
  subject: string | null;
  subject_label: string | null;
  before: ChangeLogSide;
  after: ChangeLogSide;
};

export type ChangeLogPage = {
  items: ChangeLogEntrySummary[];
  limit: number;
  next_cursor: string | null;
};

export type EntityChannelLinkTarget = {
  channel_id: string;
  name?: string | null;
  inaccessible?: boolean;
};

export type EntityChannelLinks = {
  writer_count: number;
  reader_count: number;
  writes?: EntityChannelLinkTarget[];
  reads?: EntityChannelLinkTarget[];
};

export type EntityFacets = {
  total: number;
  by_status: Record<string, number>;
  by_publish_status: Record<string, number>;
  by_domain: { domain_id: string; count: number }[];
  uncategorized_count: number;
  untagged_count: number;
  top_tags: { id: string; name: string; count: number }[];
};

export type BusinessEntity = {
  id: string;
  table_name: string;
  name: string;
  description: string;
  title_attribute?: string | null;
  deprecated_at: string | null;
  ever_published: boolean;
  current_version: CurrentVersionSummary | null;
  effective_change_log?: EffectiveChangeLog | null;
  change_log_recording?: boolean;
  inbound_references?: InboundReference[];
  tags: EntityTag[];
  tag_revision: number;
  domain?: DomainRef | null;
  channel_links?: EntityChannelLinks;
  management_capabilities?: {
    definition: boolean;
    access_policy: boolean;
    view_memberships: boolean;
    manage_memberships: boolean;
  };
  created_at: string;
  updated_at: string;
};

export type EntityVersion = {
  id: string;
  entity_id: string;
  version: number;
  publish_status: PublishStatus;
  attributes?: EntityAttribute[];
  attribute_count?: number;
  table_name: string | null;
  alignment: Alignment;
  change_log_enabled: boolean;
  change_log_retention_days: number | null;
  created_at: string;
  updated_at: string;
};

export type EntityCreate = {
  table_name: string;
  name: string;
  description: string;
  title_attribute?: string | null;
  attributes: EntityAttribute[];
  tags?: { tag_ids: string[]; names: string[] };
  domain_id?: string | null;
  change_log_enabled?: boolean;
  change_log_retention_days?: number | null;
};

export type EntityPatch = {
  name?: string;
  description?: string;
  title_attribute?: string | null;
  attributes?: EntityAttribute[];
  change_log_enabled?: boolean;
  change_log_retention_days?: number | null;
};

export type ShapeWrite = {
  attributes?: EntityAttribute[];
};

export type EntityJobEnqueue = {
  job: {
    id: string;
    kind?: string;
    status?: string;
  } | null;
  version: EntityVersion | null;
};
