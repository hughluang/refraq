"use client";

import { Button, Group, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { SectionHeader } from "@/components/layout/SectionHeader";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { MeterList, StatStrip, TrendChart } from "@/components/observation";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { ApiError } from "@/lib/api";

import { fetchChangedFieldCounts } from "./api";
import { formatRate } from "./present";
import type { ChannelMonitoring } from "./types";

export function WriteQuality({ detail }: { detail: ChannelMonitoring }) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const summary = detail.write_quality;
  const ratio = t("channelMonitoring.writes.ratio");
  return (
    <section>
      <SectionHeader order={2} title={t("channelMonitoring.writes.title")} />
      {summary.matched === 0 ? (
        <Text size="sm" c="dimmed">{t("channelMonitoring.writes.empty")}</Text>
      ) : (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            {t("channelMonitoring.writes.scope", { version: summary.version, count: summary.runs })}
          </Text>
          <StatStrip items={[
            { id: "ratio", label: ratio, value: formatRate(summary.update_ratio) },
            { id: "matched", label: t("channelMonitoring.writes.matched"), value: summary.matched },
            { id: "updated", label: t("channelMonitoring.writes.updated"), value: summary.updated },
            { id: "unchanged", label: t("channelMonitoring.writes.unchanged"), value: summary.unchanged },
            { id: "streak", label: t("channelMonitoring.writes.streak"), value: summary.full_update_streak },
          ]} />
          {detail.write_trend.length > 1 ? (
            <TrendChart yMax={100} series={[{
              id: "update_ratio",
              label: ratio,
              unit: "%",
              points: detail.write_trend.map((point) => ({
                ts: showInstant(point.bucket_start),
                value: Number((point.update_ratio * 100).toFixed(2)),
              })),
            }]} />
          ) : null}
          <Text size="sm" fw={600}>{t("channelMonitoring.writes.latest")}</Text>
          {detail.write_runs.map((run) => (
            <Group key={run.job_id} justify="space-between" gap="xs">
              {run.evidence_href ? (
                <ConsoleLink href={run.evidence_href}>{showInstant(run.finished_at)}</ConsoleLink>
              ) : (
                <Text size="sm" c="dimmed">{showInstant(run.finished_at)}</Text>
              )}
              <Text size="sm">
                {t("channelMonitoring.writes.run", run)} · {formatRate(run.update_ratio)}
              </Text>
            </Group>
          ))}
        </Stack>
      )}
    </section>
  );
}

export function ChangedFields({ entityId }: { entityId: string }) {
  const t = useTranslate();
  const [open, setOpen] = useState(false);
  const { data, error, isFetching } = useQuery({
    queryKey: ["entity-changed-fields", entityId],
    queryFn: ({ signal }) => fetchChangedFieldCounts(entityId, signal),
    enabled: open,
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  return (
    <>
      <Button
        variant="subtle"
        size="compact-sm"
        ml="xs"
        aria-expanded={open}
        loading={isFetching}
        onClick={() => setOpen(!open)}
      >
        {t(open ? "channelMonitoring.writes.hideFields" : "channelMonitoring.writes.showFields")}
      </Button>
      {open && error ? (
        <Text size="sm" role="status">
          {t(error instanceof ApiError && error.status === 403
            ? "channelMonitoring.writes.denied"
            : "channelMonitoring.writes.unavailable")}
        </Text>
      ) : null}
      {open && data && !error && !isFetching ? (
        <Stack gap="xs" py="xs">
          <Text size="sm" c="dimmed">
            {data.sampled_updates
              ? t("channelMonitoring.writes.sample", { count: data.sampled_updates })
              : t("channelMonitoring.writes.noSample")}
          </Text>
          {data.sampled_updates > 0 ? (
            <MeterList items={data.fields.map(({ name, count }) => ({
              id: name,
              label: name,
              valueLabel: String(count),
              ratio: count / data.sampled_updates,
            }))} />
          ) : null}
        </Stack>
      ) : null}
    </>
  );
}
