"use client";

import { Badge, Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PlugConnectedIcon } from "@/components/icons";
import { checkTransport } from "@/features/metadata/sources/api/sources";
import type { TransportCheck } from "@/features/metadata/sources/types";
import classes from "./MirrorSetup.module.css";
import type { SetupSelection } from "./setupModel";
import type { useSetupValues } from "./useSetupValues";

export type TransportActionsProps = {
  selection: SetupSelection;
  transport: ReturnType<typeof useSetupValues>["transport"];
  writable: boolean;
};

const checks = ["kafka", "connect", "plugin", "connector", "topic"] as const;

function color(state: string) {
  if (["reachable", "installed", "running", "prefixSeen"].includes(state)) return "green";
  if (["unknown", "notCreated", "prefixMissing"].includes(state)) return "gray";
  if (["noTasks", "paused", "stopped", "notRunning"].includes(state)) return "orange";
  return "red";
}

export function TransportActions({ selection, transport, writable }: TransportActionsProps) {
  const t = useTranslate();
  const { sourceId, site, guide } = selection;
  const { current, saving, save, unchanged } = transport;
  const pending = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<TransportCheck | null>(null);
  useEffect(() => {
    setReport(null);
    setLoading(false);
    return () => pending.current?.abort();
  }, [sourceId, writable, site.CONNECT_ORIGIN, site.CONNECTOR_NAME, site.TOPIC_PREFIX, site.KAFKA_BOOTSTRAP_SERVERS]);

  async function run() {
    if (!writable || !current || loading) return;
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setReport(null);
    try {
      const result = await checkTransport(sourceId, current, controller.signal);
      if (!controller.signal.aborted) setReport(result);
    } catch (error) {
      if (!controller.signal.aborted) presentProblemNotification(t, error);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  if (!sourceId || !selection.sourceName) return null;
  if (!writable) return <Text size="sm" c="dimmed">{t("mirrorSetup.check.readOnly")}</Text>;
  const states = report && checks.map(key => report[key]);
  return (
    <>
      <Group justify="space-between" gap="xs">
        <Stack gap={4} flex="1 1 14rem">
          {unchanged && <Text size="sm" fw={500}>{t("mirrorSetup.transport.saved")}</Text>}
          <Text size="xs" c="dimmed">{t("mirrorSetup.check.scope")}</Text>
        </Stack>
        <Group gap="xs">
          <Button size="sm" variant="default" disabled={!current || unchanged} loading={saving} onClick={save}>
            {t("common.save")}
          </Button>
          <Button size="sm" leftSection={<PlugConnectedIcon />} loading={loading} disabled={!current} onClick={run}>
            {t("mirrorSetup.check.run")}
          </Button>
        </Group>
      </Group>
      {report && (
        <Paper withBorder p="sm" radius="sm" aria-live="polite">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Text size="sm" fw={600}>{t("mirrorSetup.check.title")}</Text>
              <Text size="xs" c="dimmed"><Instant value={report.checked_at} /></Text>
            </Group>
            <div className={classes.transportChecks}>
              {checks.map(key => (
                <Stack key={key} gap={4} align="flex-start">
                  <Text size="xs" c="dimmed">{t(`mirrorSetup.check.${key}`, { connectorVersion: guide.connector_version })}</Text>
                  <Badge color={color(report[key])}>{t(`mirrorSetup.check.${report[key]}`)}</Badge>
                </Stack>
              ))}
            </div>
            {report.cluster_mismatch && <Text size="sm" c="red">{t("mirrorSetup.check.mismatch")}</Text>}
            {states?.some(state => color(state) === "red") && <Text size="xs">{t("mirrorSetup.check.retry")}</Text>}
            {(report.connector === "notCreated" || report.topic === "prefixMissing") && (
              <Text size="xs" c="dimmed">{t("mirrorSetup.check.initial")}</Text>
            )}
          </Stack>
        </Paper>
      )}
    </>
  );
}
