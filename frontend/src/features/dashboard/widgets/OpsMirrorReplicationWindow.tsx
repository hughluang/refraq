"use client";

import { useTranslate } from "@refinedev/core";

import { StatStrip, WidgetFrame } from "@/components/observation";
import { getFleetOverview, listMirrorInventory } from "@/features/metadata/mirrors/api";
import { syncProgressText } from "@/features/metadata/mirrors/syncView";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

export function OpsMirrorReplicationWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const sourceId = textConfig(item.config, "source_id") || undefined;
  const query = useWidgetQuery(["mirrors", sourceId ?? ""], async (signal) => {
    const [overview, inventory] = await Promise.all([
      getFleetOverview({ source_id: sourceId }, signal),
      listMirrorInventory({ source_id: sourceId, limit: 12, offset: 0, sort: "priority" }),
    ]);
    return { overview, inventory };
  });
  const data = query.data;
  const attention = data?.overview.attention_count ?? 0;
  const lagging = data?.inventory.items.find((row) => (row.sync?.pending ?? 0) > 0 || row.sync?.source_stalled)
    ?? data?.inventory.items[0];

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
      loadingKind="stat"
      moduleHref="/console/mirrors"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <StatStrip
          items={[
            { id: "attention", label: t("fleet.state.attention"), value: data.overview.states.attention.count, tone: attention > 0 ? "warning" : "neutral" },
            { id: "copying", label: t("fleet.state.copying"), value: data.overview.states.copying.count },
            { id: "synchronizing", label: t("fleet.state.synchronizing"), value: data.overview.states.synchronizing.count },
            { id: "lagging", label: lagging?.qualified_table ?? t("sync.title"), value: lagging ? syncProgressText(lagging.sync, t) : "—" },
          ]}
        />
      ) : null}
    </WidgetFrame>
  );
}
