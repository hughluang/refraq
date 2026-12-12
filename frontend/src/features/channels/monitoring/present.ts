import type { StatusTone } from "@/components/display/statusTone";
import type { SignalRow, StatCell, TrendSeries } from "@/components/observation";
import { channelMonitoringRoutes } from "@/features/console/monitoringRoutes";

import type {
  ChannelMonitoring,
  FleetMonitoring,
  MonitoringRow,
  MonitoringStatus,
} from "./types";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export function formatRate(rate: number | null | undefined): string {
  if (rate == null) return "—";
  return `${(rate * 100).toFixed(1)}%`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function formatAge(instant: string | null, now: Date): string {
  if (!instant) return "—";
  const elapsed = now.getTime() - new Date(instant).getTime();
  if (!Number.isFinite(elapsed) || elapsed < 0) return "—";
  const minutes = Math.floor(elapsed / 60_000);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

export function statusLabel(status: MonitoringStatus, t: Translate): string {
  return t(`channelMonitoring.status.${status}`);
}

export function reasonLabel(code: string | null, t: Translate): string {
  if (!code) return "";
  const key = `channelMonitoring.reasons.${code}`;
  const label = t(key);
  return label === key ? code : label;
}

export function pillarLabel(pillar: string | null, t: Translate): string {
  if (!pillar) return "";
  return t(`channelMonitoring.pillars.${pillar}`);
}

export function diagnosisText(row: MonitoringRow, t: Translate, now = new Date()): string {
  if (row.overall_status === "healthy") return t("channelMonitoring.diagnosis.healthy");
  if (!row.primary_reason_code) return t("channelMonitoring.diagnosis.unknown");
  const reason = reasonLabel(row.primary_reason_code, t);
  const pillar = pillarLabel(row.primary_pillar, t);
  const duration = formatAge(row.issue_since, now);
  if (row.issue_since && duration !== "—") {
    return `${pillar} · ${reason} · ${t("channelMonitoring.diagnosis.since", { duration })}`;
  }
  return `${pillar} · ${reason}`;
}

export function fleetStats(fleet: FleetMonitoring, t: Translate): StatCell[] {
  const runs = fleet.totals.succeeded + fleet.totals.failed;
  return [
    {
      id: "unhealthy",
      label: t("channelMonitoring.posture.unhealthy"),
      value: fleet.posture.unhealthy,
      tone: fleet.posture.unhealthy > 0 ? "danger" : "neutral",
    },
    {
      id: "attention",
      label: t("channelMonitoring.posture.attention"),
      value: fleet.posture.attention,
      tone: fleet.posture.attention > 0 ? "warning" : "neutral",
    },
    {
      id: "rate",
      label: t("channelMonitoring.successRate"),
      value: formatRate(fleet.totals.success_rate),
    },
    {
      id: "runs",
      label: t("channelMonitoring.rootRuns"),
      value: runs,
    },
  ];
}

export function fleetTrend(fleet: FleetMonitoring, t: Translate): TrendSeries[] {
  return [
    {
      id: "succeeded",
      label: t("channelMonitoring.status.healthy"),
      tone: "primary",
      points: fleet.trend.map((point) => ({ ts: point.bucket_start, value: point.succeeded })),
    },
    {
      id: "failed",
      label: t("channelMonitoring.status.unhealthy"),
      tone: "danger",
      points: fleet.trend.map((point) => ({ ts: point.bucket_start, value: point.failed })),
    },
  ];
}

export function fleetSignals(fleet: FleetMonitoring, t: Translate): SignalRow[] {
  return fleet.items
    .filter((row) => row.overall_status === "unhealthy" || row.overall_status === "attention")
    .map((row) => ({
      id: row.channel_id,
      label: row.name,
      href: channelMonitoringRoutes.show(row.channel_id),
      tone: row.overall_status === "unhealthy" ? "danger" : "warning",
      reason: reasonLabel(row.primary_reason_code, t),
    }));
}

export function overviewBadge(fleet: FleetMonitoring): StatusTone | null {
  if (fleet.posture.unhealthy > 0) {
    return { tone: "danger", labelKey: "dashboard.signals.badge.degraded" };
  }
  if (fleet.posture.attention > 0) {
    return { tone: "warning", labelKey: "dashboard.signals.badge.attention" };
  }
  if (fleet.posture.running > 0) {
    return { tone: "running", labelKey: "dashboard.signals.badge.running" };
  }
  return null;
}

export function watchBadge(detail: ChannelMonitoring): StatusTone | null {
  if (detail.overall_status === "unhealthy") {
    return { tone: "danger", labelKey: "dashboard.signals.badge.degraded" };
  }
  if (detail.overall_status === "attention") {
    return { tone: "warning", labelKey: "dashboard.signals.badge.attention" };
  }
  if (detail.running || detail.queued) {
    return { tone: "running", labelKey: "dashboard.signals.badge.running" };
  }
  return null;
}

export function watchStats(detail: ChannelMonitoring, t: Translate, now = new Date()): StatCell[] {
  const next = detail.queued
    ? t("channelMonitoring.queued")
    : detail.running
      ? t("channelMonitoring.running")
      : detail.next_run_at
        ? t("channelMonitoring.nextRun", { time: detail.next_run_at })
        : "—";
  return [
    {
      id: "status",
      label: t("channelMonitoring.columns.diagnosis"),
      value: statusLabel(detail.overall_status, t),
      tone:
        detail.overall_status === "unhealthy"
          ? "danger"
          : detail.overall_status === "attention"
            ? "warning"
            : "neutral",
    },
    {
      id: "rate",
      label: t("channels.health.metric.successRate"),
      value: formatRate(detail.success_rate),
    },
    {
      id: "since",
      label: t("channels.health.metric.lastSuccess"),
      value: formatAge(detail.last_success_at, now),
    },
    {
      id: "next",
      label: t("channels.health.metric.nextRun"),
      value: next,
    },
  ];
}
