"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { fetchChannelFleetMonitoring } from "@/features/channels/monitoring/api";
import {
  fleetSignals,
  fleetStats,
  fleetTrend,
  overviewBadge,
} from "@/features/channels/monitoring/present";
import type { MonitoringWindow } from "@/features/channels/monitoring/types";
import { channelMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function windowOf(config: Record<string, unknown>): MonitoringWindow {
  const value = textConfig(config, "window");
  if (value === "24h" || value === "7d" || value === "30d") return value;
  return "30d";
}

function windowLabelKey(healthWindow: MonitoringWindow): string {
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
    ["channels-monitoring", domainId ?? "", healthWindow],
    (signal) =>
      fetchChannelFleetMonitoring({ domainId, window: healthWindow, signal }),
  );
  const data = query.data;
  const signals = data ? fleetSignals(data, t) : [];

  return (
    <WidgetFrame
      {...chrome}
      scope={domainId ? `${windowLabel} · ${domainId}` : windowLabel}
      state={frameState(query)}
      badge={data ? overviewBadge(data) : null}
      loadingKind="stat"
      moduleHref={channelMonitoringRoutes.list}
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip items={fleetStats(data, t)} />
          {item.h >= 3 ? <TrendChart series={fleetTrend(data, t)} dividedTop /> : null}
          {item.h >= 5 ? (
            <SignalList
              dividedTop
              maxRows={maxSignalRowsForHeight(item.h, true)}
              footerHref={channelMonitoringRoutes.list}
              footerLabel={t("dashboard.edit.openModule")}
              items={signals}
            />
          ) : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
