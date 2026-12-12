"use client";

import {
  Badge,
  Button,
  Code,
  Drawer,
  Group,
  NativeSelect,
  Paper,
  Stack,
  Table,
  Text,
  TextInput,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { ListTable } from "@/components/display/ListTable";
import { toneMantineColor } from "@/components/display/statusTone";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { StatStrip, TrendChart } from "@/components/observation";
import {
  listServiceEvents,
  readServiceEventDetail,
  readServiceHealth,
} from "@/features/platform/service-health/api";
import type {
  ProcessSummary,
  ServiceEventDetail,
  ServiceEventItem,
  ServiceHealthResponse,
  ServiceHealthWindow,
} from "@/features/platform/service-health/types";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { isSessionExpiredError } from "@/lib/api";

const PAGE_LIMIT = 25;

function processTone(proc: ProcessSummary): "neutral" | "warning" | "danger" {
  if (proc.up === false) return "danger";
  if ((proc.loop_lag_seconds ?? 0) >= 5) return "danger";
  if ((proc.error_rate ?? 0) >= 0.05) return "danger";
  if ((proc.p95_seconds ?? 0) >= 10) return "warning";
  return "neutral";
}

function formatRate(rate: number | null): string {
  if (rate == null) return "—";
  return `${(rate * 100).toFixed(1)}%`;
}

function formatP95(p95: number | null): string | undefined {
  if (p95 == null) return undefined;
  if (p95 < 1) return `p95 ${Math.round(p95 * 1000)}ms`;
  return `p95 ${p95.toFixed(1)}s`;
}

export function ServiceHealthPage() {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const showInstant = useShowInstant();
  const [windowSpan, setWindowSpan] = useState<ServiceHealthWindow>("1h");
  const [health, setHealth] = useState<ServiceHealthResponse | null>(null);
  const [events, setEvents] = useState<ServiceEventItem[]>([]);
  const [totalEvents, setTotalEvents] = useState(0);
  const [offset, setOffset] = useState(0);
  const [processFilter, setProcessFilter] = useState("");
  const [surfaceFilter, setSurfaceFilter] = useState("");
  const [codeFilter, setCodeFilter] = useState("");
  const [requestIdFilter, setRequestIdFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [detail, setDetail] = useState<ServiceEventDetail | null>(null);
  const [detailError, setDetailError] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [h, ev] = await Promise.all([
        readServiceHealth(windowSpan),
        listServiceEvents({
          process: processFilter || undefined,
          surface: surfaceFilter || undefined,
          code: codeFilter.trim() || undefined,
          request_id: requestIdFilter.trim() || undefined,
          limit: PAGE_LIMIT,
          offset,
        }),
      ]);
      setHealth(h);
      setEvents(ev.items);
      setTotalEvents(ev.total);
    } catch (error) {
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(tRef.current, error);
      }
    } finally {
      setLoading(false);
    }
  }, [windowSpan, processFilter, surfaceFilter, codeFilter, requestIdFilter, offset]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function openDetail(requestId: string) {
    setDetailOpen(true);
    setDetail(null);
    setDetailError(false);
    try {
      const res = await readServiceEventDetail(requestId);
      setDetail(res);
    } catch (error) {
      setDetailError(true);
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(t, error);
      }
    }
  }

  const processes = health?.processes ?? [];
  const apiTrend = health?.trends.find((tr) => tr.process === "api");
  const entityTrend = health?.trends.find((tr) => tr.process === "entity_mcp");
  const mcpTrend = health?.trends.find((tr) => tr.process === "mcp");
  const trendChart =
    apiTrend && entityTrend && mcpTrend && apiTrend.request_rate.length > 0
      ? { api: apiTrend, entity: entityTrend, mcp: mcpTrend }
      : null;
  const maxRps = trendChart
    ? Math.max(
        1,
        ...trendChart.api.request_rate.map((p) => p.v ?? 0),
        ...trendChart.entity.request_rate.map((p) => p.v ?? 0),
        ...trendChart.mcp.request_rate.map((p) => p.v ?? 0),
      )
    : 1;

  return (
    <PageChrome
      title={t("services.title")}
      description={t("services.subtitle")}
      actions={
        <HeaderActions
          navigation={
            <Button component={ConsoleLink} href="/console/services/metadata" size="sm" variant="default">
              {t("services.metadata.title")}
            </Button>
          }
          standard={
            <Group gap="xs">
              <NativeSelect
                aria-label={t("services.window.label")}
                value={windowSpan}
                onChange={(e) => setWindowSpan(e.currentTarget.value === "24h" ? "24h" : "1h")}
                data={[
                  { value: "1h", label: t("dashboard.edit.option.window1h") },
                  { value: "24h", label: t("dashboard.edit.option.window24h") },
                ]}
              />
              <HeaderAction>
                <Button onClick={() => void refresh()} loading={loading}>
                  {t("common.refresh")}
                </Button>
              </HeaderAction>
            </Group>
          }
        />
      }
    >
      <Stack gap="md">
        <Paper withBorder p="md" radius="sm">
          <SectionHeader order={2} title={t("services.section.processes")} />
          <StatStrip
            items={processes.map((proc) => ({
              id: proc.process,
              label: t(`services.process.${proc.process}`),
              value: proc.up === false ? "DOWN" : formatRate(proc.error_rate),
              unit: formatP95(proc.p95_seconds),
              tone: processTone(proc),
            }))}
          />
          {trendChart ? (
            <TrendChart
              dividedTop
              yMax={maxRps}
              series={[
                {
                  id: "api_rps",
                  label: t("services.process.api"),
                  tone: "info",
                  points: trendChart.api.request_rate.map((p) => ({
                    ts: p.ts,
                    value: p.v,
                  })),
                },
                {
                  id: "entity_mcp_rps",
                  label: t("services.process.entity_mcp"),
                  tone: "primary",
                  points: trendChart.entity.request_rate.map((p) => ({
                    ts: p.ts,
                    value: p.v,
                  })),
                },
                {
                  id: "mcp_rps",
                  label: t("services.process.mcp"),
                  tone: "info",
                  points: trendChart.mcp.request_rate.map((p) => ({
                    ts: p.ts,
                    value: p.v,
                  })),
                },
              ]}
            />
          ) : (
            <Text size="xs" c="dimmed" mt="sm">
              {t("services.prometheus.unavailable")}
            </Text>
          )}
        </Paper>

        {health?.capacity ? (
          <Paper withBorder p="md" radius="sm">
            <SectionHeader order={2} title={t("services.section.capacity")} />
            <StatStrip
              items={[
                {
                  id: "threads",
                  label: t("services.capacity.threads"),
                  value: String(health.capacity.threads),
                },
                {
                  id: "workers",
                  label: t("services.capacity.workers"),
                  value: `${health.capacity.api_workers}`,
                  unit: `derived ${health.capacity.derived_api_workers}`,
                },
                {
                  id: "fast",
                  label: t("services.capacity.fast"),
                  value: `${health.capacity.reader_occupied}/${health.capacity.fast_pool_size}`,
                  unit: `derived ${health.capacity.derived_fast_pool_size}`,
                },
                {
                  id: "slow",
                  label: t("services.capacity.slow"),
                  value: `${health.capacity.slow_occupied}/${health.capacity.slow_pool_size}`,
                },
              ]}
            />
            <StatStrip
              items={[
                {
                  id: "share",
                  label: t("services.capacity.share"),
                  value: String(health.capacity.share_limit),
                },
                {
                  id: "budget",
                  label: t("services.capacity.budget"),
                  value: `${health.capacity.request_budget_ms}ms`,
                  unit: health.capacity.lane_mode,
                },
                {
                  id: "target",
                  label: t("services.capacity.target"),
                  value: `${health.capacity.target_read_rps} rps`,
                  unit: `p95 ${health.capacity.target_p95_ms}ms / budget ${health.capacity.active_query_budget}`,
                },
                {
                  id: "checkout",
                  label: t("services.capacity.checkout"),
                  value:
                    health.capacity.checkout_wait_p95_ms == null
                      ? "—"
                      : `${Math.round(health.capacity.checkout_wait_p95_ms)}ms`,
                  unit: `PgBouncer ${health.capacity.pgbouncer_pool_size}`,
                },
              ]}
            />
            {health.capacity.rejects.length > 0 ? (
              <Group gap="xs" wrap="wrap" mt="sm">
                {health.capacity.rejects.map((item) => (
                  <Badge key={item.code} variant="light" tt="none">
                    {item.code} {item.count}
                  </Badge>
                ))}
              </Group>
            ) : null}
          </Paper>
        ) : null}

        {health && health.top_codes.length > 0 ? (
          <Paper withBorder p="md" radius="sm">
            <SectionHeader order={2} title={t("services.section.topErrors")} />
            <Group gap="xs" wrap="wrap">
              {health.top_codes.map((item) => (
                <Badge
                  key={item.code}
                  variant="light"
                  tt="none"
                  color={toneMantineColor("warning")}
                >
                  {item.code} ({item.count})
                </Badge>
              ))}
            </Group>
          </Paper>
        ) : null}

        <Paper withBorder p="md" radius="sm">
          <SectionHeader order={2} title={t("services.section.events")} />
          <Group gap="sm" mb="md" wrap="wrap">
            <NativeSelect
              aria-label={t("services.filter.process")}
              value={processFilter}
              onChange={(e) => {
                setOffset(0);
                setProcessFilter(e.currentTarget.value);
              }}
              data={[
                { value: "", label: t("services.filter.allProcesses") },
                { value: "api", label: t("services.process.api") },
                { value: "mcp", label: t("services.process.mcp") },
                { value: "entity_mcp", label: t("services.process.entity_mcp") },
              ]}
            />
            <NativeSelect
              aria-label={t("services.filter.surface")}
              value={surfaceFilter}
              onChange={(e) => {
                setOffset(0);
                setSurfaceFilter(e.currentTarget.value);
              }}
              data={[
                { value: "", label: t("services.filter.allSurfaces") },
                { value: "api", label: "api" },
                { value: "entity_mcp", label: "entity_mcp" },
                { value: "metadata_mcp", label: "metadata_mcp" },
              ]}
            />
            <TextInput
              placeholder={t("services.filter.code")}
              value={codeFilter}
              onChange={(e) => {
                setOffset(0);
                setCodeFilter(e.currentTarget.value);
              }}
            />
            <TextInput
              placeholder={t("services.filter.requestId")}
              value={requestIdFilter}
              onChange={(e) => {
                setOffset(0);
                setRequestIdFilter(e.currentTarget.value);
              }}
            />
          </Group>

          <ListTable
            embedded
            columnCount={6}
            emptyMessage={t("services.events.empty")}
            list={{
              presentation: {
                state: loading && events.length === 0 ? "loading" : events.length === 0 ? "empty" : "ready",
                refreshing: loading && events.length > 0,
              },
              reload: refresh,
              page: Math.floor(offset / PAGE_LIMIT) + 1,
              setPage: (p) => setOffset((p - 1) * PAGE_LIMIT),
              pageSize: PAGE_LIMIT,
              total: totalEvents,
            }}
            head={
              <Table.Tr>
                <Table.Th>{t("services.col.time")}</Table.Th>
                <Table.Th>{t("services.col.process")}</Table.Th>
                <Table.Th>{t("services.col.target")}</Table.Th>
                <Table.Th>{t("services.col.code")}</Table.Th>
                <Table.Th>{t("services.col.duration")}</Table.Th>
                <Table.Th>{t("services.col.requestId")}</Table.Th>
              </Table.Tr>
            }
          >
            {events.map((ev) => (
              <Table.Tr
                key={ev.id}
                style={{ cursor: "pointer" }}
                onClick={() => void openDetail(ev.request_id)}
              >
                <Table.Td>{showInstant(ev.created_at)}</Table.Td>
                <Table.Td>{ev.process}</Table.Td>
                <Table.Td>
                  <Code>{ev.route_or_tool}</Code>
                </Table.Td>
                <Table.Td>
                  <Badge
                    variant="light"
                    tt="none"
                    color={toneMantineColor((ev.status_code ?? 0) >= 500 ? "danger" : "warning")}
                  >
                    {ev.code}
                  </Badge>
                </Table.Td>
                <Table.Td>{ev.duration_ms} ms</Table.Td>
                <Table.Td>
                  <Code>{ev.request_id || "—"}</Code>
                </Table.Td>
              </Table.Tr>
            ))}
          </ListTable>
        </Paper>
      </Stack>

      <Drawer
        opened={detailOpen}
        onClose={() => setDetailOpen(false)}
        title={t("services.detail.title")}
        position="right"
        size="lg"
      >
        {detail ? (
          <Stack gap="md">
            <Text size="sm">
              {t("services.col.requestId")}: <Code>{detail.request_id}</Code>
            </Text>
            {detail.events.map((ev) => (
              <Paper key={ev.id} withBorder p="sm" radius="sm">
                <Stack gap="xs">
                  <Group justify="space-between">
                    <Badge
                      variant="light"
                      tt="none"
                      color={toneMantineColor((ev.status_code ?? 0) >= 500 ? "danger" : "warning")}
                    >
                      {ev.code}
                    </Badge>
                    <Text size="xs" c="dimmed">
                      {ev.duration_ms} ms
                    </Text>
                  </Group>
                  <Text size="sm">
                    {ev.process} / {ev.surface} — <Code>{ev.route_or_tool}</Code>
                  </Text>
                  {ev.user_id || ev.actor_token_id ? (
                    <Text size="xs" c="dimmed">
                      user={ev.user_id ?? "—"} token={ev.actor_token_id ?? "—"}
                    </Text>
                  ) : null}
                  {ev.message ? (
                    <Text size="xs">{ev.message}</Text>
                  ) : null}
                </Stack>
              </Paper>
            ))}

            {detail.entity_access_logs.length > 0 ? (
              <>
                <SectionHeader order={2} title={t("services.detail.accessLogs")} />
                {detail.entity_access_logs.map((log) => (
                  <Paper key={log.id} withBorder p="sm" radius="sm">
                    <Text size="xs">
                      entity={log.entity_id} verb={log.verb} outcome={log.outcome_code} duration=
                      {log.duration_ms ?? "—"}ms
                    </Text>
                  </Paper>
                ))}
              </>
            ) : null}
          </Stack>
        ) : detailError ? (
          <Text size="sm" c="dimmed">
            {t("services.detail.failed")}
          </Text>
        ) : (
          <Text size="sm" c="dimmed">
            {t("services.detail.loading")}
          </Text>
        )}
      </Drawer>
    </PageChrome>
  );
}
