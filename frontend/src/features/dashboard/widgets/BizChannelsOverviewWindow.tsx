"use client";

import { useTranslate } from "@refinedev/core";

import { MeterList, SignalList, StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { fetchChannelHealth } from "@/features/channels/api";
import {
  attentionSignals,
  healthStats,
  healthTrend,
  triggerMix,
} from "@/features/channels/health";
import type { ChannelHealthWindow } from "@/features/channels/types";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function windowOf(config: Record<string, unknown>): ChannelHealthWindow {
  const value = textConfig(config, "window");
  if (value === "24h" || value === "7d" || value === "30d") return value;
  return "30d";
}

function windowLabelKey(healthWindow: ChannelHealthWindow): string {
  if (healthWindow === "7d") return "dashboard.edit.option.window7d";
  if (healthWindow === "30d") return "dashboard.edit.option.window30d";
  return "dashboard.edit.option.window24h";
}

export function BizChannelsOverviewWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const domainId = textConfig(item.config, "domain_id") || undefined;
  const healthWindow = windowOf(item.config);
  const windowLabel = t(windowLabelKey(healthWindow));
  const query = useWidgetQuery(
    ["channels-health", domainId ?? "", healthWindow],
    (signal) =>
      fetchChannelHealth({ domainId, window: healthWindow, signal }),
  );
  const data = query.data;
  const failed = data?.runs.failed ?? 0;
  const attention = data ? attentionSignals(data, t) : [];

  return (
    <WidgetFrame
      {...chrome}
      scope={domainId ? `${windowLabel} · ${domainId}` : windowLabel}
      state={frameState(query)}
      badge={
        failed > 0 || attention.length > 0
          ? { tone: "danger", labelKey: "dashboard.signals.badge.degraded" }
          : null
      }
      loadingKind="stat"
      moduleHref="/console/channels"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip items={healthStats(data, t)} />
          {item.h >= 3 ? <TrendChart series={healthTrend(data, t)} dividedTop /> : null}
          {item.h >= 4 ? <MeterList items={triggerMix(data, t)} dividedTop /> : null}
          {item.h >= 5 ? (
            <SignalList
              dividedTop
              maxRows={maxSignalRowsForHeight(item.h, true)}
              footerHref="/console/channels"
              footerLabel={t("dashboard.edit.openModule")}
              items={attention}
            />
          ) : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
