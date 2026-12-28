import type { OffsetPage } from "@/lib/pagination";
import type { Mirror } from "./types";

export type OperationsScope = { source_id?: string; runtime_id?: string };
export const FLEET_STATES = ["synchronizing", "copying", "attention", "stopped"] as const;
export type FleetState = typeof FLEET_STATES[number];
export const ATTENTION_CAUSES = ["schema", "permission", "continuity", "pending_stop", "source_prerequisite", "snapshot_evidence", "capture_apply"] as const;
export type AttentionCause = typeof ATTENTION_CAUSES[number];
export type FleetMeasure = { value: number | null; sampled: number; missing: number };
export type SourceFleet = {
  id: string; name: string; runtime_instance_id: string | null;
  mirror_count: number; attention_count: number;
  source_size: FleetMeasure; estimated_rows: FleetMeasure;
};
export type FleetOverview = {
  observed_at: string; mirror_count: number; source_count: number;
  source_size: FleetMeasure; estimated_rows: FleetMeasure;
  published_count: number; published_percent: number | null; attention_count: number;
  states: Record<FleetState, { count: number; percent: number | null }>;
  snapshot: { scanned_bytes: number | null; source_size_bytes: number | null; sampled: number; missing: number; queued: number };
  runtime: { online: boolean; valid_until: string | null; reason: string | null };
};
export type InventoryMirror = Mirror & {
  grouped_state: FleetState; attention_cause: AttentionCause | null; attention_since: string | null;
  source_size_bytes: number | null; estimated_rows: number | null;
};
export type InventoryPage = OffsetPage<InventoryMirror> & { cause_counts: Partial<Record<AttentionCause, number>> };
export type FleetSearch = OperationsScope & { q?: string; limit: number; offset: number };
export type InventoryQuery = OperationsScope & {
  q?: string; grouped_state?: string; published_only?: boolean; cause?: string;
  sort?: string; limit: number; offset: number;
};
