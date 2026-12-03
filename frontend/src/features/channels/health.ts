import type { MeterItem, SignalRow, StatCell, TrendSeries } from "@/components/observation";

import type { ChannelHealth, ChannelRun } from "./types";

type Translate = (key: string, options?: Record<string, unknown>) => string;

const TRIGGER_KEYS: Record<string, string> = {
  schedule: "channels.trigger.scheduled",
  inbound: "channels.trigger.inbound",
  subchannel: "channels.trigger.subchannel",
  user: "channels.trigger.manual",
  error: "channels.runs.trigger.error",
  retry: "channels.runs.trigger.retry",
};

const INBOUND_KEYS: Record<string, string> = {
  accepted: "channels.health.inbound.accepted",
  deduplicated: "channels.health.inbound.deduplicated",
  inactive: "channels.rejections.reason.inactive",
  method_not_allowed: "channels.rejections.reason.method_not_allowed",
  body_too_large: "channels.rejections.reason.body_too_large",
  unauthenticated: "channels.rejections.reason.unauthenticated",
  input_invalid: "channels.rejections.reason.input_invalid",
  duplicate_in_flight: "channels.rejections.reason.duplicate_in_flight",
  busy: "channels.rejections.reason.busy",
};

const REASON_KEYS: Record<
  ChannelHealth["attention"][number]["reason"],
  string
> = {
  persistent_failure: "channels.health.reason.persistentFailure",
  high_failure_rate: "channels.health.reason.highFailureRate",
  no_success: "channels.health.reason.noSuccess",
};

export function triggerLabel(kind: string | null | undefined, t: Translate): string {
  if (!kind) return t("channels.health.trigger.unknown");
  const key = TRIGGER_KEYS[kind];
  return key ? t(key) : kind;
}

export function rowsWritten(health: ChannelHealth): number {
  return (
    health.runs.rows_inserted + health.runs.rows_updated + health.runs.rows_deleted
  );
}

export function formatRate(rate: number | null): string {
  if (rate == null) return "—";
  return `${(rate * 100).toFixed(1)}%`;
}

