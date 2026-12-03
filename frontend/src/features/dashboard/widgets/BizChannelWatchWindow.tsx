"use client";

import { useTranslate } from "@refinedev/core";

import type { StatusTone } from "@/components/display/statusTone";
import { SignalList, StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { fetchChannelHealth, listRuns } from "@/features/channels/api";
import { healthTrend, recentRunSignals, watchStats } from "@/features/channels/health";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

export function BizChannelWatchWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const channelId = textConfig(item.config, "channel_id");
  const query = useWidgetQuery(
    ["channel-watch", channelId],
    async (signal) => {
      const [health, runs] = await Promise.all([
        fetchChannelHealth({ channelId, window: "24h", signal }),
        listRuns(channelId, { limit: 6 }, { signal }),
      ]);
      return { health, runs };
    },
    Boolean(channelId),
  );
  const data = query.data;
  const channel = data?.health.channel;
  const badge: StatusTone | null =
    channel && channel.failure_streak >= 3
      ? { tone: "danger", labelKey: "dashboard.signals.badge.degraded" }
      : channel && channel.running > 0
        ? { tone: "running", labelKey: "dashboard.signals.badge.running" }
        : null;

  return (
    <WidgetFrame
      {...chrome}
      scope={channel?.name ?? null}
      state={channelId ? frameState(query) : "unconfigured"}
      badge={badge}
      loadingKind="chart"
      moduleHref={channelId ? `/console/channels/${channelId}` : "/console/channels"}
      onRetry={() => void query.refetch()}
      onConfigure={chrome.onConfigure}
    >
      {data ? (
        <>
          <StatStrip items={watchStats(data.health, t)} />
          <TrendChart series={healthTrend(data.health, t)} dividedTop />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            items={recentRunSignals(data.runs.items, channelId, t)}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
