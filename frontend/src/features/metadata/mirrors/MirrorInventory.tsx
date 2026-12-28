"use client";

import { Badge, Button, Group, Stack, Table, Text } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useCan, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { ForbiddenState } from "@/components/feedback/ForbiddenState";
import { HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";
import { getFleetOverview, listMirrorInventory } from "./api";
import { CdcGuide } from "./CdcGuide";
import { FLEET_STATES, type FleetOverview, type InventoryMirror } from "./fleetTypes";
import { OperationsNavigation, operationsScope } from "./OperationsNavigation";
import { mirrorDetailHref, rememberMirrorPosition, restoreMirrorPosition } from "./mirrorNavigation";
import { MirrorSetup } from "./setup/MirrorSetup";
import { dataThroughText, syncProgressText } from "./syncView";
import classes from "./Operations.module.css";

const filters = [
  { key: "grouped_state", type: "select", defaultValue: "", accept: ["", ...FLEET_STATES] },
] as const;

export function MirrorInventory() {
  const { data } = useCan({ resource: "catalog", action: "list" });
  if (!data) return null;
  return data.can ? <SyncStatus /> : <MirrorSetup />;
}

function SyncStatus() {
  const t = useTranslate();
  const compact = useMediaQuery("(max-width: 48em)");
  const { href, search } = useConsoleLocation();
  const scope = operationsScope(search);
  const query = useListQuery({ filters });
  const state = query.select("grouped_state"), q = query.search;
  const [overview, setOverview] = useState<FleetOverview | null>(null);
  const fetch = useCallback((page: PageQuery) => listMirrorInventory({ ...page, ...scope, grouped_state: state, q, sort: "priority" }),
    [scope.source_id, scope.runtime_id, state, q]);
  const list = useConsolePagedList({ fetch, pageSize: 12, page: query.page, onPageChange: query.setPage, filtered: query.isFiltered });
  const copying = list.items.some(item => item.grouped_state === "copying" || item.sync?.phase === "copying");
  const refresh = useCallback(async () => {
    const [next] = await Promise.all([
      getFleetOverview(scope),
      list.reload(),
    ]);
    setOverview(next);
  }, [scope.source_id, scope.runtime_id, list.reload]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, copying ? 5000 : 15000);
    return () => window.clearInterval(timer);
  }, [copying, refresh]);
  useEffect(() => { if (!list.loading) restoreMirrorPosition(href); }, [href, list.loading]);
  if (list.accessDenied) return <ForbiddenState reason="metadata:read" />;
  const runtime = overview?.runtime;
  const runtimeText = !runtime ? t("sync.runtimeUnknown")
    : runtime.online ? t("sync.runtimeOnline")
    : t("sync.runtimeOffline", { time: runtime.valid_until ?? "" });
  return <PageChrome title={t("sync.title")} description={t("sync.help")} fill={!compact}
    tabs={<OperationsNavigation view="overview" scope={scope} />}
    actions={<HeaderActions navigation={<Button size="sm" variant="light" onClick={() => void refresh()}>{t("common.refresh")}</Button>} />}
    toolbar={compact ? undefined : <ListToolbar query={query} searchPlaceholder={t("fleet.searchMirrors")} />}>
    {compact && <ListToolbar query={query} searchPlaceholder={t("fleet.searchMirrors")} />}
    <Stack gap="md">
      {overview && overview.mirror_count === 0 && !scope.runtime_id && <CdcGuide sid={scope.source_id} />}
      <Text size="sm" role="status">{runtimeText}</Text>
      {overview && <Group gap="xs" role="group" aria-label={t("fleet.stateFilter")}>
        {FLEET_STATES.map(value => <Button key={value} size="xs" variant={state === value ? "light" : "subtle"}
          aria-pressed={state === value} onClick={() => query.setFilter("grouped_state", state === value ? "" : value)}>
          {t(`fleet.state.${value}`)} {overview.states[value].count}
        </Button>)}
      </Group>}
      <div className={classes.inventory}>
        <ListTable embedded={compact} list={list} columnCount={5} minWidth={0} emptyMessage={t("fleet.empty")} onClearFilters={query.clear}
          head={<Table.Tr>{["table", "phase", "progress", "dataThrough", "changes"].map(column =>
            <Table.Th key={column}>{t(`sync.column.${column}`)}</Table.Th>)}</Table.Tr>}>
          {list.items.map(mirror => <InventoryRow key={mirror.id} mirror={mirror} origin={href} />)}
        </ListTable>
      </div>
    </Stack>
  </PageChrome>;
}

export function InventoryRow({ mirror, origin }: { mirror: InventoryMirror; attention?: boolean; origin: string }) {
  const t = useTranslate();
  const sync = mirror.sync;
  return <Table.Tr>
    <Table.Td data-column="table"><ConsoleLink href={mirrorDetailHref(mirror.id, origin)} data-mirror-return={mirror.id}
      onClick={event => rememberMirrorPosition(origin, event.currentTarget)}>{mirror.qualified_table}</ConsoleLink>
      <Text size="xs" c="dimmed">{mirror.source_name}</Text></Table.Td>
    <Table.Td data-column="phase">
      <Badge variant="light" color={{ synchronizing: "green", copying: "blue", attention: "orange", stopped: "gray" }[mirror.grouped_state]}>
        {t("fleet.state." + mirror.grouped_state)}
      </Badge>
    </Table.Td>
    <Table.Td data-column="progress"><Text size="sm">{syncProgressText(sync, t)}</Text>
      {sync?.source_stalled && <Text size="xs" c="dimmed">{t("sync.dba")}</Text>}</Table.Td>
    <Table.Td data-column="dataThrough"><Text size="sm">{sync?.data_through && !sync.stale && sync.data_through_supported
      ? <Instant value={sync.data_through} /> : dataThroughText(sync, t)}</Text></Table.Td>
    <Table.Td data-column="changes">{sync?.changes_24h?.toLocaleString() ?? "—"}</Table.Td>
  </Table.Tr>;
}
