"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";
import { fetchEntityServingHealth } from "@/features/dashboard/api";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function issueLabel(
  t: (key: string) => string,
  reason: string,
): string {
  if (reason === "views_pending") return t("dashboard.signals.issue.views_pending");
  if (reason === "publish_failed") return t("dashboard.signals.issue.publish_failed");
  if (reason === "high_error_rate") return t("dashboard.signals.issue.high_error_rate");
  return reason;
}

export function EntityServingHealthWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const windowKey = textConfig(item.config, "window") === "24h" ? "24h" : "1h";
  const query = useWidgetQuery(["entity-serving-health", windowKey], (signal) =>
    fetchEntityServingHealth(windowKey, signal),
  );
  const data = query.data;
  const badge =
    data?.readiness.entity_mcp_status === "unreachable"
      ? { tone: "danger" as const, labelKey: "dashboard.signals.badge.unreachable" as const }
      : data && data.readiness.views_pending_count > 0
        ? { tone: "warning" as const, labelKey: "dashboard.signals.badge.degraded" as const }
        : null;

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query)}
      badge={badge}
      loadingKind="stat"
      moduleHref="/console/entities"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "serving", label: t("dashboard.signals.metric.serving"), value: data.readiness.serving_count },
              { id: "idle", label: t("dashboard.signals.metric.notServing"), value: data.readiness.not_serving_count },
              {
                id: "pending",
                label: t("dashboard.signals.metric.viewsPending"),
                value: data.readiness.views_pending_count,
                tone: data.readiness.views_pending_count > 0 ? "warning" : "neutral",
              },
              {
                id: "errors",
                label: t("dashboard.signals.metric.errors"),
                value: data.traffic.error_count,
                tone: data.traffic.error_count > 0 ? "danger" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            footerHref="/console/entities"
            footerLabel={t("dashboard.edit.openModule")}
            items={data.issues.map((issue) => ({
              id: issue.entity_id,
              label: issue.name,
              href: `/console/entities/${issue.entity_id}`,
              tone: issue.reason === "views_pending" ? "warning" : "danger",
              reason: issueLabel(t, issue.reason),
              meta: String(issue.detail_count),
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
