"use client";

import { Button, Group, Paper, SegmentedControl, SimpleGrid, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { MeterList, SignalList, StatStrip, TrendChart } from "@/components/observation";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { channelMonitoringRoutes, entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import type { LocaleKey } from "@/providers/locale-catalog";

import { fetchChannelMonitoring } from "./api";
import { QueryPerformancePanel } from "./QueryPerformance";
import { ChangedFields, WriteQuality } from "./WriteQuality";
import {
  fleetTrend,
  formatDuration,
  formatRate,
  pillarLabel,
  reasonLabel,
  statusLabel,
  watchStats,
} from "./present";
import type { ChannelMonitoring, MonitoringStatus, MonitoringWindow, PillarReading } from "./types";

const STATUS_LABEL: Record<MonitoringStatus, LocaleKey> = {
  healthy: "channelMonitoring.status.healthy",
  attention: "channelMonitoring.status.attention",
  unhealthy: "channelMonitoring.status.unhealthy",
  unknown: "channelMonitoring.status.unknown",
};

const WINDOWS: MonitoringWindow[] = ["24h", "7d", "30d"];

function applies(reading: PillarReading): boolean {
  return !["NOT_SCHEDULED", "NO_CHECKPOINT_NODE", "NO_ADMISSION_ACTIVITY", "NEVER_PUBLISHED"].includes(
    reading.reason_code,
  );
}

export function ChannelMonitoringDetailPage({ channelId }: { channelId: string }) {
  const t = useTranslate();
  const [healthWindow, setWindow] = useState<MonitoringWindow>("24h");
  const query = useQuery({
    queryKey: ["channel-monitoring", channelId, healthWindow],
    queryFn: ({ signal }) => fetchChannelMonitoring(channelId, { window: healthWindow, signal }),
  });
  const detail = query.data;
  const verdict =
    detail && (detail.overall_status === "unhealthy" || detail.overall_status === "attention")
      ? detail.pillars.find((item) => item.status === detail.overall_status)
      : null;

  return (
    <PageChrome
      title={t("channelMonitoring.title")}
      recordTitle={detail?.name ?? channelId}
      fill={false}
      status={query.isLoading ? "loading" : query.isError ? "unloaded" : undefined}
      onRetry={() => void query.refetch()}
      titleExtra={
        detail ? (
          <StatusBadge
            tone={
              detail.overall_status === "unhealthy"
                ? "danger"
                : detail.overall_status === "attention"
                  ? "warning"
                  : "neutral"
            }
            labelKey={STATUS_LABEL[detail.overall_status]}
          />
        ) : null
      }
      actions={
        <HeaderActions
          navigation={
            <HeaderAction>
              <Button
                component={ConsoleLink}
                href={channelMonitoringRoutes.record(channelId)}
                variant="default"
                size="sm"
              >
                {t("channelMonitoring.openChannel")}
              </Button>
            </HeaderAction>
          }
          standard={
            detail?.primary_evidence_href ? (
              <HeaderAction primary>
                <Button
                  component={ConsoleLink}
                  href={detail.primary_evidence_href}
                  size="sm"
                >
                  {t("channelMonitoring.openFailedRun")}
                </Button>
              </HeaderAction>
            ) : null
          }
        />
      }
    >
      {detail ? <DetailBody detail={detail} t={t} window={healthWindow} onWindow={setWindow} verdict={verdict ?? null} /> : null}
    </PageChrome>
  );
}

function DetailBody({
  detail,
  t,
  window,
  onWindow,
  verdict,
}: {
  detail: ChannelMonitoring;
  t: (key: string, options?: Record<string, unknown>) => string;
  window: MonitoringWindow;
  onWindow: (value: MonitoringWindow) => void;
  verdict: PillarReading | null;
}) {
  const scheduled = detail.trigger_type === "trigger.scheduled";
  const inbound = detail.trigger_type === "trigger.inbound";
  const showCheckpoint = detail.pillars.some(
    (item) => item.pillar === "checkpoint" && item.reason_code !== "NO_CHECKPOINT_NODE",
  );
  const showAdmission =
    inbound || detail.queued || detail.pillars.some((item) => item.pillar === "admission" && applies(item));
  return (
    <Stack gap="lg">
      {verdict ? (
        <Paper withBorder p="md">
          <Group justify="space-between">
            <div>
              <Text fw={600}>
                {pillarLabel(verdict.pillar, t)} · {reasonLabel(verdict.reason_code, t)}
              </Text>
              <Text size="sm" c="dimmed">
                {statusLabel(detail.overall_status, t)}
              </Text>
            </div>
            {verdict.evidence_href ? (
              <ConsoleLink href={verdict.evidence_href}>{t("channelMonitoring.openFailedRun")}</ConsoleLink>
            ) : null}
          </Group>
        </Paper>
      ) : null}
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        {detail.pillars.map((reading) => (
          <Paper key={reading.pillar} withBorder p="sm">
            <Text size="sm" fw={600}>{pillarLabel(reading.pillar, t)}</Text>
            <Text size="sm" c={applies(reading) ? undefined : "dimmed"}>
              {applies(reading)
                ? reasonLabel(reading.reason_code, t)
                : t("channelMonitoring.notApplicable")}
            </Text>
          </Paper>
        ))}
      </SimpleGrid>
      {scheduled || showCheckpoint ? (
        <section>
          <SectionHeader order={2} title={`${t("channelMonitoring.pillars.cadence")} / ${t("channelMonitoring.pillars.checkpoint")}`} />
          <Text size="sm">{detail.next_run_at ? t("channelMonitoring.nextRun", { time: detail.next_run_at }) : t("channelMonitoring.notApplicable")}</Text>
          {detail.checkpoints.map((point, index) => (
            <Text key={index} size="sm" c="dimmed">
              {String(point.entity_id ?? "")} {String(point.position_xact ?? "")}
            </Text>
          ))}
        </section>
      ) : null}
      {showAdmission ? (
        <section>
          <SectionHeader order={2} title={t("channelMonitoring.pillars.admission")} />
          <MeterList
            items={detail.inbound.map((item) => ({
              id: item.key,
              label: item.key,
              valueLabel: String(item.count),
              ratio: 1,
            }))}
          />
          <ConsoleLink href={`${channelMonitoringRoutes.record(detail.channel_id)}?panel=rejections`}>
            {t("channelMonitoring.openRejections")}
          </ConsoleLink>
        </section>
      ) : null}
      <section>
        <SectionHeader
          order={2}
          title={t("channelMonitoring.pulse")}
          actions={
            <SegmentedControl
              size="xs"
              value={window}
              onChange={(value) => onWindow(value as MonitoringWindow)}
              data={WINDOWS.map((value) => ({
                value,
                label: t(`channelMonitoring.window.${value}`),
              }))}
            />
          }
        />
        <StatStrip items={watchStats(detail, t)} />
        <TrendChart series={fleetTrend({ ...detail, posture: { unhealthy: 0, attention: 0, running: 0, healthy: 0, unknown: 0 }, pillars: { runs: 0, cadence: 0, checkpoint: 0, admission: 0 }, totals: { succeeded: detail.succeeded, failed: detail.failed, retried: detail.retried, cancelled: 0, skipped: 0, success_rate: detail.success_rate, rows_written: detail.rows_written, p95_ms: detail.p95_ms, running: 0, queued: 0 }, items: [], total: 0, generated_at: detail.generated_at }, t)} />
        <Group align="flex-start" grow>
          <SignalList
            items={detail.errors.map((item) => ({
              id: item.key,
              label: item.key,
              meta: String(item.count),
              tone: "danger" as const,
            }))}
          />
          <div>
            <SignalList
              items={detail.failed_nodes.map((item) => ({
                id: item.key,
                label: item.key,
                meta: String(item.count),
                tone: "warning" as const,
              }))}
            />
            <Text size="xs" c="dimmed">{t("channelMonitoring.factsRetention")}</Text>
          </div>
        </Group>
        <Text size="sm">{formatRate(detail.success_rate)} · {formatDuration(detail.p95_ms)}</Text>
        {detail.draft_runs > 0 ? (
          <Text size="sm" c="dimmed">{t("channelMonitoring.draftRuns", { count: detail.draft_runs })}</Text>
        ) : null}
      </section>
      <QueryPerformancePanel detail={detail} />
      {scheduled ? <WriteQuality detail={detail} /> : null}
      {detail.entities.length > 0 ? (
        <section>
          <SectionHeader order={2} title={t("channelMonitoring.entities")} />
          {detail.entities.map((entity) => (
            <div key={`${entity.role}:${entity.entity_id}`}>
              <ConsoleLink href={entityMonitoringRoutes.show(entity.entity_id)}>
                {entity.name}
              </ConsoleLink>
              <Text span size="sm" c="dimmed"> {statusLabel(entity.status as ChannelMonitoring["overall_status"], t)}</Text>
              {entity.role === "write" ? <ChangedFields entityId={entity.entity_id} /> : null}
            </div>
          ))}
        </section>
      ) : null}
    </Stack>
  );
}
