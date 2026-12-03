"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchChannelFacets, listChannels } from "@/features/channels/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

export function BizChannelsOverviewWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const domainId = textConfig(item.config, "domain_id") || undefined;
  const query = useWidgetQuery(["channels-overview", domainId ?? ""], async (signal) => {
    const [facets, failing] = await Promise.all([
      fetchChannelFacets({ signal }),
      listChannels({
        domain_id: domainId,
        health: "failing",
        limit: 8,
        signal,
      }),
    ]);
    return { facets, failing };
  });
  const data = query.data;
  const failingCount = data?.failing.total ?? 0;

  return (
    <WidgetFrame
      {...chrome}
      scope={domainId ?? null}
      state={frameState(query)}
      badge={
        failingCount > 0
          ? { tone: "danger", labelKey: "dashboard.signals.badge.degraded" }
          : null
      }
      loadingKind="stat"
      moduleHref="/console/channels"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "total", label: t("dashboard.signals.metric.channels"), value: data.facets.total },
              {
                id: "failing",
                label: t("dashboard.signals.metric.failing"),
                value: failingCount,
                tone: failingCount > 0 ? "danger" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            footerHref="/console/channels"
            footerLabel={t("dashboard.edit.openModule")}
            items={data.failing.items.map((channel) => ({
              id: channel.id,
              label: channel.name,
              href: `/console/channels/${channel.id}`,
              tone: "danger" as const,
              reason: t("dashboard.signals.metric.failing"),
              meta: String(channel.failure_streak),
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
