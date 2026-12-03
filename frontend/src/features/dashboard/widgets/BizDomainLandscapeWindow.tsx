"use client";

import { useTranslate } from "@refinedev/core";

import { MeterList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchDomainLandscape } from "@/features/domains/api";

import { frameState, useWidgetQuery, type WindowProps } from "./widgetKit";

export function BizDomainLandscapeWindow({ item: _item, chrome }: WindowProps) {
  const t = useTranslate();
  const query = useWidgetQuery(["domain-landscape"], (signal) =>
    fetchDomainLandscape({ signal }),
  );
  const data = query.data;
  const entityCount = data?.assets.filter((asset) => asset.kind === "entity").length ?? 0;
  const channelCount = data?.assets.filter((asset) => asset.kind === "channel").length ?? 0;
  const counts = new Map<string, { name: string; count: number }>();
  if (data) {
    const names = new Map(data.domains.map((domain) => [domain.id, domain.name]));
    for (const asset of data.assets) {
      if (!asset.domain_id) continue;
      const current = counts.get(asset.domain_id) ?? {
        name: names.get(asset.domain_id) ?? asset.domain_id,
        count: 0,
      };
      current.count += 1;
      counts.set(asset.domain_id, current);
    }
  }
  const ranked = [...counts.values()].sort((a, b) => b.count - a.count).slice(0, 4);
  const peak = ranked[0]?.count ?? 1;

  return (
    <WidgetFrame
      {...chrome}
      state={frameState(query, Boolean(data && data.domains.length === 0 && data.assets.length === 0))}
      loadingKind="meter"
      moduleHref="/console/domains"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "domains", label: t("dashboard.signals.metric.domains"), value: data.domains.length },
              { id: "entities", label: t("dashboard.signals.metric.entities"), value: entityCount },
              { id: "channels", label: t("dashboard.signals.metric.channels"), value: channelCount },
            ]}
          />
          <MeterList
            dividedTop
            items={ranked.map((row) => ({
              id: row.name,
              label: row.name,
              valueLabel: String(row.count),
              ratio: row.count / peak,
              tone: "info" as const,
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
