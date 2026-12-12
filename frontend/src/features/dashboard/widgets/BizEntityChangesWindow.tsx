"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, WidgetFrame } from "@/components/observation";
import { listEntityChangeLog } from "@/features/entities/definitions/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import {
  frameState,
  shortInstant,
  textConfig,
  useWidgetQuery,
  type WindowProps,
} from "./widgetKit";

export function BizEntityChangesWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const entityId = textConfig(item.config, "entity_id");
  const changeKind = textConfig(item.config, "change_kind");
  const query = useWidgetQuery(
    ["entity-changes", entityId, changeKind],
    (signal) =>
      listEntityChangeLog(entityId, {
        operation: changeKind || undefined,
        signal,
      }),
    Boolean(entityId),
  );
  const rows = query.data?.items ?? [];

  return (
    <WidgetFrame
      {...chrome}
      state={entityId ? frameState(query, query.data != null && rows.length === 0) : "unconfigured"}
      loadingKind="list"
      moduleHref={entityId ? `/console/entities/${entityId}` : "/console/entities"}
      onRetry={() => void query.refetch()}
      onConfigure={chrome.onConfigure}
    >
      <SignalList
        maxRows={maxSignalRowsForHeight(item.h, false)}
        items={rows.map((row) => ({
          id: String(row.sequence),
          label: row.subject_label || row.subject || `#${row.sequence}`,
          href: `/console/entities/${entityId}`,
          tone: row.operation === "delete" ? "danger" : row.operation === "update" ? "warning" : "info",
          reason: row.operation,
          meta: shortInstant(row.occurred_at),
        }))}
      />
    </WidgetFrame>
  );
}
