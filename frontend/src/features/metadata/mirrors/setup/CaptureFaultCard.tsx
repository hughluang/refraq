"use client";

import { Badge, Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { Instant } from "@/components/display/Instant";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { copyText } from "@/lib/copy-text";
import { CAPTURE_FAULTS, isCaptureFault } from "./captureFault";
import { setupHref } from "./setupLinks";

export type FaultObservation = {
  state: string;
  observed_at: string | null;
  error_code: string | null;
  first_at?: string | null;
  retry_at?: string | null;
  http_status?: number | null;
};

export function CaptureFaultCard({ fault, host, connector, sourceId }: {
  fault: FaultObservation; host?: string; connector?: string | null; sourceId: string;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const code = fault.error_code;
  if (!isCaptureFault(code)) return null;
  const meta = CAPTURE_FAULTS[code];
  const params = { host: host ?? "", status: String(fault.http_status ?? ""), connector: connector ?? "" };
  const title = t("cdc.fault." + code + ".title", params);
  const reason = t("cdc.fault." + code + ".reason", params);
  const action = t("cdc.fault." + code + ".action", params);
  const owner = t("cdc.owner." + meta.owner);
  const href = setupHref(sourceId, meta.step) + ("node" in meta ? "&node=" + meta.node : "");
  async function copy() {
    const lines = [
      title,
      t("cdc.todo.owner") + ": " + owner,
      t("cdc.todo.reason") + ": " + reason,
      t("cdc.todo.action") + ": " + action,
      connector ? t("cdc.fault.connector") + ": " + connector : "",
    ].filter(Boolean);
    try {
      await copyText(lines.join("\n"));
      open?.({ type: "success", message: t("cdc.fault.copied") });
    } catch {
      open?.({ type: "error", message: t("cdc.todo.copyFailed") });
    }
  }
  return <Paper withBorder p="md" role="alert">
    <Stack gap="xs">
      <Group gap="xs">
        <Text fw={600}>{title}</Text>
        <Badge variant="light" color="gray">{owner}</Badge>
      </Group>
      <Text size="sm">{t("cdc.todo.reason")} · {reason}</Text>
      <Text size="sm">{t("cdc.todo.action")} · {action}</Text>
      {connector && <Text size="sm">{t("cdc.fault.connector")} · {connector}</Text>}
      {fault.first_at && <Text size="sm">{t("cdc.fault.first")} · <Instant value={fault.first_at} /></Text>}
      {fault.retry_at && <Text size="sm">{t("cdc.fault.retry")} · <Instant value={fault.retry_at} /></Text>}
      <Group gap="sm">
        <ConsoleLink href={href}>{t("mirrorSetup.openStep")}</ConsoleLink>
        <Button size="xs" variant="light" onClick={() => void copy()}>{t("cdc.fault.copy")}</Button>
      </Group>
    </Stack>
  </Paper>;
}
