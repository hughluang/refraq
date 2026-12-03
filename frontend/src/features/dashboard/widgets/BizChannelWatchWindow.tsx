"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { getChannel, listRuns } from "@/features/channels/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import {
  frameState,
  shortInstant,
  textConfig,
  useWidgetQuery,
  type WindowProps,
} from "./widgetKit";

export function BizChannelWatchWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const channelId = textConfig(item.config, "channel_id");
  const query = useWidgetQuery(
    ["channel-watch", channelId],
    async (signal) => {
      const [channel, runs] = await Promise.all([
        getChannel(channelId),
        listRuns(channelId, { limit: 6 }, { signal }),
      ]);
      return { channel: channel.channel, runs };
    },
    Boolean(channelId),
  );
  const data = query.data;
  const failed = data?.runs.items.filter((run) => run.status === "failed").length ?? 0;

  return (
    <WidgetFrame
      {...chrome}
      scope={data?.channel.name ?? null}
      state={channelId ? frameState(query) : "unconfigured"}
      badge={
        data?.channel.persistently_failing
          ? { tone: "danger", labelKey: "dashboard.signals.badge.degraded" }
          : null
      }
      loadingKind="list"
      moduleHref={channelId ? `/console/channels/${channelId}` : "/console/channels"}
      onRetry={() => void query.refetch()}
      onConfigure={chrome.onConfigure}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "runs", label: t("dashboard.signals.metric.runs"), value: data.runs.total },
              {
                id: "failed",
                label: t("dashboard.signals.metric.failed"),
                value: failed,
                tone: failed > 0 ? "danger" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            items={data.runs.items.map((run) => ({
              id: run.job_id,
              label: run.job_id,
              href: `/console/channels/${channelId}/runs/${run.job_id}`,
              tone: run.status === "failed" ? "danger" : run.status === "running" ? "running" : "neutral",
              reason: run.status,
              meta: shortInstant(run.scheduled_for),
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
