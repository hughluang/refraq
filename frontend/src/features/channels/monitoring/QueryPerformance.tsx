"use client";

import { Stack, Table, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { SectionHeader } from "@/components/layout/SectionHeader";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { StatStrip } from "@/components/observation";
import { useShowInstant } from "@/hooks/useFormatInstant";

import { formatDuration } from "./present";
import type { ChannelMonitoring, QueryPerformance } from "./types";

function bytes(value: number | null) {
  if (value == null) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i++;
  }
  return `${Number(value.toFixed(1))} ${units[i]}`;
}

function written(metrics: QueryPerformance) {
  const partial = metrics.measured_count > 0 && metrics.measured_count < metrics.query_count;
  return (partial ? "≥ " : "") + bytes(metrics.temp_written_bytes);
}

export function QueryScope({ since }: { since: string }) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  return (
    <Text size="xs" c="dimmed">
      {t("channelMonitoring.query.scope", { since: showInstant(since) })}
    </Text>
  );
}

export function QueryCell({ metrics }: { metrics: QueryPerformance }) {
  const t = useTranslate();
  if (!metrics.query_count) return <>—</>;
  return (
    <Stack gap={0}>
      <Text size="sm">{t("channelMonitoring.query.spillValue", { size: written(metrics) })}</Text>
      <Text size="xs" c="dimmed">
        {t("channelMonitoring.query.counts", {
          duration: formatDuration(metrics.query_duration_ms),
          count: metrics.slow_query_count,
        })}
      </Text>
    </Stack>
  );
}

type Entry = ChannelMonitoring["query_nodes"][number] | ChannelMonitoring["query_runs"][number];

function QueryTable({ title, rows }: { title: string; rows: Entry[] }) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  return (
    <Table.ScrollContainer minWidth={910}>
      <Table fz="sm" withRowBorders>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>{title}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.calls")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.slow")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.rows")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.duration")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.meanMax")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.read")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.written")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.coverage")}</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((row) => (
            <Table.Tr key={"node_id" in row ? `${row.version}/${row.node_id}` : row.job_id}>
              <Table.Td>
                {"node_id" in row ? row.node_id : row.evidence_href ? (
                  <ConsoleLink href={row.evidence_href}>{showInstant(row.finished_at)}</ConsoleLink>
                ) : showInstant(row.finished_at)}
                <Text size="xs" c="dimmed">{row.version == null ? "—" : `v${row.version}`}</Text>
              </Table.Td>
              <Table.Td>{row.query_count}</Table.Td>
              <Table.Td>{row.slow_query_count}</Table.Td>
              <Table.Td>{row.rows_returned.toLocaleString()}</Table.Td>
              <Table.Td>{formatDuration(row.query_duration_ms)}</Table.Td>
              <Table.Td>
                {formatDuration(Math.round(row.query_duration_ms / row.query_count))}
                {" / "}{formatDuration(row.max_query_duration_ms)}
              </Table.Td>
              <Table.Td>{bytes(row.temp_read_bytes)}</Table.Td>
              <Table.Td>{written(row)}</Table.Td>
              <Table.Td>{row.measured_count} / {row.query_count}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

export function QueryPerformancePanel({ detail }: { detail: ChannelMonitoring }) {
  const t = useTranslate();
  const metrics = detail.query_performance;
  return (
    <section>
      <SectionHeader order={2} title={t("channelMonitoring.query.title")} />
      <Stack gap="sm">
        <QueryScope since={detail.query_since} />
        {!metrics.query_count ? (
          <Text size="sm" c="dimmed">{t("channelMonitoring.query.empty")}</Text>
        ) : (
          <>
            <StatStrip items={[
              { id: "calls", label: t("channelMonitoring.query.calls"), value: metrics.query_count },
              { id: "slow", label: t("channelMonitoring.query.slow"), value: metrics.slow_query_count },
              { id: "duration", label: t("channelMonitoring.query.duration"), value: formatDuration(metrics.query_duration_ms) },
              { id: "spill", label: t("channelMonitoring.query.written"), value: written(metrics) },
              { id: "coverage", label: t("channelMonitoring.query.coverage"), value: `${metrics.measured_count} / ${metrics.query_count}` },
            ]} />
            <QueryTable title={t("channelMonitoring.query.nodes")} rows={detail.query_nodes} />
            <QueryTable title={t("channelMonitoring.query.recent")} rows={detail.query_runs} />
          </>
        )}
      </Stack>
    </section>
  );
}
