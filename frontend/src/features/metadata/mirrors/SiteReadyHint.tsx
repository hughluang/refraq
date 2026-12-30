"use client";

import { Button, Group, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { setupHref } from "./setup/setupLinks";
import { useMirrorService } from "./ServiceStatus";

export function SiteReadyHint() {
  const t = useTranslate();
  const { configured, sync_ready, loading, failed, refresh } = useMirrorService();
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  if (loading) return null;
  if (failed) return <Group gap="sm">
    <Text role="alert" size="sm">{t("mirrorConfig.loadFailed")}</Text>
    <Button variant="subtle" size="xs" onClick={refresh}>{t("common.retry")}</Button>
  </Group>;
  if (sync_ready) return null;
  return <Text size="sm" c="dimmed">
    {t(configured ? "problems.MIRROR_CREDENTIALS_NOT_READY" : write ? "cdc.needConnection" : "cdc.askAdmin")}
    {write && <>{" "}<ConsoleLink href={setupHref(null, "site")}>{t("cdc.goConfigure")}</ConsoleLink></>}
  </Text>;
}
