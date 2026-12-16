"use client";

import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { monitoringDetailHref, monitoringHref } from "@/features/entities/monitoring/links";
import { useViewerScope } from "@/features/identity/useViewerScope";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";
import { fetchFleetMonitoring } from "@/features/entities/monitoring/api";

import { frameState, textConfig, type WindowProps } from "./widgetKit";

export function EntityServingHealthWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const windowKey = textConfig(item.config, "window") === "24h" ? "24h" : "1h";
  const scope = useViewerScope();
  const params = { window: windowKey, limit: 8 } as const;
  const listHref = monitoringHref(entityMonitoringRoutes.list, windowKey);
  const query = useQuery({
    queryKey: ["dashboard", "entity-monitoring-widget", scope, params],
    queryFn: ({ signal }) => fetchFleetMonitoring(params, signal),
    placeholderData: undefined,
  });
  const data = query.data;
  const badge =
    data?.entity_mcp_status === "unreachable" && !data.entity_mcp_inconsistent
      ? { tone: "danger" as const, labelKey: "dashboard.signals.badge.unreachable" as const }
      : data &&
          (data.entity_mcp_inconsistent ||
            data.views_pending_count > 0 ||
            data.unhealthy_count > 0)
        ? { tone: "warning" as const, labelKey: "dashboard.signals.badge.degraded" as const }
        : null;

  const issueItems = (data?.items ?? [])
    .filter((row) => row.overall_status === "unhealthy" || row.overall_status === "attention")
    .map((row) => {
      const firstReason =
        (["service", "freshness", "volume", "structure", "quality"] as const)
          .map((p) => row.pillars[p]?.reason_code)
          .find(Boolean) ?? row.overall_status;
      return {
        id: row.entity_id,
        label: row.name,
        href: monitoringDetailHref(row.entity_id, windowKey),
        tone:
          row.overall_status === "unhealthy"
            ? ("danger" as const)
            : ("warning" as const),
        reason: firstReason,
        meta: row.error_count > 0 ? String(row.error_count) : undefined,
      };
    });

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      badge={badge}
      loadingKind="stat"
      moduleHref={listHref}
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              {
                id: "serving",
                label: t("dashboard.signals.metric.serving"),
                value: data.serving_count,
              },
              {
                id: "idle",
                label: t("dashboard.signals.metric.notServing"),
                value: data.not_serving_count,
              },
              {
                id: "pending",
                label: t("dashboard.signals.metric.viewsPending"),
                value: data.views_pending_count,
                tone: data.views_pending_count > 0 ? "warning" : "neutral",
              },
              {
                id: "errors",
                label: t("dashboard.signals.metric.errors"),
                value: data.error_count,
                tone: data.error_count > 0 ? "danger" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            footerHref={listHref}
            footerLabel={t("dashboard.edit.openModule")}
            items={issueItems}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
