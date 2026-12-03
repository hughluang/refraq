"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, WidgetFrame } from "@/components/observation";
import { fetchDashboardSignals } from "@/features/dashboard/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import { frameState, shortInstant, useWidgetQuery, type WindowProps } from "./widgetKit";

export function AttentionSignalsWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const query = useWidgetQuery(["signals"], (signal) => fetchDashboardSignals(signal));
  const items = query.data?.items ?? [];

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query, query.data != null && items.length === 0)}
      emptyMessage={t("dashboard.signals.none")}
      loadingKind="list"
      onRetry={() => void query.refetch()}
    >
      <SignalList
        maxRows={maxSignalRowsForHeight(item.h, false)}
        items={items.map((row) => ({
          id: row.id,
          label: row.title,
          href: row.href,
          tone: row.severity,
          reason: row.meta,
          meta: shortInstant(row.occurred_at),
        }))}
      />
    </WidgetFrame>
  );
}
