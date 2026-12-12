"use client";

import {
  Badge,
  Button,
  Code,
  Group,
  NativeSelect,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text,
} from "@mantine/core";
import { usePermissions, useTranslate } from "@refinedev/core";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";

import { toneMantineColor } from "@/components/display/statusTone";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { MeterList, StatStrip, TrendChart } from "@/components/observation";
import { listServiceEvents } from "@/features/platform/service-health/api";
import { fetchMetadataServiceHealth } from "@/features/platform/service-health/metadata/api";
import type {
  MetadataCapability,
  MetadataServiceHealth,
  MetadataServiceStatus,
  MetadataServiceWindow,
} from "@/features/platform/service-health/metadata/types";
import type { ServiceEventItem } from "@/features/platform/service-health/types";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { isSessionExpiredError } from "@/lib/api";

function statusBadgeColor(status: MetadataServiceStatus): string {
  if (status === "unhealthy") return toneMantineColor("danger");
  if (status === "attention") return toneMantineColor("warning");
  return "gray";
}

function formatP95(p95Ms: number | null): string {
  if (p95Ms == null) return "—";
  if (p95Ms < 1000) return `${p95Ms}ms`;
  return `${(p95Ms / 1000).toFixed(1)}s`;
}

function formatPct(ratio: number | null): string {
  if (ratio == null) return "—";
  return `${(ratio * 100).toFixed(1)}%`;
}

