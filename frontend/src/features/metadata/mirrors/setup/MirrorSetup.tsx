"use client";

import { Button, Group, Stack, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { RecordPicker } from "@/components/form/RecordPicker";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation, useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { SyncSteps } from "../CdcGuide";
import { OperationsNavigation } from "../OperationsNavigation";
import { SiteReadyHint } from "../SiteReadyHint";
import { useMirrorService } from "../ServiceStatus";
import { SiteSettings } from "./SiteSettings";
import { SourceConnection } from "./SourceConnection";
import { setupHref } from "./setupLinks";
import { picker } from "./setupModel";
import classes from "./MirrorSetup.module.css";

export function MirrorSetup() {
  const t = useTranslate();
  const { search } = useConsoleLocation();
  const { push } = useConsoleNavigation();
  const { configured, failed, loading, refresh } = useMirrorService();
  const sid = search.get("source_id");
  const step = search.get("step");
  const source = useCan({ resource: "sources", action: "edit" }).data?.can;
  const read = useCan({ resource: "settings", action: "list" }).data?.can;
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  const metadata = useCan({ resource: "catalog", action: "list" }).data?.can;
  const site = Boolean(write || read);
  const siteOpen = site && (!source || step === "site" || (!sid && step !== "source"));
  return <PageChrome title={t("mirrorSetup.title")}
    tabs={<OperationsNavigation view="setup" scope={sid ? { source_id: sid } : {}} />}>
    <Stack gap="md" className={classes.setup}>
      {!loading && !failed && <SyncSteps current={siteOpen || !configured ? "site" : "source"} />}
      {failed && <Button variant="subtle" onClick={refresh}>{t("cdc.retryStatus")}</Button>}
      {source && !siteOpen && <Group justify="space-between" align="flex-end">
        <div style={{ flex: "1 1 16rem", maxWidth: "28rem" }}>
          <RecordPicker editable clearable label={t("mirrorSetup.source")} adapter={picker}
            placeholder={t("mirrorSetup.noSource")} value={sid} onChange={id => push(setupHref(id, "source"))} />
        </div>
        {site && configured && <Button component={ConsoleLink} variant="light" size="sm"
          href={setupHref(sid, "site")}>{t("mirrorConfig.site")}</Button>}
      </Group>}
      {siteOpen ? <SiteSettings editable={Boolean(write)} nextAction={source && configured && (
        <Group><Button component={ConsoleLink} href={setupHref(sid, "source")} size="sm">{t("cdc.nextSource")}</Button></Group>
      )} />
        : !source ? <Text>{t("mirrorSetup.precheck.forbidden")}</Text>
        : sid ? <SourceConnection key={sid} sid={sid} guided={configured && Boolean(metadata)} /> : null}
      {!failed && !siteOpen && source && <SiteReadyHint />}

    </Stack>
  </PageChrome>;
}
