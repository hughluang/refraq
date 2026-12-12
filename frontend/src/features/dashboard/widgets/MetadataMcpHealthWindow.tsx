"use client";

import { useTranslate } from "@refinedev/core";

import { type ComponentProps } from "react";

import { StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { fetchMetadataServiceHealth } from "@/features/platform/service-health/metadata/api";
import type { MetadataServiceWindow } from "@/features/platform/service-health/metadata/types";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

type BadgeKey = NonNullable<ComponentProps<typeof WidgetFrame>["badge"]>["labelKey"];

function formatP95(p95Ms: number | null): string {
  if (p95Ms == null) return "—";
  if (p95Ms < 1000) return `${p95Ms}ms`;
  return `${(p95Ms / 1000).toFixed(1)}s`;
}

export function MetadataMcpHealthWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const windowParam: MetadataServiceWindow =
    textConfig(item.config, "window") === "24h" ? "24h" : "1h";
  const query = useWidgetQuery(
    ["metadata-service-health", windowParam],
    (signal) => fetchMetadataServiceHealth(windowParam, signal),
  );
  const data = query.data;

  const firstReason = data?.reasons[0];
  const badge =
    data?.status === "unhealthy"
      ? {
          tone: "danger" as const,
          labelKey: (firstReason
            ? `services.metadata.reason.${firstReason}`
            : "services.metadata.status.unhealthy") as BadgeKey,
        }
      : data?.status === "attention"
        ? {
            tone: "warning" as const,
            labelKey: (firstReason
              ? `services.metadata.reason.${firstReason}`
              : "services.metadata.status.attention") as BadgeKey,
          }
        : null;

  const errorTone =
    data && data.total_calls >= 20 && data.service_error_rate >= 0.05
      ? ("danger" as const)
      : ("neutral" as const);
  const latencyTone =
    data && data.p95_ms != null && data.p95_ms > data.slo.latency_target_ms
      ? ("warning" as const)
      : ("neutral" as const);
  const budgetTone = data?.slo.budget_exhausted
    ? ("danger" as const)
    : data && data.slo.error_budget_remaining < 0.25
      ? ("warning" as const)
      : ("neutral" as const);

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      badge={badge}
      loadingKind="chart"
      moduleHref="/console/services/metadata"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              {
                id: "calls",
                label: t("services.metadata.metric.calls"),
                value: data.total_calls,
              },
              {
                id: "errorRate",
                label: t("services.metadata.metric.serviceErrorRate"),
                value: `${(data.service_error_rate * 100).toFixed(1)}%`,
                tone: errorTone,
              },
              {
                id: "p95",
                label: t("services.metadata.metric.p95"),
                value: formatP95(data.p95_ms),
                tone: latencyTone,
              },
              {
                id: "budget",
                label: t("services.metadata.metric.sloBudget"),
                value: `${Math.round(data.slo.error_budget_remaining * 100)}%`,
                tone: budgetTone,
              },
            ]}
          />
          {data.series.length > 0 ? (
            <TrendChart
              dividedTop
              series={[
                {
                  id: "calls",
                  label: t("services.metadata.metric.calls"),
                  tone: "info",
                  points: data.series.map((pt) => ({ ts: pt.ts, value: pt.calls })),
                },
                {
                  id: "service_errors",
                  label: t("services.metadata.metric.serviceErrors"),
                  tone: "primary",
                  points: data.series.map((pt) => ({
                    ts: pt.ts,
                    value: pt.service_errors,
                  })),
                },
              ]}
            />
          ) : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
