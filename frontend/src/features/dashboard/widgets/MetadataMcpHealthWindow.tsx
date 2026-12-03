"use client";

import { useTranslate } from "@refinedev/core";

import { MeterList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchMetadataMcpHealth } from "@/features/dashboard/api";

import { capacityTone, frameState, useWidgetQuery, type WindowProps } from "./widgetKit";

export function MetadataMcpHealthWindow({ item: _item, chrome }: WindowProps) {
  const t = useTranslate();
  const query = useWidgetQuery(["metadata-mcp-health"], (signal) =>
    fetchMetadataMcpHealth(signal),
  );
  const data = query.data;
  const objects = (data?.search.objects_written ?? 0) + (data?.search.objects_failed ?? 0);
  const readyRatio = objects > 0 ? data!.search.objects_written / objects : 1;
  const badge =
    data?.endpoint_status === "unreachable"
      ? { tone: "danger" as const, labelKey: "dashboard.signals.badge.unreachable" as const }
      : data?.search.mode === "lexical"
        ? { tone: "warning" as const, labelKey: "dashboard.signals.badge.lexical" as const }
        : null;

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      badge={badge}
      loadingKind="meter"
      moduleHref="/console/mcp/metadata"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "read", label: t("dashboard.signals.metric.readTools"), value: data.tool_surface.read_tools },
              { id: "write", label: t("dashboard.signals.metric.writeTools"), value: data.tool_surface.write_tools },
              { id: "pats", label: t("dashboard.signals.metric.activePats"), value: data.tool_surface.active_pat_count },
              {
                id: "questions",
                label: t("dashboard.signals.metric.openQuestions"),
                value: data.activity.open_questions_objects,
                tone: data.activity.open_questions_objects > 0 ? "warning" : "neutral",
              },
            ]}
          />
          <MeterList
            dividedTop
            items={[
              {
                id: "index",
                label: t("dashboard.signals.metric.indexReady"),
                valueLabel: `${data.search.objects_written}/${objects}`,
                ratio: readyRatio,
                tone: data.search.objects_failed > 0 ? "warning" : capacityTone(readyRatio),
              },
            ]}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