export function formatDuration(ms: number | null): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function formatAge(
  instant: string | null,
  now: Date,
  t: Translate,
): string {
  if (!instant) return "—";
  const elapsed = now.getTime() - new Date(instant).getTime();
  if (!Number.isFinite(elapsed) || elapsed < 0) return "—";
  const minutes = Math.floor(elapsed / 60_000);
  if (minutes < 60) return t("channels.health.ageMinutes", { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return t("channels.health.ageHours", { count: hours });
  return t("channels.health.ageDays", { count: Math.floor(hours / 24) });
}

function inboundTotal(health: ChannelHealth): number {
  return health.inbound.reduce((sum, item) => sum + item.count, 0);
}

export function healthStats(health: ChannelHealth, t: Translate): StatCell[] {
  const failed = health.runs.failed;
  const inbound = inboundTotal(health);
  const fourth =
    inbound > 0
      ? {
          id: "inbound",
          label: t("channels.health.metric.inbound"),
          value: inbound,
        }
      : {
          id: "rows",
          label: t("channels.health.metric.rowsWritten"),
          value: rowsWritten(health),
        };
  return [
    { id: "runs", label: t("dashboard.signals.metric.runs"), value: health.runs.total },
    {
      id: "rate",
      label: t("channels.health.metric.successRate"),
      value: formatRate(health.runs.success_rate),
    },
    {
      id: "failed",
      label: t("dashboard.signals.metric.failed"),
      value: failed,
      tone: failed > 0 ? "danger" : "neutral",
    },
    fourth,
  ];
}

export function watchStats(
  health: ChannelHealth,
  t: Translate,
  now: Date = new Date(),
): StatCell[] {
  const channel = health.channel;
  const streak = channel?.failure_streak ?? 0;
  return [
    {
      id: "rate",
      label: t("channels.health.metric.successRate"),
      value: formatRate(health.runs.success_rate),
    },
    {
      id: "p95",
      label: t("channels.health.metric.p95"),
      value: formatDuration(health.runs.p95_duration_ms),
    },
    {
      id: "last-success",
      label: t("channels.health.metric.lastSuccess"),
      value: formatAge(channel?.last_succeeded_at ?? null, now, t),
    },
    {
      id: "next",
      label: t("channels.health.metric.nextRun"),
      value: channel?.next_run_at
        ? channel.next_run_at.replace("T", " ").slice(0, 16)
        : "—",
      tone: streak >= 3 ? "danger" : channel && channel.running > 0 ? "running" : "neutral",
    },
  ];
}

export function healthTrend(health: ChannelHealth, t: Translate): TrendSeries[] {
  return [
    {
      id: "succeeded",
      label: t("channels.health.series.succeeded"),
      tone: "primary",
      points: health.trend.map((point) => ({
        ts: point.bucket_start,
        value: point.succeeded,
      })),
    },
    {
      id: "failed",
      label: t("channels.health.series.failed"),
      tone: "danger",
      points: health.trend.map((point) => ({
        ts: point.bucket_start,
        value: point.failed,
      })),
    },
  ];
}

export function triggerMix(health: ChannelHealth, t: Translate): MeterItem[] {
  const peak = health.by_trigger.reduce((max, item) => Math.max(max, item.total), 0);
  return health.by_trigger.map((item) => ({
    id: item.trigger_kind,
    label: triggerLabel(item.trigger_kind, t),
    valueLabel: `${item.total} · ${formatRate(item.success_rate)}`,
    ratio: peak > 0 ? item.total / peak : 0,
    tone:
      item.failed > 0 && item.success_rate !== null && item.success_rate < 0.5
        ? "danger"
        : "info",
  }));
}

export function attentionSignals(health: ChannelHealth, t: Translate): SignalRow[] {
  return health.attention.map((item) => ({
    id: item.channel_id,
    label: item.name,
    href: `/console/channels/${item.channel_id}`,
    tone: item.reason === "no_success" ? "warning" : "danger",
    reason: t(REASON_KEYS[item.reason]),
    meta: String(item.failed),
  }));
}

export function inboundBreakdown(health: ChannelHealth, t: Translate): MeterItem[] {
  const peak = health.inbound.reduce((max, item) => Math.max(max, item.count), 0);
  return health.inbound.map((item) => ({
    id: item.outcome,
    label: t(INBOUND_KEYS[item.outcome] ?? item.outcome),
    valueLabel: String(item.count),
    ratio: peak > 0 ? item.count / peak : 0,
    tone: item.outcome === "accepted" || item.outcome === "deduplicated" ? "info" : "danger",
  }));
}

export function errorSignals(health: ChannelHealth, channelId: string): SignalRow[] {
  return health.errors.map((item) => ({
    id: item.code,
    label: item.code,
    href: `/console/channels/${channelId}?run_panel=runs&run_status=failed`,
    tone: "danger" as const,
    meta: String(item.count),
  }));
}

export function failedNodeSignals(health: ChannelHealth, channelId: string): SignalRow[] {
  const nodes = health.channel?.failed_nodes ?? [];
  return nodes.map((item) => ({
    id: item.node_id,
    label: item.name,
    href: `/console/channels/${channelId}?run_panel=runs&run_status=failed`,
    tone: "danger" as const,
    meta: String(item.count),
  }));
}

export function recentRunSignals(
  runs: ChannelRun[],
  channelId: string,
  t: Translate,
): SignalRow[] {
  return runs.map((run) => ({
    id: run.job_id,
    label: run.job_id,
    href: `/console/channels/${channelId}/runs/${run.job_id}`,
    tone: run.status === "failed" ? "danger" : run.status === "running" ? "running" : "neutral",
    reason: triggerLabel(run.trigger_kind, t),
    meta:
      run.status === "failed"
        ? (run.nodes?.find((node) => node.id === run.failed_node_id)?.name ||
          run.failed_node_id)
        : (run.scheduled_for ?? run.created_at).replace("T", " ").slice(0, 16),
  }));
}
