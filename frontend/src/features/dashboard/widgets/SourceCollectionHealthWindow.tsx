"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchSourceCollectionHealth } from "@/features/dashboard/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import {
  frameState,
  shortInstant,
  textConfig,
  useWidgetQuery,
  type WindowProps,
} from "./widgetKit";

export function SourceCollectionHealthWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const sourceId = textConfig(item.config, "source_id") || undefined;
  const query = useWidgetQuery(["source-collection-health", sourceId ?? ""], (signal) =>
    fetchSourceCollectionHealth(sourceId, signal),
  );
  const data = query.data;
  const summary = data?.summary;
  const badge =
    summary && summary.structure_failed_sources > 0
      ? { tone: "danger" as const, labelKey: "dashboard.signals.badge.degraded" as const }
      : summary && summary.stale_sources > 0
        ? { tone: "warning" as const, labelKey: "dashboard.signals.badge.degraded" as const }
        : null;

  return (
    <WidgetFrame
      {...chrome}
      scope={sourceId ?? null}
      state={frameState(query, Boolean(data && data.items.length === 0 && summary?.visible_sources === 0))}
      badge={badge}
      loadingKind="stat"
      moduleHref="/console/sources"
      onRetry={() => void query.refetch()}
    >
      {summary ? (
        <>
          <StatStrip
            items={[
              { id: "sources", label: t("dashboard.signals.metric.sources"), value: summary.visible_sources },
              { id: "enabled", label: t("dashboard.signals.metric.enabled"), value: summary.enabled_sources },
              {
                id: "failed",
                label: t("dashboard.signals.metric.structureFailed"),
                value: summary.structure_failed_sources,
                tone: summary.structure_failed_sources > 0 ? "danger" : "neutral",
              },
              {
                id: "stale",
                label: t("dashboard.signals.metric.stale"),
                value: summary.stale_sources,
                tone: summary.stale_sources > 0 ? "warning" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            footerHref="/console/sources"
            footerLabel={t("dashboard.edit.openModule")}
            items={data.items.map((row) => ({
              id: `${row.source_id}-${row.kind}-${row.occurred_at ?? ""}`,
              label: row.source_name,
              href: `/console/sources/${row.source_id}`,
              tone: row.status === "failed" ? "danger" : "warning",
              reason: row.error_code ?? row.summary,
              meta: shortInstant(row.occurred_at),
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
