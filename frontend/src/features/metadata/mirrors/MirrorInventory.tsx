"use client";

import { Badge, Button, Group, Stack, Table, Text } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useCan, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { RecordPicker } from "@/components/form/RecordPicker";
import { catalogSourceAdapter, RECORD_PICKER_LIMIT, type PagedRecordPickerAdapter } from "@/components/form/recordPickerAdapters";
import { HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";
import { getFleetOverview, listFleetSources, listMirrorInventory } from "./api";
import { CdcGuide } from "./CdcGuide";
import { ATTENTION_CAUSES, FLEET_STATES, type FleetOverview, type InventoryMirror, type InventoryPage } from "./fleetTypes";
import { OperationsNavigation } from "./OperationsNavigation";
import { mirrorDetailHref, rememberMirrorPosition, restoreMirrorPosition } from "./mirrorNavigation";
import { MirrorSetup } from "./setup/MirrorSetup";
import { setupHref } from "./setup/setupLinks";
import { attentionDurationText, dataThroughText, syncProgressText } from "./syncView";
import classes from "./Operations.module.css";

const filters = [
  { key: "grouped_state", type: "select", defaultValue: "", accept: ["", ...FLEET_STATES] },
  { key: "source_id", type: "select", defaultValue: "" },
  { key: "cause", type: "select", defaultValue: "", accept: ["", ...ATTENTION_CAUSES] },
] as const;

const fleetSourceAdapter: PagedRecordPickerAdapter = {
  async searchPage(q, offset, signal) {
    const page = await listFleetSources({ q: q || undefined, limit: RECORD_PICKER_LIMIT, offset }, signal);
    const next = offset + page.items.length;
    return {
      items: page.items.map(source => ({ id: source.id, name: source.name, key: source.id })),
      nextOffset: next < page.total ? next : null,
    };
  },
  resolve: catalogSourceAdapter.resolve,
};

export function MirrorInventory() {
  const { data } = useCan({ resource: "catalog", action: "list" });
  if (!data) return null;
  return data.can ? <SyncStatus /> : <MirrorSetup />;
}

function SyncStatus() {
  const t = useTranslate();
  const compact = useMediaQuery("(max-width: 48em)");
  const { href } = useConsoleLocation();
  const query = useListQuery({ filters });
  const state = query.select("grouped_state"), sourceId = query.select("source_id"), cause = query.select("cause"), q = query.search;
  const scope = sourceId ? { source_id: sourceId } : {};
  const showCause = !state || state === "attention";
  const [overview, setOverview] = useState<FleetOverview | null>(null);
  const [causeCounts, setCauseCounts] = useState<InventoryPage["cause_counts"]>({});
  const causeRequest = useRef(0);
  const fetch = useCallback(async (page: PageQuery) => {
    const started = ++causeRequest.current;
    const result = await listMirrorInventory({
      ...page, source_id: sourceId || undefined, grouped_state: state, cause: showCause ? cause : undefined, q, sort: "priority",
    });
    if (started === causeRequest.current) setCauseCounts(result.cause_counts ?? {});
    return result;
  }, [sourceId, state, cause, showCause, q]);
  const list = useConsolePagedList({ fetch, pageSize: 12, page: query.page, onPageChange: query.setPage, filtered: query.isFiltered });
  const copying = list.items.some(item => item.grouped_state === "copying" || item.sync?.phase === "copying");
  const refresh = useCallback(async () => {
    const [next] = await Promise.all([
      getFleetOverview(scope),
      list.reload(),
    ]);
    setOverview(next);
  }, [sourceId, list.reload]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, copying ? 5000 : 15000);
    return () => window.clearInterval(timer);
  }, [copying, refresh]);
  useEffect(() => { if (!list.loading) restoreMirrorPosition(href); }, [href, list.loading]);
  useEffect(() => {
    if (state && state !== "attention" && cause) query.setFilter("cause", "");
  }, [state, cause, query.setFilter]);
  if (list.accessDenied) return <ForbiddenState reason="metadata:read" />;
  const causeOptions = ATTENTION_CAUSES.flatMap(value => {
    const count = causeCounts[value] ?? 0;
    if (count === 0 && cause !== value) return [];
    return [{ value, label: `${t(`fleet.cause.${value}`)} ${count}` }];
  });
  const toolbar = <Group align="flex-end" wrap="wrap">
    <RecordPicker editable clearable label={t("mirrors.source")} placeholder={t("mirrors.allSources")}
      adapter={fleetSourceAdapter} value={sourceId || null} w={320}
      onChange={id => query.setFilter("source_id", id ?? "")} />
    <ListToolbar query={query} searchPlaceholder={t("fleet.searchMirrors")}
      filters={showCause ? [{ key: "cause", label: t("fleet.causeFilter"), options: causeOptions }] : []} />
  </Group>;
  return <PageChrome title={t("sync.title")} description={t("sync.help")} fill={!compact}
    tabs={<OperationsNavigation view="overview" scope={scope} />}
    actions={<HeaderActions navigation={<Button size="sm" variant="light" onClick={() => void refresh()}>{t("common.refresh")}</Button>} />}>
    <Stack gap="md">
      {toolbar}
      {overview && overview.mirror_count === 0 && <CdcGuide sid={sourceId || undefined} />}
      {overview?.runtime && !overview.runtime.online && <RuntimeHint runtime={overview.runtime} sourceId={sourceId} />}
      {overview && <Group gap="xs" role="group" aria-label={t("fleet.stateFilter")}>
        {FLEET_STATES.map(value => <Button key={value} size="xs" variant={state === value ? "light" : "subtle"}
          aria-pressed={state === value} onClick={() => query.setFilter("grouped_state", state === value ? "" : value)}>
          {t(`fleet.state.${value}`)} {overview.states[value].count}
        </Button>)}
      </Group>}
      <div className={classes.inventory}>
        <ListTable embedded={compact} list={list} columnCount={6} minWidth={0} emptyMessage={t("fleet.empty")} onClearFilters={query.clear}
          head={<Table.Tr>{["table", "source", "phase", "progress", "dataThrough", "changes"].map(column =>
            <Table.Th key={column}>{t(`sync.column.${column}`)}</Table.Th>)}</Table.Tr>}>
          {list.items.map(mirror => <InventoryRow key={mirror.id} mirror={mirror} origin={href} />)}
        </ListTable>
      </div>
    </Stack>
  </PageChrome>;
}

