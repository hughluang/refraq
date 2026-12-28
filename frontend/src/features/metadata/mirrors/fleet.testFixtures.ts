import type { FleetOverview, FleetSearch, FleetState, InventoryMirror, InventoryPage, InventoryQuery, OperationsScope, SourceFleet } from "./fleetTypes";
import { ATTENTION_CAUSES, FLEET_STATES } from "./fleetTypes";

export const fleetObservedAt = "2026-11-24T12:00:00Z";
const measure = (value: number | null, count = 1) => ({ value, sampled: value == null ? 0 : count, missing: value == null ? count : 0 });

/** Deterministic synthetic browser data. Every Source has three Mirrors, including retained stopped copies. */
export function createFleetFixture(count = 1024) {
  const sources: SourceFleet[] = [];
  const mirrors: InventoryMirror[] = [];
  for (let index = 0; index < count; index++) {
    const id = `source-${String(index + 1).padStart(4, "0")}`;
    const runtime = `capture-${String(Math.floor(index / 32) + 1).padStart(2, "0")}`;
    for (let table = 0; table < 3; table++) {
      const number = index * 3 + table;
      const state: FleetState = FLEET_STATES[number % 4];
      const retained = state === "stopped" && index % 2 === 0;
      const published = state === "synchronizing" || retained || (state === "attention" && index % 2 === 0);
      const cause = state === "attention" ? ATTENTION_CAUSES[Math.floor(number / 4) % ATTENTION_CAUSES.length] : null;
      const status = state === "synchronizing" ? "ready" : state === "stopped" ? "disabled" : state === "attention" ? (cause === "pending_stop" ? "disable_pending" : "needs_attention") : table === 1 ? "snapshotting" : "waiting";
      mirrors.push({
        id: `mirror-${String(number + 1).padStart(5, "0")}`, source_id: id, source_key: id, source_name: `PostgreSQL ${String(index + 1).padStart(4, "0")}`, source_engine: "postgresql",
        object_id: `object-${number}`, table_identity: `table-${number}`, qualified_table: `public.${["orders", "events", "balances"][table]}_${String(index + 1).padStart(4, "0")}`,
        enabled: state !== "stopped" && cause !== "pending_stop", status, grouped_state: state,
        published_generation_id: published ? `generation-${number}` : null, capture_generation: null, history_epoch: published ? 1 : null,
        retained_lower_bound: null, committed_upper_bound: null,
        control: { control_revision: 1, credential_revision: 1, owner_epoch: 1, runtime_instance_id: runtime, applied_revision: 1, observed_at: fleetObservedAt, stop_ack: null },
        progress: status === "snapshotting" ? { stage: "scan", generation_id: `copy-${number}`, notification_offset: 1,
          observed_at: fleetObservedAt, scanned_bytes: (index + 1) * 1_000_000, byte_notification_offset: 1, bytes_observed_at: fleetObservedAt, scan_percent: 50, scan_complete: false } : null,
        profile: {}, readiness: [], fault: null, operations: [],
        attention_cause: cause, attention_since: cause ? new Date(Date.parse(fleetObservedAt) - (count - index) * 60_000).toISOString() : null,
        source_size_bytes: (index + 1) * 2_000_000, estimated_rows: (index + 1) * 20_000,
      });
    }
    const own = mirrors.slice(-3);
    sources.push({ id, name: `PostgreSQL ${String(index + 1).padStart(4, "0")}`, runtime_instance_id: runtime,
      mirror_count: own.length, attention_count: own.filter(row => row.grouped_state === "attention").length,
      source_size: measure(own.reduce((sum, row) => sum + row.source_size_bytes!, 0), 3), estimated_rows: measure(own.reduce((sum, row) => sum + row.estimated_rows!, 0), 3) });
  }
  const scopedSources = (scope: OperationsScope) => sources.filter(source => (!scope.source_id || source.id === scope.source_id) && (!scope.runtime_id || source.runtime_instance_id === scope.runtime_id));
  const scopedMirrors = (scope: OperationsScope) => { const ids = new Set(scopedSources(scope).map(source => source.id)); return mirrors.filter(mirror => ids.has(mirror.source_id)); };
  const overview = (scope: OperationsScope = {}): FleetOverview => {
    const selected = scopedSources(scope), rows = scopedMirrors(scope);
    const state = (key: FleetState) => { const count = rows.filter(row => row.grouped_state === key).length; return { count, percent: rows.length ? count / rows.length * 100 : null }; };
    const scanning = rows.filter(row => row.progress?.scanned_bytes != null);
    const published = rows.filter(row => row.published_generation_id).length;
    return { observed_at: fleetObservedAt, source_count: selected.length, mirror_count: rows.length,
      source_size: measure(rows.reduce((sum, row) => sum + row.source_size_bytes!, 0), rows.length), estimated_rows: measure(rows.reduce((sum, row) => sum + row.estimated_rows!, 0), rows.length),
      published_count: published, published_percent: rows.length ? published / rows.length * 100 : null,
      attention_count: state("attention").count, states: { synchronizing: state("synchronizing"), copying: state("copying"), attention: state("attention"), stopped: state("stopped") },
      snapshot: { scanned_bytes: scanning.length ? scanning.reduce((sum, row) => sum + row.progress!.scanned_bytes!, 0) : null,
        source_size_bytes: scanning.length ? scanning.reduce((sum, row) => sum + row.source_size_bytes!, 0) : null,
        sampled: scanning.length, missing: 0, queued: rows.filter(row => row.status === "waiting").length },
      runtime: { online: true, valid_until: fleetObservedAt, reason: null } };
  };
  const inventory = (query: InventoryQuery): InventoryPage => {
    const q = query.q?.toLowerCase() ?? "";
    const all = scopedMirrors(query).filter(row => (!query.grouped_state || row.grouped_state === query.grouped_state)
      && (!query.published_only || row.published_generation_id != null) && (!q || `${row.qualified_table} ${row.id} ${row.source_name} ${row.source_key}`.toLowerCase().includes(q)));
    const cause_counts: InventoryPage["cause_counts"] = {};
    all.forEach(row => { if (row.attention_cause) cause_counts[row.attention_cause] = (cause_counts[row.attention_cause] ?? 0) + 1; });
    const rows = all.filter(row => !query.cause || row.attention_cause === query.cause);
    const priority = (row: InventoryMirror) => row.grouped_state === "attention" ? 0 : row.grouped_state === "copying" ? 1 : row.grouped_state === "synchronizing" ? 2 : 3;
    const triage = (row: InventoryMirror) => row.attention_cause === "pending_stop" ? 2 : row.published_generation_id ? 1 : 0;
    rows.sort((a, b) => query.sort === "table" ? a.qualified_table.localeCompare(b.qualified_table) : query.sort === "rows" ? b.estimated_rows! - a.estimated_rows! : query.sort === "size" ? b.source_size_bytes! - a.source_size_bytes!
      : priority(a) - priority(b) || (a.grouped_state === "attention" ? triage(a) - triage(b) || (a.attention_since ?? "").localeCompare(b.attention_since ?? "") : b.source_size_bytes! - a.source_size_bytes!) || a.id.localeCompare(b.id));
    return { items: rows.slice(query.offset, query.offset + query.limit), total: rows.length, limit: query.limit, offset: query.offset, cause_counts };
  };
  const sourcePage = (query: FleetSearch) => {
    const rows = scopedSources(query).filter(source => !query.q || `${source.name} ${source.id}`.toLowerCase().includes(query.q.toLowerCase()));
    rows.sort((a, b) => a.id.localeCompare(b.id));
    return { items: rows.slice(query.offset, query.offset + query.limit), total: rows.length, limit: query.limit, offset: query.offset };
  };
  return { sources, mirrors, overview, inventory, sourcePage };
}
