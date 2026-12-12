"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchJobFacets } from "@/features/dashboard/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";
import { listJobs } from "@/features/operations/jobs/api";

import { frameState, shortInstant, textConfig, useWidgetQuery, type WindowProps } from "./widgetKit";

export function OpsJobsSchedulesWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const kind = textConfig(item.config, "kind") || undefined;
  const query = useWidgetQuery(["jobs", kind ?? ""], async (signal) => {
    const [facets, failed] = await Promise.all([
      fetchJobFacets(kind, signal),
      listJobs({ kind, status: "failed", limit: 6 }),
    ]);
    return { facets, failed };
  });
  const data = query.data;

  return (
    <WidgetFrame
      {...chrome}
      scope={kind ?? null}
      state={frameState(query)}
      badge={
        data && data.facets.failed_24h > 0
          ? { tone: "danger", labelKey: "dashboard.signals.badge.degraded" }
          : data && data.facets.running > 0
            ? { tone: "running", labelKey: "dashboard.signals.badge.running" }
            : null
      }
      loadingKind="stat"
      moduleHref="/console/jobs"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          <StatStrip
            items={[
              { id: "queued", label: t("dashboard.signals.metric.queued"), value: data.facets.queued },
              {
                id: "running",
                label: t("dashboard.signals.metric.running"),
                value: data.facets.running,
                tone: data.facets.running > 0 ? "running" : "neutral",
              },
              { id: "ok", label: t("dashboard.signals.metric.succeeded24h"), value: data.facets.succeeded_24h },
              {
                id: "failed",
                label: t("dashboard.signals.metric.failed24h"),
                value: data.facets.failed_24h,
                tone: data.facets.failed_24h > 0 ? "danger" : "neutral",
              },
            ]}
          />
          <SignalList
            dividedTop
            maxRows={maxSignalRowsForHeight(item.h, true)}
            footerHref="/console/jobs"
            footerLabel={t("dashboard.edit.openModule")}
            items={data.failed.items.map((job) => ({
              id: job.id,
              label: job.summary || job.id,
              href: `/console/jobs`,
              tone: "danger" as const,
              reason: job.error_code,
              meta: shortInstant(job.finished_at),
            }))}
          />
        </>
      ) : null}
    </WidgetFrame>
  );
}
