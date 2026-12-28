import { formatDurationMs } from "@/lib/datetime";
import type { AttentionCause } from "./fleetTypes";
import type { MirrorSync } from "./types";

const TIMED_ATTENTION_CAUSES = new Set<AttentionCause>(["schema", "permission", "continuity", "pending_stop"]);

export function attentionDurationMs(cause: AttentionCause | null, since: string | null, now: number) {
  if (!cause || !TIMED_ATTENTION_CAUSES.has(cause) || !since) return null;
  const start = Date.parse(since);
  if (!Number.isFinite(start)) return null;
  const ms = now - start;
  return Number.isFinite(ms) && ms >= 0 ? ms : null;
}

export function attentionDurationText(cause: AttentionCause | null, since: string | null, now: number) {
  const ms = attentionDurationMs(cause, since, now);
  return ms == null ? null : formatDurationMs(ms);
}

export function syncProgressText(sync: MirrorSync | null | undefined, t: (key: string, params?: Record<string, unknown>) => string) {
  if (!sync) return t("sync.unobserved");
  if (sync.stale) return t("sync.expired", { time: sync.observed_at ?? "" });
  if (sync.source_stalled) return t(sync.source_stall_reason === "agent_stopped" ? "sync.agentStopped"
    : sync.source_stall_reason === "clock_unavailable" ? "sync.clockUnavailable" : "sync.logIdle");
  if (sync.phase === "waiting") return t("sync.waitingFor", { table: sync.waiting_for ?? "" });
  if (sync.phase === "copying") {
    const written = sync.written ?? 0;
    const total = sync.total;
    const percent = total ? Math.min(100, Math.round(written / total * 100)) : null;
    const count = total == null ? t("sync.writtenOnly", { written: written.toLocaleString() })
      : t("sync.writtenOf", { written: written.toLocaleString(), total: total.toLocaleString(), percent: percent ?? 0 });
    return sync.remaining_seconds ? `${count} · ${t("sync.remaining", { minutes: Math.max(1, Math.round(sync.remaining_seconds / 60)) })}` : count;
  }
  if (sync.pending && sync.pending > 0) return t("sync.behind", { count: sync.pending.toLocaleString() });
  return t("sync.caughtUp");
}

export function dataThroughText(sync: MirrorSync | null | undefined, t: (key: string, params?: Record<string, unknown>) => string) {
  if (!sync || sync.stale) return "—";
  if (!sync.data_through_supported) return t("sync.unsupported");
  return sync.data_through ?? "—";
}

function hourKey(value: string) {
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return null;
  at.setUTCMinutes(0, 0, 0);
  return at.toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function hourBuckets(hours: { at: string; changes: number }[], observedAt: string | null) {
  const counts = new Map<string, number>();
  for (const hour of hours) {
    const key = hourKey(hour.at);
    if (!key) continue;
    counts.set(key, (counts.get(key) ?? 0) + Math.max(0, hour.changes));
  }
  const endKey = hourKey(observedAt ?? hours.at(-1)?.at ?? "") ?? hourKey(new Date().toISOString());
  if (!endKey) return [];
  const end = new Date(endKey).getTime();
  return Array.from({ length: 24 }, (_, index) => {
    const at = new Date(end - (23 - index) * 3_600_000).toISOString().replace(/\.\d{3}Z$/, "Z");
    return { at, changes: counts.get(at) ?? 0 };
  });
}
