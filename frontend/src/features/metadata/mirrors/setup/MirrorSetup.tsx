"use client";

import { Button, Group, Stack, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { RecordPicker } from "@/components/form/RecordPicker";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation, useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { OperationsNavigation } from "../OperationsNavigation";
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
  const { enabled } = useMirrorService();
  const sid = search.get("source_id");
  const step = search.get("step");
  const source = useCan({ resource: "sources", action: "edit" }).data?.can;
  const read = useCan({ resource: "settings", action: "list" }).data?.can;
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  const metadata = useCan({ resource: "catalog", action: "list" }).data?.can;
  const site = write || (enabled && read);
  const siteOpen = site && (!enabled || !source || step === "site" || (!sid && step !== "source"));
  return <PageChrome title={t("mirrorSetup.title")}
    tabs={enabled && <OperationsNavigation view="setup" scope={sid ? { source_id: sid } : {}} />}>
    <Stack gap="md" className={classes.setup}>
      {enabled && source && <Group justify="space-between" align="flex-end">
        {!siteOpen && <div style={{ flex: "1 1 16rem", maxWidth: "28rem" }}>
          <RecordPicker editable clearable label={t("mirrorSetup.source")} adapter={picker}
            placeholder={t("mirrorSetup.noSource")} value={sid} onChange={id => push(setupHref(id, "source"))} />
        </div>}
        {site && <Button component={ConsoleLink} variant="light" size="sm"
          href={setupHref(sid, siteOpen ? "source" : "site")}>{t(siteOpen ? "cdc.setupSource" : "mirrorConfig.site")}</Button>}
      </Group>}
      {siteOpen ? <SiteSettings editable={Boolean(write)} />
        : !enabled || !source ? <Text>{t("mirrorSetup.precheck.forbidden")}</Text>
        : sid ? <SourceConnection key={sid} sid={sid} /> : <Text c="dimmed">{t("mirrorConfig.intro")}</Text>}
      {enabled && metadata && <Group>
        <Button component={ConsoleLink} href={"/console/catalog" + (sid ? "?source=" + encodeURIComponent(sid) : "")}
          variant="light" size="sm">{t("cdc.chooseTables")}</Button>
      </Group>}
    </Stack>
  </PageChrome>;
}
