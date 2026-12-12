"use client";

import {
  Badge,
  Button,
  Group,
  NativeSelect,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
} from "@mantine/core";
import { usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { StatStrip, TrendChart } from "@/components/observation";
import { channelMonitoringRoutes, entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { isSessionExpiredError } from "@/lib/api";

import { AccessLogsPanel } from "./AccessLogsPanel";
import { fetchEntityMonitoring } from "./api";
import {
  formatDurationMs,
  outcomeClassColor,
  outcomeClassLabelKey,
  PILLAR_ORDER,
  pillarColor,
  pillarLabelKey,
  pillarStatusLabelKey,
} from "./pillarPresentation";
import type { EntityMonitoringResponse, MonitoringWindow } from "./types";

function accessLogsHref(entityId: string, outcome?: string | null): string {
  const params = new URLSearchParams();
  params.set("tab", "logs");
  params.set("entity_id", entityId);
  if (outcome) params.set("outcome", outcome);
  return `${entityMonitoringRoutes.list}?${params.toString()}`;
}

type Props = {
  entityId: string;
};

export function EntityMonitoringDetailPage({ entityId }: Props) {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const { data: permissions } = usePermissions<string[]>({});
  const canAccessManage =
    Array.isArray(permissions) &&
    (permissions.includes("entity:access_manage") || permissions.includes("*"));

  const [windowSpan, setWindowSpan] = useState<MonitoringWindow>("1h");
  const [data, setData] = useState<EntityMonitoringResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchEntityMonitoring(entityId, windowSpan);
      setData(res);
    } catch (error) {
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(tRef.current, error);
      }
    } finally {
      setLoading(false);
    }
  }, [entityId, windowSpan]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const maxCalls = data
    ? Math.max(1, ...data.series.map((p) => p.calls))
    : 1;

  return (
    <PageChrome
      title={data ? data.name : t("entityMonitoring.title")}
      description={data ? data.table_name : undefined}
      actions={
        <HeaderActions
          standard={
            <Group gap="xs">
              <ConsoleLink href={entityMonitoringRoutes.record(entityId)}>
                {t("entityMonitoring.detail.openEntity")}
              </ConsoleLink>
              <NativeSelect
                aria-label={t("entityMonitoring.window.label")}
                value={windowSpan}
                onChange={(e) =>
                  setWindowSpan(e.currentTarget.value as MonitoringWindow)
                }
                data={[
                  { value: "1h", label: t("entityMonitoring.window.1h") },
                  { value: "24h", label: t("entityMonitoring.window.24h") },
                  { value: "7d", label: t("entityMonitoring.window.7d") },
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
      {data ? (
        <Tabs defaultValue="overview">
          <Tabs.List mb="md">
            <Tabs.Tab value="overview">{t("entityMonitoring.tab.overview")}</Tabs.Tab>
            <Tabs.Tab value="service">{t("entityMonitoring.pillar.service")}</Tabs.Tab>
            <Tabs.Tab value="freshness_volume">
              {t("entityMonitoring.detail.tab.freshnessVolume")}
            </Tabs.Tab>
            <Tabs.Tab value="structure_quality">
              {t("entityMonitoring.detail.tab.structureQuality")}
            </Tabs.Tab>
            <Tabs.Tab value="lineage">{t("entityMonitoring.pillar.lineage")}</Tabs.Tab>
            {canAccessManage ? (
              <Tabs.Tab value="logs">{t("entityMonitoring.tab.logs")}</Tabs.Tab>
            ) : null}
          </Tabs.List>

          <Tabs.Panel value="overview">
            <Stack gap="md">
              <Paper withBorder p="md" radius="sm">
                <StatStrip
                  items={[
                    {
                      id: "status",
                      label: t("entityMonitoring.col.status"),
                      value: t(pillarStatusLabelKey(data.overall_status)),
                    },
                    {
                      id: "requests",
                      label: t("entityMonitoring.col.requests"),
                      value: data.request_count,
                    },
                    {
                      id: "serviceErrors",
                      label: t("entityMonitoring.col.serviceErrors"),
                      value: data.service_errors,
                      tone: data.service_errors > 0 ? "danger" : "neutral",
                    },
                    {
                      id: "callerRejects",
                      label: t("entityMonitoring.col.callerRejects"),
                      value: data.caller_rejects,
                      tone: data.caller_rejects > 0 ? "warning" : "neutral",
                    },
                  ]}
                />
                <Text size="sm" mt="sm">
                  {t("entityMonitoring.col.p95")}: {formatDurationMs(data.p95_duration_ms)}
                </Text>
              </Paper>

              <SimpleGrid cols={{ base: 1, sm: 2, md: 3 }} spacing="sm">
                {PILLAR_ORDER.map((p) => {
                  const r = data.pillars[p];
                  return (
                    <Paper key={p} withBorder p="md" radius="sm">
                      <Group justify="space-between">
                        <Text fw={600}>{t(pillarLabelKey(p))}</Text>
                        <Badge variant="light" tt="none" color={pillarColor(r.status)}>
                          {t(pillarStatusLabelKey(r.status))}
                        </Badge>
                      </Group>
                      <Text size="sm" mt="xs">
                        SLI: {r.sli_value != null ? `${r.sli_value} ${r.sli_unit ?? ""}` : "—"}
                      </Text>
                      {p === "service" ? (
                        <Text size="xs" c="dimmed" mt={4}>
                          {t("entityMonitoring.col.serviceErrors")}:{" "}
                          {String(r.detail.service_errors ?? 0)} / {String(r.detail.calls ?? 0)}
                          {" · "}
                          {t("entityMonitoring.col.callerRejects")}:{" "}
                          {String(r.detail.caller_rejects ?? 0)}
                        </Text>
                      ) : null}
                      {r.reason_code ? (
                        <Text size="xs" c="dimmed" mt={4}>
                          {r.reason_code}
                        </Text>
                      ) : null}
                      {canAccessManage &&
                      r.evidence?.kind === "access_logs" &&
                      r.evidence.entity_id ? (
                        <Text size="xs" mt={4}>
                          <ConsoleLink
                            href={accessLogsHref(r.evidence.entity_id, r.evidence.outcome)}
                          >
                            {t("entityMonitoring.evidence.accessLogs")}
                          </ConsoleLink>
                        </Text>
                      ) : null}
                    </Paper>
                  );
                })}
              </SimpleGrid>
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="service">
            <Stack gap="md">
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.detail.bySurface")} />
                <Table mt="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>{t("entityMonitoring.detail.surface")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.col.serviceErrors")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.col.callerRejects")}</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.by_surface.map((s) => (
                      <Table.Tr key={s.surface}>
                        <Table.Td>{s.surface}</Table.Td>
                        <Table.Td>{s.calls}</Table.Td>
                        <Table.Td>{s.service_errors}</Table.Td>
                        <Table.Td>{s.caller_rejects}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
                {data.series.length > 0 ? (
                  <TrendChart
                    dividedTop
                    yMax={maxCalls}
                    series={[
                      {
                        id: "calls",
                        label: t("entityMonitoring.col.calls"),
                        tone: "primary",
                        points: data.series.map((pt) => ({ ts: pt.ts, value: pt.calls })),
                      },
                      {
                        id: "errors",
                        label: t("entityMonitoring.col.errors"),
                        tone: "info",
                        points: data.series.map((pt) => ({ ts: pt.ts, value: pt.errors })),
                      },
                    ]}
                  />
                ) : null}
              </Paper>

              {data.top_codes.length > 0 ? (
                <Paper withBorder p="md" radius="sm">
                  <SectionHeader order={2} title={t("entityMonitoring.mcp.col.topCodes")} />
                  <Group gap="xs" mt="sm">
                    {data.top_codes.map((c) => (
                      <Badge
                        key={c.code}
                        variant="light"
                        color={outcomeClassColor(c.classification)}
                        tt="none"
                      >
                        {c.code} ({c.count}) · {t(outcomeClassLabelKey(c.classification))}
                      </Badge>
                    ))}
                  </Group>
                </Paper>
              ) : null}
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="freshness_volume">
            <Stack gap="md">
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.pillar.freshness")} />
                <Text size="sm" mt="xs">
                  last_write_at:{" "}
                  {String(data.pillars.freshness.detail.last_write_at ?? "—")} / expected:{" "}
                  {String(data.pillars.freshness.detail.expected_cadence_seconds ?? "—")} s
                </Text>
              </Paper>
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.pillar.volume")} />
                <Table mt="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>{t("entityMonitoring.detail.day")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.detail.rowEstimate")}</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.volume_history.map((v) => (
                      <Table.Tr key={v.day}>
                        <Table.Td>{v.day}</Table.Td>
                        <Table.Td>{v.row_estimate}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Paper>
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="structure_quality">
            <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.pillar.structure")} />
                <Text size="sm" mt="xs">
                  lifecycle: {String(data.pillars.structure.detail.lifecycle ?? "—")}
                </Text>
                <Text size="sm">
                  publish_status: {String(data.pillars.structure.detail.publish_status ?? "—")}
                </Text>
              </Paper>
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.pillar.quality")} />
                <Text size="sm" mt="xs">
                  writes: {String(data.pillars.quality.detail.writes ?? 0)} / failed:{" "}
                  {String(data.pillars.quality.detail.failed_writes ?? 0)}
                </Text>
              </Paper>
            </SimpleGrid>
          </Tabs.Panel>

          <Tabs.Panel value="lineage">
            <Stack gap="md">
              <Paper withBorder p="md" radius="sm">
                <SectionHeader order={2} title={t("entityMonitoring.pillar.lineage")} />
                <Table mt="sm">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>{t("entityMonitoring.detail.edgeKind")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.detail.target")}</Table.Th>
                      <Table.Th>{t("entityMonitoring.detail.cadence")}</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.lineage.map((edge) => (
                      <Table.Tr key={`${edge.kind}:${edge.target_id}`}>
                        <Table.Td>{edge.kind}</Table.Td>
                        <Table.Td>
                          {edge.inaccessible ? (
                            <Text size="xs" c="dimmed">
                              {edge.target_id}
                            </Text>
                          ) : edge.kind === "entity_ref" ? (
                            <ConsoleLink href={entityMonitoringRoutes.show(edge.target_id)}>
                              {edge.name ?? edge.target_id}
                            </ConsoleLink>
                          ) : (
                            <ConsoleLink href={channelMonitoringRoutes.record(edge.target_id)}>
                              {edge.name ?? edge.target_id}
                            </ConsoleLink>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {edge.schedule_interval_seconds != null
                            ? `${edge.schedule_interval_seconds} s`
                            : "—"}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Paper>

              {data.index_advice && data.index_advice.length > 0 ? (
                <Paper withBorder p="md" radius="sm">
                  <SectionHeader order={2} title={t("entityMonitoring.section.indexAdvice")} />
                  <Table mt="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>{t("entityMonitoring.col.field")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.operation")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.pattern")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.index_advice.map((item) => (
                        <Table.Tr key={`${item.field}-${item.op}`}>
                          <Table.Td>{item.field}</Table.Td>
                          <Table.Td>{item.op}</Table.Td>
                          <Table.Td>{item.pattern}</Table.Td>
                          <Table.Td>{item.calls}</Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Paper>
              ) : null}

              {data.consumers.length > 0 ? (
                <Paper withBorder p="md" radius="sm">
                  <SectionHeader order={2} title={t("entityMonitoring.section.consumers")} />
                  <Table mt="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>{t("entityMonitoring.col.consumer")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.errors")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.rowsRead")}</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.consumers.map((c) => (
                        <Table.Tr key={c.actor_key}>
                          <Table.Td>{c.user_label ?? c.user_id ?? "—"}</Table.Td>
                          <Table.Td>{c.calls}</Table.Td>
                          <Table.Td>{c.errors}</Table.Td>
                          <Table.Td>{c.rows_read}</Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Paper>
              ) : null}
            </Stack>
          </Tabs.Panel>

          {canAccessManage ? (
            <Tabs.Panel value="logs">
              <AccessLogsPanel fixedEntityId={entityId} />
            </Tabs.Panel>
          ) : null}
        </Tabs>
      ) : null}
    </PageChrome>
  );
}
