"use client";

import { useTranslate } from "@refinedev/core";

import { MeterList, StatStrip, TrendChart, WidgetFrame } from "@/components/observation";
import { readHost } from "@/features/platform/host/api";

import { capacityTone, frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function share(used: number | null, total: number | null): number | null {
  if (used == null || total == null || total <= 0) return null;
  return used / total;
}

function pressureTone(ratio: number | null): "neutral" | "warning" | "danger" {
  if (ratio == null || ratio < 0.8) return "neutral";
  if (ratio >= 0.95) return "danger";
  return "warning";
}

export function OpsHostVitalsWindow({ item: _item, chrome }: WindowProps) {
  const t = useTranslate();
  const range = textConfig(_item.config, "range") === "day" ? "day" : "hour";
  const query = useWidgetQuery(["host", range], async () => readHost(range));
  const data = query.data;
  const memory = share(data?.tiles.memory.used_bytes ?? null, data?.tiles.memory.total_bytes ?? null);
  const cpu = data?.tiles.cpu.busy_share ?? null;
  const filesystems = (data?.tiles.filesystems ?? []).slice(0, 3);

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      loadingKind="chart"
      moduleHref="/console/host"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              {
                id: "cpu",
                label: t("dashboard.signals.metric.cpu"),
                value: cpu == null ? "—" : `${Math.round(cpu * 100)}`,
                unit: cpu == null ? undefined : "%",
                tone: pressureTone(cpu),
              },
              {
                id: "memory",
                label: t("dashboard.signals.metric.memory"),
                value: memory == null ? "—" : `${Math.round(memory * 100)}`,
                unit: memory == null ? undefined : "%",
                tone: pressureTone(memory),
              },
            ]}
          />
          <TrendChart
            dividedTop
            yMax={Math.max(1, ...data.charts.run_queue.map((sample) => sample.v ?? 0))}
            series={[
              {
                id: "queue",
                label: t("dashboard.signals.metric.runQueue"),
                tone: "info",
                points: data.charts.run_queue.map((sample) => ({
                  ts: sample.t,
                  value: sample.v,
                })),
              },
            ]}
          />
          <MeterList
            dividedTop
            items={filesystems.flatMap((fs) => {
              if (fs.used_share == null) return [];
              return [{
                id: fs.mount,
                label: fs.mount,
                valueLabel: `${Math.round(fs.used_share * 100)}%`,
                ratio: fs.used_share,
                tone: capacityTone(fs.used_share),
              }];
            })}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
