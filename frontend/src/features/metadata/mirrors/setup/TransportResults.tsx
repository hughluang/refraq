"use client";

import { Badge, Button, Group, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { copyText } from "@/lib/copy-text";
import type { SiteCheck, SiteTodo } from "./setupModel";
import type { NodeKey } from "./ServiceMap";
import classes from "./MirrorSetup.module.css";

export function formatIssue(t: (key: string, params?: Record<string, unknown>) => string, item: SiteTodo, version: string) {
  const missing = item.params?.missing;
  const paths = item.params?.paths;
  const params = {
    version, ...item.params,
    missing: missing ? t(missing) : undefined,
    paths: paths ? paths.split("|").join(t("cdc.todo.pathSep")) : undefined,
  };
  return {
    key: item.key, node: item.node, owner: item.owner,
    title: t(item.title, params),
    reason: t(item.reason, params),
    action: t(item.action, params),
    ownerLabel: t("cdc.owner." + item.owner),
  };
}

export function Results({ id, active, status, items, report, version }: {
  id: string; active: NodeKey; status: string; items: ReturnType<typeof formatIssue>[]; report?: SiteCheck; version: string;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const selected = items.filter(item => item.node === active);
  const plugins = report?.connect && active === "connect" ? Object.entries(report.plugins) : [];
  const deployer = items.filter(item => item.owner === "deployer");
  async function copy() {
    const lines = [
      t("cdc.todo.copyHeading", { count: deployer.length }),
      ...deployer.flatMap((item, index) => [
        "",
        (index + 1) + ". " + item.title,
        t("cdc.todo.owner") + ": " + item.ownerLabel,
        t("cdc.todo.reason") + ": " + item.reason,
        t("cdc.todo.action") + ": " + item.action,
      ]),
      "",
      t("cdc.todo.recheck") + ": " + t("cdc.todo.recheckHint"),
    ];
    try {
      await copyText(lines.join("\n"));
      open?.({ type: "success", message: t("cdc.todo.copied") });
    } catch {
      open?.({ type: "error", message: t("cdc.todo.copyFailed") });
    }
  }
  const name = t("cdc.check." + active);
  return <Stack gap="xs" mt="sm" aria-live="polite">
    <section id={id} aria-label={name} className={classes.details}>
      <Group gap="xs">
        <Text size="sm" fw={600}>{name}</Text>
        <Text size="sm" c="dimmed">{status}</Text>
      </Group>
      {selected.map(item => (
        <div key={item.key} className={classes.todo}>
          <Group gap="xs">
            {item.title !== name && <strong>{item.title}</strong>}
            <Badge variant="light" color="gray">{item.ownerLabel}</Badge>
          </Group>
          {item.reason !== item.action && <div>{t("cdc.todo.reason")} · {item.reason}</div>}
          <div>{t("cdc.todo.action")} · {item.action}</div>
        </div>
      ))}
      {version && plugins.length > 0 && report?.ready && <Group gap="xs">
        <Text size="sm">{t("cdc.map.worker")} · {version}</Text>
        {plugins.map(([name, installed]) => <Badge key={name} color={installed ? "teal" : "gray"}>
          {name} · {t(installed ? "cdc.available" : "cdc.unavailable")}
        </Badge>)}
      </Group>}
    </section>
    {report?.ready && <Text size="sm" fw={600} c={report.credential_read === "pass" ? "teal" : "orange"}>
      {t(report.credential_read === "pass" ? "cdc.ready" : "cdc.saveWithoutSync")}
    </Text>}
    {items.length > 0 && <Group justify="space-between" gap="xs">
      <Text size="sm" fw={600}>{t(report ? "cdc.blockedFocus" : "cdc.blockedKnown", { count: items.length })}</Text>
      {deployer.length > 0 && <Button size="xs" variant="light" onClick={() => void copy()}>{t("cdc.todo.copy")}</Button>}
    </Group>}
    {report?.credential_read === "pass" && <Text size="xs" c="dimmed">{t("cdc.readVerified")}</Text>}
    {report?.shared_history_identity && <Text size="sm" c="orange">{t("cdc.sharedIdentityWarning")}</Text>}
    {items.length > 0 && <Text size="xs" c="dimmed">{t("cdc.todo.recheckHint")}</Text>}
  </Stack>;
}
