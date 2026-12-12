"use client";

import { useTranslate } from "@refinedev/core";

import { StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { readServiceHealth } from "@/features/platform/service-health/api";
import type { ProcessSummary, ServiceHealthWindow } from "@/features/platform/service-health/types";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function processTone(proc: ProcessSummary): "neutral" | "warning" | "danger" {
  if (proc.up === false) return "danger";
  if ((proc.loop_lag_seconds ?? 0) >= 5) return "danger";
  if ((proc.error_rate ?? 0) >= 0.05) return "danger";
  if ((proc.p95_seconds ?? 0) >= 10) return "warning";
  return "neutral";
}

function formatErrorRate(proc: ProcessSummary): string {
  if (proc.up === false) return "DOWN";
  if (proc.error_rate != null) return `${(proc.error_rate * 100).toFixed(1)}%`;
  if (proc.event_count > 0) return String(proc.event_count);
  return "—";
}

function formatP95(proc: ProcessSummary): string | undefined {
  if (proc.p95_seconds == null) return undefined;
  if (proc.p95_seconds < 1) return `p95 ${Math.round(proc.p95_seconds * 1000)}ms`;
  return `p95 ${proc.p95_seconds.toFixed(1)}s`;
}

export function OpsServiceHealthWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const windowParam: ServiceHealthWindow =
    textConfig(item.config, "window") === "24h" ? "24h" : "1h";
  const query = useWidgetQuery(
    ["service-health", windowParam],
    async () => readServiceHealth(windowParam),
  );
  const data = query.data;
  const processes = data?.processes ?? [];
  const apiTrend = data?.trends.find((tr) => tr.process === "api");
  const entityTrend = data?.trends.find((tr) => tr.process === "entity_mcp");
  const chartPoints = apiTrend?.request_rate ?? [];
  const errPoints = entityTrend?.error_rate ?? [];
  const yMax = Math.max(
    1,
    ...chartPoints.map((pt) => pt.v ?? 0),
    ...errPoints.map((pt) => (pt.v ?? 0) * 100),
  );

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      loadingKind="chart"
      moduleHref="/console/services"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={processes.map((proc) => ({
              id: proc.process,
              label: t(`services.process.${proc.process}`),
              value: formatErrorRate(proc),
              unit: formatP95(proc),
              tone: processTone(proc),
            }))}
          />
          {chartPoints.length > 0 ? (
            <TrendChart
              dividedTop
              yMax={yMax}
              series={[
                {
                  id: "rps",
                  label: t("services.metric.requestRate"),
                  tone: "info",
                  points: chartPoints.map((pt) => ({ ts: pt.ts, value: pt.v })),
                },
                {
                  id: "err",
                  label: t("services.metric.errorRatePct"),
                  tone: "primary",
                  points: errPoints.map((pt) => ({
                    ts: pt.ts,
                    value: pt.v == null ? null : pt.v * 100,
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
