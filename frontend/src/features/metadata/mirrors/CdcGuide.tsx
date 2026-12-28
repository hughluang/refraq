"use client";

import { Button, Group, Paper, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { ArrowRightIcon, CheckIcon, DatabaseIcon, PlugConnectedIcon, TableIcon, ChartBarIcon } from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { setupHref } from "./setup/setupLinks";
import { useMirrorService } from "./ServiceStatus";
import classes from "./Operations.module.css";

const steps = [
  ["site", PlugConnectedIcon], ["source", DatabaseIcon], ["tables", TableIcon], ["status", ChartBarIcon],
] as const;

export function SyncSteps({ current }: { current: typeof steps[number][0] }) {
  const t = useTranslate();
  const position = steps.findIndex(([key]) => current === key);
  return <ol className={classes.guideSteps} aria-label={t("cdc.guide.title")}>
    {steps.map(([key, Icon], i) => <li key={key} aria-current={i === position ? "step" : undefined}
      data-done={i < position}>
      <span>{i < position ? <CheckIcon size={17} aria-label={t("cdc.guide.done")} /> : <Icon size={17} aria-hidden />}</span>
      {t("cdc.guide." + key)}
    </li>)}
  </ol>;
}

export function CdcGuide({ sid }: { sid?: string }) {
  const t = useTranslate();
  const progress = useMirrorService();
  const settings = useCan({ resource: "settings", action: "edit" }).data;
  const sources = useCan({ resource: "sources", action: "edit" }).data;
  if (progress.loading || !settings || !sources) return null;
  if (progress.failed) return <Button variant="subtle" onClick={progress.refresh}>{t("cdc.retryStatus")}</Button>;
  const site = !progress.configured;
  const canAct = site ? settings.can : sources.can;
  const action = canAct ? <Button component={ConsoleLink} size="sm" variant="filled"
    rightSection={<ArrowRightIcon />} href={setupHref(sid, site ? "site" : "source")}>
    {t(site ? "cdc.guide.openSite" : "cdc.guide.openSource")}
  </Button> : <Text size="sm">{t(site ? "cdc.askAdmin" : "cdc.guide.needSourceWriter")}</Text>;
  return <Paper withBorder p="md" component="section" aria-label={t("cdc.guide.title")}>
    <Group justify="space-between" mb="md"><Text fw={600}>{t("cdc.guide.title")}</Text>{action}</Group>
    <SyncSteps current={site ? "site" : "source"} />
  </Paper>;
}
