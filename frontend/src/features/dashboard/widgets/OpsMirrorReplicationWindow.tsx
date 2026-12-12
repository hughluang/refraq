"use client";

import { useTranslate } from "@refinedev/core";

import { StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { getFleetOverview, getFleetThroughput } from "@/features/metadata/mirrors/api";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function hoursFor(windowKey: string): number {
  if (windowKey === "24h") return 24;
  if (windowKey === "6h") return 6;
  return 1;
}

export function OpsMirrorReplicationWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const sourceId = textConfig(item.config, "source_id") || undefined;
  const windowKey = textConfig(item.config, "window") || "1h";
  const hours = hoursFor(windowKey);
  const query = useWidgetQuery(["mirrors", sourceId ?? "", windowKey], async (signal) => {
    const [overview, throughput] = await Promise.all([
      getFleetOverview({ source_id: sourceId }, signal),
      getFleetThroughput({ source_id: sourceId, hours }, signal),
    ]);
    return { overview, throughput };
  });
  const data = query.data;
  const attention = data?.overview.attention_count ?? 0;

  return (
    <WidgetFrame
      {...chrome}
      scope={sourceId ?? null}
      state={frameState(query)}
      badge={
        attention > 0
          ? { tone: "warning", labelKey: "dashboard.signals.badge.degraded" }
          : null
      }
      loadingKind="chart"
      moduleHref="/console/mirrors"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "mirrors", label: t("dashboard.signals.metric.mirrors"), value: data.overview.mirror_count },
              {
                id: "attention",
                label: t("dashboard.signals.metric.attention"),
                value: attention,
                tone: attention > 0 ? "warning" : "neutral",
              },
            ]}
          />
          <TrendChart
            dividedTop
            series={[
              {
                id: "received",
                label: t("dashboard.signals.metric.received"),
                tone: "info",
                unit: " MB/s",
                points: data.throughput.points.map((point) => ({
                  ts: point.bucket_start,
                  value: point.received.value,
                })),
              },
              {
                id: "committed",
                label: t("dashboard.signals.metric.committed"),
                tone: "primary",
                unit: " MB/s",
                points: data.throughput.points.map((point) => ({
                  ts: point.bucket_start,
                  value: point.committed.value,
                })),
              },
            ]}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