export function MetadataServiceHealthPage() {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const showInstant = useShowInstant();
  const { data: permissions } = usePermissions<string[]>({});
  const canReadHost =
    Array.isArray(permissions) &&
    (permissions.includes("host:read") || permissions.includes("*"));

  const [windowSpan, setWindowSpan] = useState<MetadataServiceWindow>("1h");
  const [health, setHealth] = useState<MetadataServiceHealth | null>(null);
  const [events, setEvents] = useState<ServiceEventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedCaps, setExpandedCaps] = useState<Set<MetadataCapability>>(new Set());

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [h, ev] = await Promise.all([
        fetchMetadataServiceHealth(windowSpan),
        canReadHost
          ? listServiceEvents({ surface: "metadata_mcp", limit: 10, offset: 0 })
          : Promise.resolve(null),
      ]);
      setHealth(h);
      setEvents(ev ? ev.items : []);
    } catch (error) {
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(tRef.current, error);
      }
    } finally {
      setLoading(false);
    }
  }, [windowSpan, canReadHost]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  function toggleCap(cap: MetadataCapability) {
    setExpandedCaps((prev) => {
      const next = new Set(prev);
      if (next.has(cap)) next.delete(cap);
      else next.add(cap);
      return next;
    });
  }

  const deps = health?.dependencies;
  const idx = deps?.index;
  const objTotal = (idx?.objects_written ?? 0) + (idx?.objects_failed ?? 0);
  const colTotal = (idx?.columns_written ?? 0) + (idx?.columns_failed ?? 0);
  const objRatio = objTotal > 0 ? (idx?.objects_written ?? 0) / objTotal : 1;
  const colRatio = colTotal > 0 ? (idx?.columns_written ?? 0) / colTotal : 1;

  return (
    <PageChrome
      title={t("services.metadata.title")}
      breadcrumbLabel={t("services.metadata.title")}
      description={t("services.metadata.subtitle")}
      actions={
        <HeaderActions
          navigation={
            <Group gap="xs">
              <Button component={ConsoleLink} href="/console/services" size="sm" variant="default">
                {t("services.metadata.nav.services")}
              </Button>
              <Button component={ConsoleLink} href="/console/mcp/metadata" size="sm" variant="default">
                {t("services.metadata.nav.mcpConfig")}
              </Button>
            </Group>
          }
          standard={
            <Group gap="xs">
              <NativeSelect
                aria-label={t("services.window.label")}
                value={windowSpan}
                onChange={(e) => {
                  const v = e.currentTarget.value;
                  setWindowSpan(v === "24h" || v === "7d" ? v : "1h");
                }}
                data={[
                  { value: "1h", label: t("dashboard.edit.option.window1h") },
                  { value: "24h", label: t("dashboard.edit.option.window24h") },
                  { value: "7d", label: t("services.metadata.window7d") },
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
          <Group justify="space-between" align="center" mb="sm" wrap="wrap">
            <Group gap="xs" wrap="wrap">
              <SectionHeader order={2} title={t("services.metadata.section.overview")} />
              {health ? (
                <Badge variant="light" color={statusBadgeColor(health.status)}>
                  {t(`services.metadata.status.${health.status}`)}
                </Badge>
              ) : null}
            </Group>
            {health && health.reasons.length > 0 ? (
              <Group gap="xs" wrap="wrap">
                {health.reasons.map((r) => (
                  <Badge key={r} size="sm" variant="outline" color="gray">
                    {t(`services.metadata.reason.${r}`)}
                  </Badge>
                ))}
              </Group>
            ) : null}
          </Group>

          <StatStrip
            items={[
              {
                id: "calls",
                label: t("services.metadata.metric.calls"),
                value: health?.total_calls ?? 0,
              },
              {
                id: "svcErr",
                label: t("services.metadata.metric.serviceErrorRate"),
                value: health ? formatPct(health.service_error_rate) : "—",
                tone:
                  health && health.total_calls >= 20 && health.service_error_rate >= 0.05
                    ? "danger"
                    : "neutral",
              },
              {
                id: "callerRej",
                label: t("services.metadata.metric.callerRejectRate"),
                value: health ? formatPct(health.caller_reject_rate) : "—",
              },
              {
                id: "p95",
                label: t("services.metadata.metric.p95"),
                value: health ? formatP95(health.p95_ms) : "—",
                tone:
                  health && health.p95_ms != null && health.p95_ms > health.slo.latency_target_ms
                    ? "warning"
                    : "neutral",
              },
            ]}
          />
          <StatStrip
            items={[
              {
                id: "sloAtt",
                label: t("services.metadata.metric.sloAttainment"),
                value: health ? formatPct(health.slo.attainment) : "—",
              },
              {
                id: "sloBudget",
                label: t("services.metadata.metric.sloBudget"),
                value: health ? `${Math.round(health.slo.error_budget_remaining * 100)}%` : "—",
                tone: health?.slo.budget_exhausted
                  ? "danger"
                  : health && health.slo.error_budget_remaining < 0.25
                    ? "warning"
                    : "neutral",
              },
            ]}
          />

          {health && health.series.length > 0 ? (
            <TrendChart
              dividedTop
              series={[
                {
                  id: "calls",
                  label: t("services.metadata.metric.calls"),
                  tone: "info",
                  points: health.series.map((pt) => ({ ts: pt.ts, value: pt.calls })),
                },
                {
                  id: "service_errors",
                  label: t("services.metadata.metric.serviceErrors"),
                  tone: "primary",
                  points: health.series.map((pt) => ({
                    ts: pt.ts,
                    value: pt.service_errors,
                  })),
                },
                {
                  id: "caller_rejects",
                  label: t("services.metadata.metric.callerRejects"),
                  tone: "info",
                  points: health.series.map((pt) => ({
                    ts: pt.ts,
                    value: pt.caller_rejects,
                  })),
                },
              ]}
            />
          ) : null}
        </Paper>

        <Paper withBorder p="md" radius="sm">
          <SectionHeader order={2} title={t("services.metadata.section.capabilities")} />
          <Table striped highlightOnHover mt="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>{t("services.metadata.col.capability")}</Table.Th>
                <Table.Th>{t("services.metadata.col.calls")}</Table.Th>
                <Table.Th>{t("services.metadata.col.serviceErrorRate")}</Table.Th>
                <Table.Th>{t("services.metadata.col.callerRejectRate")}</Table.Th>
                <Table.Th>{t("services.metadata.col.p95")}</Table.Th>
                <Table.Th>{t("services.metadata.col.topCodes")}</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {(health?.capabilities ?? []).map((cap) => {
                const isOpen = expandedCaps.has(cap.capability);
                return (
                  <Fragment key={cap.capability}>
                    <Table.Tr
                      onClick={() => {
                        if (cap.targets.length > 0) toggleCap(cap.capability);
                      }}
                      style={{ cursor: cap.targets.length > 0 ? "pointer" : "default" }}
                    >
                      <Table.Td>
                        <Text size="sm" fw={500}>
                          {cap.targets.length > 0 ? (isOpen ? "▾ " : "▸ ") : ""}
                          {t(`services.metadata.capability.${cap.capability}`)}
                        </Text>
                      </Table.Td>
                      <Table.Td>{cap.calls}</Table.Td>
                      <Table.Td>{formatPct(cap.service_error_rate)}</Table.Td>
                      <Table.Td>{formatPct(cap.caller_reject_rate)}</Table.Td>
                      <Table.Td>{formatP95(cap.p95_ms)}</Table.Td>
                      <Table.Td>
                        <Text size="xs" c="dimmed">
                          {cap.targets.length} {t("services.metadata.targetsCount")}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                    {isOpen
                      ? cap.targets.map((tgt) => (
                          <Table.Tr key={`${tgt.surface}:${tgt.target}`}>
                            <Table.Td pl="xl">
                              <Group gap="xs">
                                <Badge size="xs" variant="light">
                                  {tgt.surface === "metadata_mcp" ? "MCP" : "HTTP"}
                                </Badge>
                                <Code>{tgt.target}</Code>
                              </Group>
                            </Table.Td>
                            <Table.Td>{tgt.calls}</Table.Td>
                            <Table.Td>{formatPct(tgt.service_error_rate)}</Table.Td>
                            <Table.Td>{formatPct(tgt.caller_reject_rate)}</Table.Td>
                            <Table.Td>{formatP95(tgt.p95_ms)}</Table.Td>
                            <Table.Td>
                              <Group gap={4} wrap="wrap">
                                {tgt.top_codes.map((c) => (
                                  <Badge key={c.code} size="xs" variant="outline">
                                    {c.code} ({c.count})
                                  </Badge>
                                ))}
                              </Group>
                            </Table.Td>
                          </Table.Tr>
                        ))
                      : null}
                  </Fragment>
                );
              })}
            </Table.Tbody>
          </Table>
        </Paper>

        <Paper withBorder p="md" radius="sm">
          <SectionHeader order={2} title={t("services.metadata.section.dependencies")} />
          {deps && !deps.prom_available ? (
            <Text size="xs" c="dimmed" mb="sm">
              {t("services.prometheus.unavailable")}
            </Text>
          ) : null}
          <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md" mt="xs">
            <Paper withBorder p="sm" radius="sm">
              <SectionHeader order={4} title={t("services.metadata.dep.mcpProcess")} />
              <StatStrip
                items={[
                  {
                    id: "probe",
                    label: t("services.metadata.dep.probeStatus"),
                    value: deps?.mcp_probe_status ?? "—",
                    tone: deps?.mcp_probe_status === "unreachable" ? "danger" : "neutral",
                  },
                  {
                    id: "up",
                    label: t("services.metadata.dep.promUp"),
                    value: deps?.mcp_prom_up == null ? "—" : deps.mcp_prom_up ? "1" : "0",
                    tone: deps?.mcp_prom_up === false ? "danger" : "neutral",
                  },
                  {
                    id: "lag",
                    label: t("services.metadata.dep.loopLag"),
                    value:
                      deps?.mcp_loop_lag_seconds == null
                        ? "—"
                        : `${deps.mcp_loop_lag_seconds.toFixed(2)}s`,
                  },
                ]}
              />
            </Paper>

            <Paper withBorder p="sm" radius="sm">
              <SectionHeader order={4} title={t("services.metadata.dep.embedding")} />
              {deps?.embedding_service ? (
                <StatStrip
                  items={[
                    {
                      id: "ratio",
                      label: t("services.metadata.dep.vectorRatio"),
                      value: formatPct(deps.embedding_service.vector_ratio),
                    },
                    {
                      id: "searches",
                      label: t("services.metadata.dep.vectorVsLexical"),
                      value: `${deps.embedding_service.vector_searches}/${deps.embedding_service.lexical_searches}`,
                    },
                    {
                      id: "embedP95",
                      label: t("services.metadata.dep.embedP95"),
                      value: formatP95(deps.embedding_service.neighbor_embed_p95_ms),
                    },
                  ]}
                />
              ) : (
                <Text size="xs" c="dimmed">
                  {t("services.metadata.dep.noPromData")}
                </Text>
              )}
            </Paper>

            <Paper withBorder p="sm" radius="sm">
              <SectionHeader order={4} title={t("services.metadata.dep.vectorIndex")} />
              {idx ? (
                <MeterList
                  items={[
                    {
                      id: "obj",
                      label: t("services.metadata.dep.objectsIndexed"),
                      valueLabel: `${idx.objects_written}/${objTotal}`,
                      ratio: objRatio,
                      tone: idx.objects_failed > 0 ? "warning" : "info",
                    },
                    {
                      id: "col",
                      label: t("services.metadata.dep.columnsIndexed"),
                      valueLabel: `${idx.columns_written}/${colTotal}`,
                      ratio: colRatio,
                      tone: idx.columns_failed > 0 ? "warning" : "info",
                    },
                  ]}
                />
              ) : null}
            </Paper>

            <Paper withBorder p="sm" radius="sm">
              <SectionHeader order={4} title={t("services.metadata.dep.admission")} />
              {deps?.admission ? (
                <Stack gap="xs">
                  <StatStrip
                    items={[
                      {
                        id: "slots",
                        label: t("services.metadata.dep.slots"),
                        value:
                          deps.admission.slots_occupied != null &&
                          deps.admission.slots_limit != null
                            ? `${deps.admission.slots_occupied}/${deps.admission.slots_limit}`
                            : "—",
                      },
                      {
                        id: "rejects",
                        label: t("services.metadata.dep.capacityRejects"),
                        value: deps.admission.rejects.reduce((s, r) => s + r.count, 0),
                        tone: deps.admission.rejects.length > 0 ? "warning" : "neutral",
                      },
                    ]}
                  />
                </Stack>
              ) : (
                <Text size="xs" c="dimmed">
                  {t("services.metadata.dep.noPromData")}
                </Text>
              )}
            </Paper>
          </SimpleGrid>
        </Paper>

        <Paper withBorder p="md" radius="sm">
          <SectionHeader order={2} title={t("services.metadata.section.clients")} />
          {(health?.clients.length ?? 0) === 0 ? (
            <Text size="sm" c="dimmed" mt="xs">
              {t("services.metadata.clientsEmpty")}
            </Text>
          ) : (
            <Table striped mt="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("services.metadata.col.caller")}</Table.Th>
                  <Table.Th>{t("services.metadata.col.credential")}</Table.Th>
                  <Table.Th>{t("services.metadata.col.calls")}</Table.Th>
                  <Table.Th>{t("services.metadata.col.serviceErrors")}</Table.Th>
                  <Table.Th>{t("services.metadata.col.callerRejects")}</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {(health?.clients ?? []).map((c) => (
                  <Table.Tr key={c.actor_key}>
                    <Table.Td>
                      <Text size="sm">{c.user_label ?? c.user_id ?? c.actor_key}</Text>
                      {c.pat_id ? (
                        <Code fz="xs">{c.pat_id}</Code>
                      ) : null}
                    </Table.Td>
                    <Table.Td>{c.credential_kind ?? "—"}</Table.Td>
                    <Table.Td>{c.calls}</Table.Td>
                    <Table.Td>{c.service_errors}</Table.Td>
                    <Table.Td>{c.caller_rejects}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Paper>

        {canReadHost ? (
          <Paper withBorder p="md" radius="sm">
            <SectionHeader order={2} title={t("services.section.events")} />
            {events.length === 0 ? (
              <Text size="sm" c="dimmed" mt="xs">
                {t("services.events.empty")}
              </Text>
            ) : (
              <Table striped mt="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("services.col.time")}</Table.Th>
                    <Table.Th>{t("services.col.target")}</Table.Th>
                    <Table.Th>{t("services.col.code")}</Table.Th>
                    <Table.Th>{t("services.col.duration")}</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {events.map((ev) => (
                    <Table.Tr key={ev.id}>
                      <Table.Td>{showInstant(ev.created_at)}</Table.Td>
                      <Table.Td>
                        <Code>{ev.route_or_tool}</Code>
                      </Table.Td>
                      <Table.Td>
                        <Badge size="xs" variant="light" color="red">
                          {ev.code}
                        </Badge>
                      </Table.Td>
                      <Table.Td>{ev.duration_ms}ms</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Paper>
        ) : null}
      </Stack>
    </PageChrome>
  );
}
