"use client";

import {
  Alert,
  Badge,
  Button,
  Code,
  Group,
  NativeSelect,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Tooltip,
} from "@mantine/core";
import { usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ListTable } from "@/components/display/ListTable";
import { toneMantineColor } from "@/components/display/statusTone";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { StatStrip } from "@/components/observation";
import { entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { useListQuery } from "@/hooks/useListQuery";
import { isSessionExpiredError } from "@/lib/api";

import { AccessLogsPanel } from "./AccessLogsPanel";
import { fetchFleetMonitoring, fetchMcpMonitoring } from "./api";
import {
  formatDurationMs,
  outcomeClassColor,
  outcomeClassLabelKey,
  PILLAR_ORDER,
  pillarColor,
  pillarLabelKey,
  pillarStatusLabelKey,
} from "./pillarPresentation";
import type {
  FleetMonitoringResponse,
  McpMonitoringResponse,
  MonitoringWindow,
  PillarName,
  PillarStatus,
} from "./types";

const PAGE_LIMIT = 25;

export function EntityMonitoringPage() {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const { data: permissions } = usePermissions<string[]>({});
  const canAccessManage =
    Array.isArray(permissions) &&
    (permissions.includes("entity:access_manage") || permissions.includes("*"));

  const listQuery = useListQuery({
    search: false,
    filters: [
      {
        key: "tab",
        type: "select",
        defaultValue: "overview",
        accept: ["overview", "mcp", "logs"],
      },
      {
        key: "window",
        type: "select",
        defaultValue: "1h",
        accept: ["1h", "24h", "7d"],
      },
      {
        key: "pillar",
        type: "select",
        defaultValue: "",
        accept: ["", ...PILLAR_ORDER],
      },
      {
        key: "status",
        type: "select",
        defaultValue: "",
        accept: ["", "healthy", "attention", "unhealthy", "unknown"],
      },
    ],
  });

  const activeTab = listQuery.select("tab") || "overview";
  const windowSpan = (listQuery.select("window") || "1h") as MonitoringWindow;
  const pillarFilter = (listQuery.select("pillar") || "") as PillarName | "";
  const statusFilter = (listQuery.select("status") || "") as PillarStatus | "";

  const [fleet, setFleet] = useState<FleetMonitoringResponse | null>(null);
  const [mcp, setMcp] = useState<McpMonitoringResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const offset = (listQuery.page - 1) * PAGE_LIMIT;

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      if (activeTab === "mcp") {
        const res = await fetchMcpMonitoring(windowSpan);
        setMcp(res);
      } else if (activeTab === "overview") {
        const res = await fetchFleetMonitoring({
          window: windowSpan,
          pillar: pillarFilter || undefined,
          status: statusFilter || undefined,
          limit: PAGE_LIMIT,
          offset,
        });
        setFleet(res);
      }
    } catch (error) {
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(tRef.current, error);
      }
    } finally {
      setLoading(false);
    }
  }, [activeTab, windowSpan, pillarFilter, statusFilter, offset]);

  useEffect(() => {
    if (activeTab !== "logs") {
      void refresh();
    } else {
      setLoading(false);
    }
  }, [activeTab, refresh]);

  const effectiveTab = activeTab === "logs" && !canAccessManage ? "overview" : activeTab;

  return (
    <PageChrome
      title={t("entityMonitoring.title")}
      description={t("entityMonitoring.subtitle")}
      actions={
        <HeaderActions
          standard={
            <Group gap="xs">
              <NativeSelect
                aria-label={t("entityMonitoring.window.label")}
                value={windowSpan}
                onChange={(e) =>
                  listQuery.setFilter("window", e.currentTarget.value as MonitoringWindow)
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
      <Tabs
        value={effectiveTab}
        onChange={(val) => listQuery.setFilter("tab", val || "overview")}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="overview">{t("entityMonitoring.tab.overview")}</Tabs.Tab>
          <Tabs.Tab value="mcp">{t("entityMonitoring.tab.mcp")}</Tabs.Tab>
          {canAccessManage ? (
            <Tabs.Tab value="logs">{t("entityMonitoring.tab.logs")}</Tabs.Tab>
          ) : null}
        </Tabs.List>

        <Tabs.Panel value="overview">
          <Stack gap="md">
            {fleet ? (
              <>
                <Paper withBorder p="md" radius="sm">
                  <StatStrip
                    items={[
                      {
                        id: "healthy",
                        label: t("entityMonitoring.status.healthy"),
                        value: fleet.healthy_count,
                        tone: "neutral",
                      },
                      {
                        id: "attention",
                        label: t("entityMonitoring.status.attention"),
                        value: fleet.attention_count,
                        tone: fleet.attention_count > 0 ? "warning" : "neutral",
                      },
                      {
                        id: "unhealthy",
                        label: t("entityMonitoring.status.unhealthy"),
                        value: fleet.unhealthy_count,
                        tone: fleet.unhealthy_count > 0 ? "danger" : "neutral",
                      },
                      {
                        id: "unknown",
                        label: t("entityMonitoring.status.unknown"),
                        value: fleet.unknown_count,
                        tone: "neutral",
                      },
                      {
                        id: "slo",
                        label: t("entityMonitoring.metric.slo"),
                        value:
                          fleet.slo_attainment != null
                            ? `${(fleet.slo_attainment * 100).toFixed(1)}%`
                            : "—",
                      },
                      {
                        id: "p95",
                        label: t("entityMonitoring.metric.p95"),
                        value: formatDurationMs(fleet.p95_duration_ms),
                      },
                    ]}
                  />
                </Paper>

                <SimpleGrid cols={{ base: 2, sm: 3, md: 6 }} spacing="sm">
                  {fleet.pillar_summary.map((ps) => {
                    const selected = pillarFilter === ps.pillar;
                    const issueCount =
                      ps.unhealthy_count + ps.attention_count + ps.unknown_count;
                    return (
                      <Paper
                        key={ps.pillar}
                        withBorder
                        p="sm"
                        radius="sm"
                        style={{
                          cursor: "pointer",
                          borderColor: selected
                            ? "var(--mantine-color-blue-filled)"
                            : undefined,
                        }}
                        onClick={() =>
                          listQuery.setFilter("pillar", selected ? "" : ps.pillar)
                        }
                      >
                        <Text size="xs" fw={600}>
                          {t(pillarLabelKey(ps.pillar))}
                        </Text>
                        <Group gap="xs" mt={4}>
                          <Badge
                            size="xs"
                            variant="light"
                            color={
                              ps.unhealthy_count > 0
                                ? pillarColor("unhealthy")
                                : ps.attention_count > 0
                                  ? pillarColor("attention")
                                  : ps.unknown_count > 0
                                    ? pillarColor("unknown")
                                    : pillarColor("healthy")
                            }
                          >
                            {issueCount} {t("entityMonitoring.metric.issues")}
                          </Badge>
                        </Group>
                      </Paper>
                    );
                  })}
                </SimpleGrid>

                <Paper withBorder p="md" radius="sm">
                  <Group justify="space-between" mb="sm">
                    <SectionHeader order={2} title={t("entityMonitoring.section.entities")} />
                    <Group gap="xs">
                      <NativeSelect
                        aria-label={t("entityMonitoring.filter.pillar")}
                        value={pillarFilter}
                        onChange={(e) => listQuery.setFilter("pillar", e.currentTarget.value)}
                        data={[
                          { value: "", label: t("entityMonitoring.filter.allPillars") },
                          ...PILLAR_ORDER.map((p) => ({
                            value: p,
                            label: t(pillarLabelKey(p)),
                          })),
                        ]}
                      />
                      <NativeSelect
                        aria-label={t("entityMonitoring.filter.status")}
                        value={statusFilter}
                        onChange={(e) => listQuery.setFilter("status", e.currentTarget.value)}
                        data={[
                          { value: "", label: t("entityMonitoring.filter.allStatuses") },
                          { value: "unhealthy", label: t("entityMonitoring.status.unhealthy") },
                          { value: "attention", label: t("entityMonitoring.status.attention") },
                          { value: "healthy", label: t("entityMonitoring.status.healthy") },
                          { value: "unknown", label: t("entityMonitoring.status.unknown") },
                        ]}
                      />
                    </Group>
                  </Group>

                  <ListTable
                    embedded
                    columnCount={7}
                    emptyMessage={t("entityMonitoring.entities.empty")}
                    list={{
                      presentation: {
                        state:
                          loading && fleet.items.length === 0
                            ? "loading"
                            : fleet.items.length === 0
                              ? "empty"
                              : "ready",
                        refreshing: loading && fleet.items.length > 0,
                      },
                      reload: refresh,
                      page: listQuery.page,
                      setPage: listQuery.setPage,
                      pageSize: PAGE_LIMIT,
                      total: fleet.total,
                    }}
                    head={
                      <Table.Tr>
                        <Table.Th>{t("entityMonitoring.col.entity")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.status")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.pillars")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.requests")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.serviceErrors")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.callerRejects")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.p95")}</Table.Th>
                      </Table.Tr>
                    }
                  >
                    {fleet.items.map((item) => (
                      <Table.Tr key={item.entity_id}>
                        <Table.Td>
                          <ConsoleLink href={entityMonitoringRoutes.show(item.entity_id)}>
                            {item.name}
                          </ConsoleLink>
                        </Table.Td>
                        <Table.Td>
                          <Badge
                            variant="light"
                            tt="none"
                            color={pillarColor(item.overall_status)}
                          >
                            {t(pillarStatusLabelKey(item.overall_status))}
                          </Badge>
                        </Table.Td>
                        <Table.Td>
                          <Group gap={4}>
                            {PILLAR_ORDER.map((p) => {
                              const r = item.pillars[p];
                              return (
                                <Tooltip
                                  key={p}
                                  label={`${t(pillarLabelKey(p))}: ${t(pillarStatusLabelKey(r.status))}${r.reason_code ? ` (${r.reason_code})` : ""}`}
                                >
                                  <Badge
                                    size="xs"
                                    variant="dot"
                                    color={pillarColor(r.status)}
                                  >
                                    {t(pillarLabelKey(p))}
                                  </Badge>
                                </Tooltip>
                              );
                            })}
                          </Group>
                        </Table.Td>
                        <Table.Td>{item.request_count}</Table.Td>
                        <Table.Td>{item.service_errors}</Table.Td>
                        <Table.Td>{item.caller_rejects}</Table.Td>
                        <Table.Td>{formatDurationMs(item.p95_duration_ms)}</Table.Td>
                      </Table.Tr>
                    ))}
                  </ListTable>
                </Paper>

                {fleet.consumers.length > 0 ? (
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
                        {fleet.consumers.map((c) => (
                          <Table.Tr key={c.actor_key}>
                            <Table.Td>
                              {c.user_label ?? c.user_id ?? "—"}
                              {c.pat_id ? ` (${c.pat_id})` : ""}
                            </Table.Td>
                            <Table.Td>{c.calls}</Table.Td>
                            <Table.Td>{c.errors}</Table.Td>
                            <Table.Td>{c.rows_read}</Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Paper>
                ) : null}
              </>
            ) : null}
          </Stack>
        </Tabs.Panel>

        <Tabs.Panel value="mcp">
          <Stack gap="md">
            {mcp ? (
              <>
                {mcp.inconsistent ? (
                  <Alert color={toneMantineColor("warning")} title={t("entityMonitoring.mcp.inconsistentTitle")}>
                    {t("entityMonitoring.mcp.inconsistentDesc")} ({mcp.probe_target ?? "—"})
                  </Alert>
                ) : null}

                <Paper withBorder p="md" radius="sm">
                  <SectionHeader order={2} title={t("entityMonitoring.mcp.endpoint")} />
                  <StatStrip
                    items={[
                      {
                        id: "probe",
                        label: t("entityMonitoring.mcp.probeStatus"),
                        value: mcp.probe_status,
                        tone: mcp.probe_status === "unreachable" ? "danger" : "neutral",
                      },
                      {
                        id: "promUp",
                        label: t("entityMonitoring.mcp.promUp"),
                        value:
                          mcp.prom_up === true
                            ? "UP"
                            : mcp.prom_up === false
                              ? "DOWN"
                              : "—",
                        tone: mcp.prom_up === false ? "danger" : "neutral",
                      },
                      {
                        id: "calls",
                        label: t("entityMonitoring.col.calls"),
                        value: mcp.total_calls,
                      },
                      {
                        id: "p95",
                        label: t("entityMonitoring.col.p95"),
                        value: formatDurationMs(mcp.p95_ms),
                      },
                    ]}
                  />
                  <StatStrip
                    items={[
                      {
                        id: "serviceErrors",
                        label: t("entityMonitoring.col.serviceErrors"),
                        value: mcp.service_errors,
                        tone: mcp.service_errors > 0 ? "danger" : "neutral",
                      },
                      {
                        id: "callerRejects",
                        label: t("entityMonitoring.col.callerRejects"),
                        value: mcp.caller_rejects,
                        tone: mcp.caller_rejects > 0 ? "warning" : "neutral",
                      },
                    ]}
                  />
                </Paper>

                <Paper withBorder p="md" radius="sm">
                  <SectionHeader order={2} title={t("entityMonitoring.mcp.tools")} />
                  <Table mt="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>{t("entityMonitoring.mcp.col.tool")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.serviceErrors")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.callerRejects")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.serviceErrorRate")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.col.p95")}</Table.Th>
                        <Table.Th>{t("entityMonitoring.mcp.col.topCodes")}</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {mcp.tools.map((tool) => (
                        <Table.Tr key={tool.tool}>
                          <Table.Td>
                            <Code>{tool.tool}</Code>
                          </Table.Td>
                          <Table.Td>{tool.calls}</Table.Td>
                          <Table.Td>{tool.service_errors}</Table.Td>
                          <Table.Td>{tool.caller_rejects}</Table.Td>
                          <Table.Td>{(tool.service_error_rate * 100).toFixed(1)}%</Table.Td>
                          <Table.Td>{formatDurationMs(tool.p95_ms)}</Table.Td>
                          <Table.Td>
                            <Group gap={4}>
                              {tool.top_codes.map((c) => (
                                <Badge
                                  key={c.code}
                                  size="xs"
                                  variant="light"
                                  color={outcomeClassColor(c.classification)}
                                  tt="none"
                                >
                                  {c.code} ({c.count}) · {t(outcomeClassLabelKey(c.classification))}
                                </Badge>
                              ))}
                            </Group>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Paper>

                {mcp.rejections.length > 0 ? (
                  <Paper withBorder p="md" radius="sm">
                    <SectionHeader order={2} title={t("entityMonitoring.mcp.rejections")} />
                    <Group gap="xs" mt="sm" wrap="wrap">
                      {mcp.rejections.map((r) => (
                        <Badge
                          key={r.code}
                          variant="light"
                          color={outcomeClassColor(r.classification)}
                          tt="none"
                        >
                          {r.code} ({r.count}) · {t(outcomeClassLabelKey(r.classification))}
                        </Badge>
                      ))}
                    </Group>
                  </Paper>
                ) : null}

                {mcp.clients.length > 0 ? (
                  <Paper withBorder p="md" radius="sm">
                    <SectionHeader order={2} title={t("entityMonitoring.mcp.clients")} />
                    <Table mt="sm">
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>{t("entityMonitoring.col.consumer")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.mcp.col.credentialKind")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.errors")}</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {mcp.clients.map((c) => (
                          <Table.Tr key={c.actor_key}>
                            <Table.Td>
                              {c.user_label ?? c.user_id ?? "—"}
                              {c.pat_id ? ` (${c.pat_id})` : ""}
                            </Table.Td>
                            <Table.Td>{c.credential_kind ?? "—"}</Table.Td>
                            <Table.Td>{c.calls}</Table.Td>
                            <Table.Td>{c.errors}</Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Paper>
                ) : null}

                {mcp.sql_digests.length > 0 ? (
                  <Paper withBorder p="md" radius="sm">
                    <SectionHeader order={2} title={t("entityMonitoring.mcp.sqlProfile")} />
                    <Table mt="sm">
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>SQL</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.errors")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.mcp.col.avgMs")}</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {mcp.sql_digests.map((d) => (
                          <Table.Tr key={d.sql_sha256}>
                            <Table.Td>
                              <Code>{d.statement_summary ?? d.sql_sha256.slice(0, 12)}</Code>
                            </Table.Td>
                            <Table.Td>{d.calls}</Table.Td>
                            <Table.Td>{d.errors}</Table.Td>
                            <Table.Td>{formatDurationMs(d.avg_duration_ms)}</Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Paper>
                ) : null}

                {mcp.entities.length > 0 ? (
                  <Paper withBorder p="md" radius="sm">
                    <SectionHeader order={2} title={t("entityMonitoring.mcp.entities")} />
                    <Table mt="sm">
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>{t("entityMonitoring.col.entity")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.calls")}</Table.Th>
                          <Table.Th>{t("entityMonitoring.col.errors")}</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {mcp.entities.map((e) => (
                          <Table.Tr key={e.entity_id}>
                            <Table.Td>
                              <ConsoleLink href={entityMonitoringRoutes.show(e.entity_id)}>
                                {e.name}
                              </ConsoleLink>
                            </Table.Td>
                            <Table.Td>{e.calls}</Table.Td>
                            <Table.Td>{e.errors}</Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Paper>
                ) : null}
              </>
            ) : null}
          </Stack>
        </Tabs.Panel>

        {canAccessManage ? (
          <Tabs.Panel value="logs">
            <AccessLogsPanel />
          </Tabs.Panel>
        ) : null}
      </Tabs>
    </PageChrome>
  );
}