function RuntimeHint({ runtime, sourceId }: { runtime: FleetOverview["runtime"]; sourceId: string }) {
  const t = useTranslate();
  const reason = runtime.reason === "never_seen" ? "never_seen" : "stale";
  const source = useCan({ resource: "sources", action: "edit" }).data?.can;
  const read = useCan({ resource: "settings", action: "list" }).data?.can;
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  return <Stack gap={4} role="alert">
    <Text size="sm">{t(`cdc.runtime.${reason}.title`)}</Text>
    <Text size="sm">{t(`cdc.runtime.${reason}.action`)}</Text>
    {(source || read || write) && <ConsoleLink href={setupHref(sourceId || undefined, "site", "runtime_" + reason)}>
      {t("mirrorConfig.site")}
    </ConsoleLink>}
  </Stack>;
}

export function InventoryRow({ mirror, origin }: { mirror: InventoryMirror; attention?: boolean; origin: string }) {
  const t = useTranslate();
  const sync = mirror.sync;
  const duration = attentionDurationText(mirror.attention_cause, mirror.attention_since, Date.now());
  return <Table.Tr>
    <Table.Td data-column="table" data-label={t("sync.column.table")}><ConsoleLink href={mirrorDetailHref(mirror.id, origin)} data-mirror-return={mirror.id}
      onClick={event => rememberMirrorPosition(origin, event.currentTarget)}>{mirror.qualified_table}</ConsoleLink></Table.Td>
    <Table.Td data-column="source" data-label={t("sync.column.source")}>{mirror.source_name}</Table.Td>
    <Table.Td data-column="phase" data-label={t("sync.column.phase")}>
      <Badge variant="light" color={{ synchronizing: "green", copying: "blue", attention: "orange", stopped: "gray" }[mirror.grouped_state]}>
        {t("fleet.state." + mirror.grouped_state)}
      </Badge>
      {mirror.grouped_state === "attention" && mirror.attention_cause && <>
        <Text size="xs">{t(`fleet.cause.${mirror.attention_cause}`)}</Text>
        {duration && <Text size="xs" c="dimmed">{t("fleet.attentionFor", { duration })}</Text>}
      </>}
    </Table.Td>
    <Table.Td data-column="progress" data-label={t("sync.column.progress")}><Text size="sm">{syncProgressText(sync, t)}</Text>
      {sync?.source_stalled && <Text size="xs" c="dimmed">{t("sync.dba")}</Text>}</Table.Td>
    <Table.Td data-column="dataThrough" data-label={t("sync.column.dataThrough")}><Text size="sm">{sync?.data_through && !sync.stale && sync.data_through_supported
      ? <Instant value={sync.data_through} /> : dataThroughText(sync, t)}</Text></Table.Td>
    <Table.Td data-column="changes" data-label={t("sync.column.changes")}>{sync?.changes_24h?.toLocaleString() ?? "—"}</Table.Td>
  </Table.Tr>;
}
