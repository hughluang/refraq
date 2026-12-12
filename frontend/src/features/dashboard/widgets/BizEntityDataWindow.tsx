"use client";

import { useTranslate } from "@refinedev/core";

import { DataPeek, StatStrip, WidgetFrame } from "@/components/observation";
import { getEntity } from "@/features/entities/definitions/api";
import { queryEntityPeek } from "@/features/dashboard/api";

import { frameState, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

function configuredFilters(config: Record<string, unknown>) {
  const where = config.where;
  if (!Array.isArray(where) || where.length === 0) return undefined;
  return { all: where };
}

function configuredSort(
  config: Record<string, unknown>,
): { field: string; direction: "asc" | "desc" } | undefined {
  const order = config.order_by;
  if (!Array.isArray(order) || order.length === 0) return undefined;
  const first = order[0];
  if (!first || typeof first !== "object") return undefined;
  const field = "field" in first && typeof first.field === "string" ? first.field : "";
  const direction: "asc" | "desc" =
    "direction" in first && first.direction === "desc" ? "desc" : "asc";
  if (!field) return undefined;
  return { field, direction };
}

function configuredColumns(config: Record<string, unknown>): string[] | undefined {
  const columns = config.columns;
  if (!Array.isArray(columns)) return undefined;
  const names = columns.filter((item): item is string => typeof item === "string" && item.length > 0);
  return names.length > 0 ? names.slice(0, 5) : undefined;
}

export function BizEntityDataWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const entityId = textConfig(item.config, "entity_id");
  const mode = textConfig(item.config, "mode") || "stat_and_table";
  const limitRaw = item.config.limit;
  const limit = typeof limitRaw === "number" ? Math.min(10, Math.max(1, limitRaw)) : 5;
  const query = useWidgetQuery(
    ["entity-data", entityId, mode, limit, JSON.stringify(item.config.where ?? null)],
    async (signal) => {
      const entity = await getEntity(entityId, { signal });
      const rows = await queryEntityPeek(entity.entity.table_name, {
        limit,
        include_total: true,
        fields: configuredColumns(item.config),
        filters: configuredFilters(item.config),
        sort: configuredSort(item.config),
      });
      return { name: entity.entity.name, tableName: entity.entity.table_name, rows };
    },
    Boolean(entityId),
  );
  const data = query.data;
  const showStat = mode !== "table";
  const showTable = mode !== "stat";
  const columns = (configuredColumns(item.config) ??
    Object.keys(data?.rows.items[0] ?? {}).slice(0, 5)
  ).map((key) => ({ key, label: key }));

  return (
    <WidgetFrame
      {...chrome}
      scope={data?.name ?? (textConfig(item.config, "title") || null)}
      state={entityId ? frameState(query, Boolean(data && data.rows.total === 0)) : "unconfigured"}
      loadingKind={showTable ? "list" : "stat"}
      moduleHref={entityId ? `/console/entities/${entityId}` : "/console/entities"}
      onRetry={() => void query.refetch()}
      onConfigure={chrome.onConfigure}
    >
      {data ? (
        <>
          {showStat ? (
            <StatStrip
              hero={mode === "stat"}
              standalone={mode === "stat"}
              items={[
                {
                  id: "rows",
                  label: t("dashboard.signals.metric.rows"),
                  value: data.rows.total ?? data.rows.items.length,
                },
              ]}
            />
          ) : null}
          {showTable ? <DataPeek columns={columns} rows={data.rows.items} /> : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
