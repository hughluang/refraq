"use client";

import { Button, Checkbox, Group, Paper, SegmentedControl, Stack, Table, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";

import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RowActions } from "@/components/display/RowActions";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageTabs } from "@/components/layout/consoleTabs";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { MeterList, StatStrip, TrendChart } from "@/components/observation";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { getDatasetCapacity } from "@/features/channels/definitions/api";
import { DatasetUsagePage } from "@/features/channels/dataset-usage/DatasetUsagePage";
import { channelMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { isRefreshing, listStateOf } from "@/lib/list-state";
import { useListQuery } from "@/hooks/useListQuery";

import { QueryCell, QueryScope } from "./QueryPerformance";
import { fetchChannelFleetMonitoring } from "./api";
import {
  diagnosisText,
  fleetStats,
  fleetTrend,
  formatDuration,
  formatRate,
  pillarLabel,
  statusLabel,
} from "./present";
import type { MonitoringRow, MonitoringWindow } from "./types";

const TABS = [
  { value: "overview", labelKey: "channelMonitoring.tabs.overview" },
  { value: "datasets", labelKey: "channelMonitoring.tabs.datasets" },
] as const;

const FILTERS = [
  {
    key: "query_filter",
    type: "select" as const,
    defaultValue: "all",
    accept: ["all", "slow", "spill"],
  },
  {
    key: "query_sort",
    type: "select" as const,
    defaultValue: "health",
    accept: ["health", "duration", "spill"],
  },
  {
    key: "tab",
    type: "select" as const,
    defaultValue: "overview",
    accept: ["overview", "datasets"],
  },
  {
    key: "status",
    type: "select" as const,
    defaultValue: "all",
    accept: ["all", "unhealthy", "attention", "healthy", "unknown"],
  },
  {
    key: "pillar",
    type: "select" as const,
    defaultValue: "all",
    accept: ["all", "runs", "cadence", "checkpoint", "admission"],
  },
  {
    key: "window",
    type: "select" as const,
    defaultValue: "24h",
    accept: ["24h", "7d", "30d"],
  },
  {
    key: "had_failures",
    type: "select" as const,
    defaultValue: "0",
    accept: ["0", "1"],
  },
];

function rhythm(row: MonitoringRow, t: (key: string, options?: Record<string, unknown>) => string) {
  if (row.trigger_type === "trigger.scheduled" && row.next_run_at) {
    return t("channelMonitoring.nextRun", { time: row.next_run_at });
  }
  if (row.unconsumed != null) {
    return t("channelMonitoring.unconsumed", { count: row.unconsumed });
  }
  if (row.queued) return t("channelMonitoring.queued");
  if (row.running) return t("channelMonitoring.running");
  return "—";
}

export function ChannelMonitoringPage() {
  const t = useTranslate();
  const query = useListQuery({ filters: FILTERS });
  const tab = query.select("tab");
  const status = query.select("status");
  const pillar = query.select("pillar");
  const healthWindow = query.select("window") as MonitoringWindow;
  const hadFailures = query.select("had_failures") === "1";
  const queryFilter = query.select("query_filter");
  const querySort = query.select("query_sort");
  const fleet = useQuery({
    queryKey: [
      "channel-monitoring",
      healthWindow,
      status,
      pillar,
      query.search,
      hadFailures,
      queryFilter,
      querySort,
      query.page,
    ],
    queryFn: ({ signal }) =>
      fetchChannelFleetMonitoring({
        window: healthWindow,
        status: status === "all" ? undefined : status,
        pillar: pillar === "all" ? undefined : pillar,
        q: query.search || undefined,
        hadFailures,
        queryFilter: queryFilter === "all" ? undefined : queryFilter,
        querySort: querySort === "health" ? undefined : querySort,
        limit: 50,
        offset: (query.page - 1) * 50,
        signal,
      }),
  });
  const capacity = useQuery({
    queryKey: ["channel-dataset-capacity"],
    queryFn: () => getDatasetCapacity(),
  });
  const rows = fleet.data?.items ?? [];
  const presentation = {
    state: listStateOf({
      loading: fleet.isLoading,
      error: fleet.isError ? "error" : null,
      total: fleet.data?.total ?? 0,
      itemCount: rows.length,
      filtered: query.isFiltered,
    }),
    refreshing: isRefreshing({ loading: fleet.isFetching, itemCount: rows.length }),
  };
  const usage = capacity.data;
  const capacityHot =
    usage != null &&
    usage.ceiling_bytes > 0 &&
    usage.used_bytes / usage.ceiling_bytes >= 0.8;

  const tabs = TABS.map((item) => ({
    value: item.value,
    label: t(item.labelKey),
    panel:
      item.value === "datasets" ? (
        <DatasetUsagePage embedded />
      ) : (
        <Overview
          t={t}
          query={query}
          rows={rows}
          fleet={fleet.data}
          presentation={presentation}
          reload={() => void fleet.refetch()}
          page={query.page}
          setPage={query.setPage}
          total={fleet.data?.total ?? 0}
          hadFailures={hadFailures}
          healthWindow={healthWindow}
          capacityHot={capacityHot}
          onDatasets={() => query.setFilter("tab", "datasets")}
          onPillar={(value) => query.setFilter("pillar", value)}
          pillar={pillar}
        />
      ),
  }));

  return (
    <PageTabs
      tabs={tabs}
      value={tab}
      onChange={(value) => query.setFilter("tab", value)}
    >
      {({ list, panels }) => (
        <PageChrome
          title={t("channelMonitoring.title")}
          description={t("channelMonitoring.description")}
          fill={false}
          tabs={list}
          actions={
            <HeaderActions
              standard={
                <HeaderAction>
                  <Button variant="default" size="sm" onClick={() => void fleet.refetch()}>
                    {t("channelMonitoring.refresh")}
                  </Button>
                </HeaderAction>
              }
            />
          }
        >
          {panels}
        </PageChrome>
      )}
    </PageTabs>
  );
}

function Overview({
  t,
  query,
  rows,
  fleet,
  presentation,
  reload,
  page,
  setPage,
  total,
  hadFailures,
  healthWindow,
  capacityHot,
  onDatasets,
  onPillar,
  pillar,
}: {
  t: (key: string, options?: Record<string, unknown>) => string;
  query: ReturnType<typeof useListQuery>;
  rows: MonitoringRow[];
  fleet: Awaited<ReturnType<typeof fetchChannelFleetMonitoring>> | undefined;
  presentation: { state: ReturnType<typeof listStateOf>; refreshing: boolean };
  reload: () => void;
  page: number;
  setPage: (page: number) => void;
  total: number;
  hadFailures: boolean;
  healthWindow: MonitoringWindow;
  capacityHot: boolean;
  onDatasets: () => void;
  onPillar: (value: string) => void;
  pillar: string;
}) {
  const counts = fleet?.pillars;
  return (
    <Stack gap="md">
      {fleet ? <StatStrip standalone items={fleetStats(fleet, t)} /> : null}
      <Group gap="xs">
        <Button
          size="compact-sm"
          variant={pillar === "all" ? "light" : "subtle"}
          onClick={() => onPillar("all")}
        >
          {t("channelMonitoring.pillars.all")}
        </Button>
        {(["runs", "cadence", "checkpoint", "admission"] as const).map((name) => {
          const count = counts?.[name] ?? 0;
          return (
            <Button
              key={name}
              size="compact-sm"
              variant={pillar === name ? "light" : "subtle"}
              color={count > 0 ? "red" : "gray"}
              onClick={() => onPillar(name)}
            >
              {pillarLabel(name, t)} ({count})
            </Button>
          );
        })}
        {capacityHot ? (
          <Button size="compact-sm" variant="light" color="yellow" onClick={onDatasets}>
            {t("channelMonitoring.capacityWarn")}
          </Button>
        ) : null}
      </Group>
      <ListToolbar
        query={query}
        searchPlaceholder={t("channelMonitoring.columns.channel")}
        filters={[
          {
            key: "status",
            label: t("channelMonitoring.columns.diagnosis"),
            options: ["all", "unhealthy", "attention", "healthy", "unknown"].map((value) => ({
              value,
              label: value === "all" ? t("channelMonitoring.pillars.all") : statusLabel(value as MonitoringRow["overall_status"], t),
            })),
          },
          {
            key: "query_filter",
            label: t("channelMonitoring.query.title"),
            options: [
              { value: "all", label: t("channelMonitoring.pillars.all") },
              { value: "slow", label: t("channelMonitoring.query.slow") },
              { value: "spill", label: t("channelMonitoring.query.spilled") },
            ],
          },
          {
            key: "query_sort",
            label: t("channelMonitoring.query.sort"),
            options: [
              { value: "health", label: t("channelMonitoring.query.health") },
              { value: "duration", label: t("channelMonitoring.query.duration") },
              { value: "spill", label: t("channelMonitoring.query.written") },
            ],
          },
        ]}
        extra={
          <Checkbox
            label={t("channelMonitoring.hadFailures")}
            checked={hadFailures}
            onChange={(event) =>
              query.setFilter("had_failures", event.currentTarget.checked ? "1" : "0")
            }
          />
        }
      />
      {fleet && <QueryScope since={fleet.query_since} />}
      <ListTable
        embedded
        columnCount={7}
        list={{
          presentation,
          reload,
          page,
          setPage,
          pageSize: 50,
          total,
        }}
        head={
          <Table.Tr>
            <Table.Th>{t("channelMonitoring.columns.channel")}</Table.Th>
            <Table.Th>{t("channelMonitoring.columns.diagnosis")}</Table.Th>
            <Table.Th>{t("channelMonitoring.columns.rhythm")}</Table.Th>
            <Table.Th>{t("channelMonitoring.columns.window")}</Table.Th>
            <Table.Th>{t("channelMonitoring.writes.ratio")}</Table.Th>
            <Table.Th>{t("channelMonitoring.query.title")}</Table.Th>
            <Table.Th />
          </Table.Tr>
        }
      >
        {rows.map((row) => (
          <Table.Tr key={row.channel_id}>
            <Table.Td>
              <ConsoleLink href={channelMonitoringRoutes.show(row.channel_id)}>
                {row.name}
              </ConsoleLink>
              <Text size="xs" c="dimmed">
                {row.trigger_type ?? t("channelMonitoring.status.unknown")}
              </Text>
            </Table.Td>
            <Table.Td>{diagnosisText(row, t)}</Table.Td>
            <Table.Td>{rhythm(row, t)}</Table.Td>
            <Table.Td>
              <div>{formatRate(row.success_rate)}</div>
              <Text size="xs" c="dimmed">
                {formatDuration(row.p95_ms)}
                {row.retried > 0
                  ? ` · ${t("channelMonitoring.retried", { count: row.retried })}`
                  : ""}
              </Text>
            </Table.Td>
            <Table.Td>
              {formatRate(row.write_quality.update_ratio)}
              {row.write_quality.matched > 0 ? (
                <Text size="xs" c="dimmed">
                  {t("channelMonitoring.writes.streakCount", { count: row.write_quality.full_update_streak })}
                </Text>
              ) : null}
            </Table.Td>
            <Table.Td><QueryCell metrics={row.query_performance} /></Table.Td>
            <Table.Td>
              <RowActions
                recordName={row.name}
                verbs={[
                  {
                    key: "evidence",
                    label: row.primary_evidence_href
                      ? t(
                          row.primary_pillar === "admission"
                            ? "channelMonitoring.openRejections"
                            : "channelMonitoring.openFailedRun",
                        )
                      : t("channelMonitoring.openChannel"),
                    safety: "immediate",
                    onClick: () => {
                      window.location.assign(
                        row.primary_evidence_href ??
                          channelMonitoringRoutes.record(row.channel_id),
                      );
                    },
                  },
                  {
                    key: "canvas",
                    label: t("channelMonitoring.openCanvas"),
                    safety: "immediate",
                    onClick: () => {
                      window.location.assign(channelMonitoringRoutes.record(row.channel_id));
                    },
                  },
                ]}
              />
            </Table.Td>
          </Table.Tr>
        ))}
      </ListTable>
      <Paper withBorder p="md">
        <SectionHeader
          order={2}
          title={t("channelMonitoring.pulse")}
          actions={
            <SegmentedControl
              size="xs"
              value={healthWindow}
              onChange={(value) => query.setFilter("window", value)}
              data={[
                { value: "24h", label: t("channelMonitoring.window.24h") },
                { value: "7d", label: t("channelMonitoring.window.7d") },
                { value: "30d", label: t("channelMonitoring.window.30d") },
              ]}
            />
          }
        />
        {fleet ? (
          <Group align="stretch" grow>
            <TrendChart series={fleetTrend(fleet, t)} />
            <MeterList
              items={[
                {
                  id: "runs",
                  label: t("channelMonitoring.rootRuns"),
                  valueLabel: String(fleet.totals.succeeded + fleet.totals.failed),
                  ratio: fleet.totals.succeeded + fleet.totals.failed > 0 ? 1 : 0,
                },
                {
                  id: "rows",
                  label: t("channelMonitoring.rowsWritten"),
                  valueLabel: String(fleet.totals.rows_written),
                  ratio: fleet.totals.rows_written > 0 ? 1 : 0,
                },
              ]}
            />
          </Group>
        ) : null}
      </Paper>
    </Stack>
  );
}
