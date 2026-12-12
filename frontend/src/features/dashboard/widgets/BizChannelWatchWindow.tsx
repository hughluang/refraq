"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { listRuns } from "@/features/channels/definitions/api";
import { fetchChannelMonitoring } from "@/features/channels/monitoring/api";
import { watchBadge, watchStats } from "@/features/channels/monitoring/present";
import { channelMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

export function BizChannelWatchWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const channelId = textConfig(item.config, "channel_id");
  const query = useWidgetQuery(
    ["channel-monitoring", channelId],
    async (signal) => {
      const [detail, runs] = await Promise.all([
        fetchChannelMonitoring(channelId, { window: "24h", signal }),
        listRuns(channelId, { limit: 6 }, { signal }),
      ]);
      return { detail, runs };
    },
    Boolean(channelId),
  );
  const data = query.data;
  const detail = data?.detail;

  return (
    <WidgetFrame
      {...chrome}
      scope={detail?.name ?? null}
      state={channelId ? frameState(query) : "unconfigured"}
      badge={detail ? watchBadge(detail) : null}
      loadingKind="stat"
      moduleHref={channelId ? channelMonitoringRoutes.show(channelId) : channelMonitoringRoutes.list}
      onRetry={() => void query.refetch()}
    >
      {detail ? (
        <>
          <StatStrip items={watchStats(detail, t)} />
          {item.h >= 4 && data ? (
            <SignalList
              dividedTop
              maxRows={maxSignalRowsForHeight(item.h, true)}
              items={data.runs.items.map((run) => {
                const named = run as typeof run & {
                  nodes?: { id: string; name: string }[];
                };
                return {
                id: run.job_id,
                label:
                  named.nodes?.find((node) => node.id === run.failed_node_id)?.name ??
                  run.failed_node_id ??
                  run.status,
                href: `/console/channels/${channelId}/runs/${run.job_id}`,
                tone: run.status === "failed" ? "danger" : "neutral",
                reason: t(`channels.runs.trigger.${run.trigger_kind}`),
              };
              })}
            />
          ) : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
