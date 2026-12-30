import { Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { AlertIcon, CheckIcon, CircleDashedIcon } from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { apiClient } from "@/lib/api";
import { setupHref } from "./setupLinks";

type ServiceCheck = {
  ready: boolean;
  connector_version: string;
  checked_at: string;
  items: {
    key: string; status: "pass" | "fail" | "unknown"; reason: string | null; action: "site" | "retry" | "source" | null;
  }[];
};

export function SourceServices({ sid, onReady }: { sid: string; onReady: (ready: boolean) => void }) {
  const t = useTranslate();
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  const [attempt, setAttempt] = useState(0);
  const [report, setReport] = useState<ServiceCheck | null>();
  useEffect(() => {
    const controller = new AbortController();
    apiClient<ServiceCheck>("/sources/" + encodeURIComponent(sid) + "/mirror-setup/check",
      { method: "POST", signal: controller.signal }).then(result => {
      if (!controller.signal.aborted) {
        setReport(result);
        onReady(result.ready);
      }
    }).catch(() => { if (!controller.signal.aborted) setReport(null); });
    return () => controller.abort();
  }, [sid, attempt, onReady]);

  const failures = report?.items.filter(item => item.status !== "pass") ?? [];
  const fixSite = failures.find(item => item.action === "site");
  const node = fixSite?.key === "credential_store" || fixSite?.key === "credential_read" ? "connect"
    : fixSite?.key === "plugin" || fixSite?.key === "cluster" ? "connect" : fixSite?.key;
  const primary = failures.filter(item => item.status === "fail");
  const issues = primary.length ? primary : failures;
  return <Paper p="sm" withBorder>
    <Stack gap="xs">
      <Group justify="space-between">
        <Group gap="xs" role="status">
          {report?.ready ? <CheckIcon color="var(--mantine-color-teal-light-color)" />
            : report ? <AlertIcon /> : <CircleDashedIcon />}
          <Text size="sm" fw={500}>{t(report === undefined ? "cdc.map.checking" : report === null
            ? "cdc.statusUnavailable" : report.ready ? "cdc.servicesReady" : "cdc.failed")}</Text>
        </Group>
        {report !== undefined && <Button size="compact-sm" variant="subtle" onClick={() => {
          setReport(undefined);
          onReady(false);
          setAttempt(v => v + 1);
        }}>{t("cdc.recheck")}</Button>}
      </Group>
      {report?.ready && <Text size="xs" c="dimmed">{t("cdc.servicesReadyHelp")}</Text>}
      {issues.map(item => <Text size="sm" key={item.key}>
        <b>{t("cdc.check." + item.key)}</b> · {t(item.key === "credential_store" && item.status === "unknown" ? "cdc.storeUnknown" : "cdc.fix." + item.reason, { version: report?.connector_version })}
      </Text>)}
      {fixSite && (write ? <ConsoleLink href={setupHref(sid, "site") + "&node=" + node}>{t("cdc.goConfigure")}</ConsoleLink>
        : <Text size="sm">{t("cdc.askAdmin")}</Text>)}
      {report && <details>
        <summary>{t("cdc.serviceDetails")}</summary>
        {report.items.map(item => <Group key={item.key} gap="xs" mt={4}>
          {item.status === "pass" ? <CheckIcon /> : item.status === "unknown" ? <CircleDashedIcon /> : <AlertIcon />}
          <Text size="sm">{t("cdc.check." + item.key)} {item.key === "plugin" && report.connector_version}</Text>
          <Text size="xs" c="dimmed">{t("cdc.map." + item.status)}</Text>
        </Group>)}
      </details>}
    </Stack>
  </Paper>;
}
