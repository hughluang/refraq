"use client";

import { useTranslate } from "@refinedev/core";

import { DataPeek, StatStrip, WidgetFrame } from "@/components/observation";
import { getEntity } from "@/features/entities/definitions/api";
import { queryDataRows, type DataQueryBody } from "@/features/entities/definitions/accessApi";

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
  const statOnly = item.config.mode === "stat";
  const limitRaw = item.config.limit;
  const body: DataQueryBody = {
    limit: typeof limitRaw === "number" ? Math.min(10, Math.max(1, limitRaw)) : 5,
    total_mode: item.config.mode === "table" ? "none" : "exact",
    fields: configuredColumns(item.config),
    filters: configuredFilters(item.config),
    sort: configuredSort(item.config),
  };
  const query = useWidgetQuery(
    ["entity-data", entityId, body],
    async (signal) => {
      const entity = await getEntity(entityId, { signal });
      const { items, total } = await queryDataRows(entity.entity.table_name, body);
      return { name: entity.entity.name, items, total };
    },
    Boolean(entityId),
  );
  const data = query.data;
  const empty = data?.total === null ? data.items.length === 0 : data?.total === 0;
  const columns = (body.fields ?? Object.keys(data?.items[0] ?? {}).slice(0, 5))
    .map((key) => ({ key, label: key }));

  return (
    <WidgetFrame
      {...chrome}
      scope={data?.name ?? (textConfig(item.config, "title") || null)}
      state={entityId ? frameState(query, empty) : "unconfigured"}
      loadingKind={statOnly ? "stat" : "list"}
      moduleHref={entityId ? `/console/entities/${entityId}` : "/console/entities"}
      onRetry={() => void query.refetch()}
      onConfigure={chrome.onConfigure}
    >
      {data ? (
        <>
          {data.total !== null ? (
            <StatStrip
              hero={statOnly}
              standalone={statOnly}
              items={[
                {
                  id: "rows",
                  label: t("dashboard.signals.metric.rows"),
                  value: data.total,
                },
              ]}
            />
          ) : null}
          {!statOnly && <DataPeek columns={columns} rows={data.items} />}
        </>
      ) : null}
    </WidgetFrame>
  );
}
