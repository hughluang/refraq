"use client";

import { Anchor, Button, Checkbox, Drawer, Group, Stack, Table, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { apiClient } from "@/lib/api";
import type { CatalogObject } from "../sources/types";
import { setCatalogMirrorEnabled } from "../catalog/api/catalog";
import { SourceConnection } from "./setup/SourceConnection";
import { mirrorDetailHref } from "./mirrorNavigation";
import { operationsHref } from "./OperationsNavigation";
import { SiteReadyHint } from "./SiteReadyHint";
import { useMirrorService } from "./ServiceStatus";
import { MIRROR_STATUSES } from "./types";
import { SyncResults, type BatchResult, type Selection } from "./SyncResults";
import classes from "./setup/MirrorSetup.module.css";

function StartDrawer({ sid, selection, close, onAccepted }: {
  sid: string; selection: Selection[]; close: () => void; onAccepted: (ids: string[]) => void;
}) {
  const t = useTranslate();
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState(selection);
  const [results, setResults] = useState<BatchResult[]>([]);
  const [tracking, setTracking] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function start() {
    if (busy || pending.current) return;
    setBusy(true);
    const controller = new AbortController();
    pending.current = controller;
    try {
      const { items } = await apiClient<{ items: BatchResult[] }>("/sources/" + encodeURIComponent(sid) + "/mirror-batch", {
        method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ object_ids: review.map(row => row.id), enabled: true }),
      });
      if (controller.signal.aborted) return;
      setResults(prev => [...prev.filter(row => row.ok), ...items]);
      setTracking(true);
      onAccepted(items.filter(row => row.ok).map(row => row.object_id));
    } catch (e) {
      if (!controller.signal.aborted) presentProblemNotification(t, e);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      pending.current = null;
    }
  }
  return <Drawer opened position="right" size="lg" title={tracking ? t("cdc.guide.status") : t("cdc.selection", { count: review.length })}
    onClose={() => { if (!busy) close(); }} closeButtonProps={{ "aria-label": t("mirrors.closeDrawer") }}>
    <Stack gap="md" className={classes.setup}>
      {tracking ? <>
        <SyncResults sid={sid} selection={selection} results={results} retry={failed => { setReview(failed); setTracking(false); }} />
        <Group>
          <Button variant="default" onClick={close}>{t("form.dialog.close")}</Button>
          <Button component={ConsoleLink} href={operationsHref("overview", { source_id: sid })}>{t("sync.title")}</Button>
        </Group>
      </> : <fieldset className={classes.fields} disabled={busy}>
        <details open={review.length <= 3}>
          <summary>{t("cdc.chosen", { count: review.length })}</summary>
          <Stack gap={4} mah={200} style={{ overflow: "auto" }}>
            {review.map(row => <Text size="sm" key={row.id}>{row.name}</Text>)}
          </Stack>
        </details>
        <SourceConnection sid={sid} tables={review.map(row => row.name)} readyAction={
          <Button size="sm" loading={busy} onClick={() => void start()}>{t("cdc.start", { count: review.length })}</Button>
        } />
      </fieldset>}
    </Stack>
  </Drawer>;
}

export function useCatalogSync(sid: string | null, rows: CatalogObject[], reload: () => Promise<void>) {
  const t = useTranslate();
  const { href } = useConsoleLocation();
  const { sync_ready, refresh } = useMirrorService(Boolean(sid));
  const writer = useCan({ resource: "mirrors", action: "edit" }).data?.can;
  const [selected, setSelected] = useState<Selection[]>([]);
  const [starting, setStarting] = useState<Selection[]>();
  const [stop, setStop] = useState<Selection>();
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => {
    setSelected([]);
    setStarting(undefined);
    setStop(undefined);
    setBusy(false);
    return () => pending.current?.abort();
  }, [sid, writer]);
  useEffect(() => {
    if (!sync_ready) {
      setSelected([]);
      setStarting(undefined);
    }
  }, [sync_ready]);
  const writable = !!(sid && writer);
  const canStart = (row: CatalogObject) => !!(writable && sync_ready && sid === row.source_id && row.mirror?.can_enable
    && !row.mirror.enabled && !row.mirror.deletion_pending);
  const entry = (row: CatalogObject) => ({ id: row.id, name: [row.schema_name, row.name].filter(Boolean).join(".") });
  const has = (id: string) => selected.some(item => item.id === id);
  const eligible = rows.filter(canStart);
  const some = eligible.some(row => has(row.id));
  const all = eligible.length > 0 && eligible.every(row => has(row.id));
  async function disable() {
    if (!stop || busy || !writable) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    try {
      await setCatalogMirrorEnabled(stop.id, false, controller.signal);
      if (!controller.signal.aborted) { setStop(undefined); void reload(); }
    } catch (e) { if (!controller.signal.aborted) presentProblemNotification(t, e); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }
  return {
    header: <Table.Th>
      <Group gap="xs" wrap="nowrap">
        {eligible.length > 0 && <Checkbox size="xs" checked={all} indeterminate={some && !all} aria-label={t("cdc.selectPage")}
          onChange={() => setSelected(prev => all ? prev.filter(row => !eligible.some(r => r.id === row.id))
            : [...prev, ...eligible.filter(row => !has(row.id)).map(entry)].slice(0, 100))} />}
        {t("mirrors.synchronization")}
      </Group>
    </Table.Th>,
    cell(row: CatalogObject) {
      const setting = row.mirror;
      if (!setting || row.source_id !== sid) return <Table.Td>—</Table.Td>;
      const status = MIRROR_STATUSES.find(s => s === setting.status) ?? (setting.enabled ? "waiting" : "disabled");
      return <Table.Td><Group gap="xs" wrap="nowrap">
        {canStart(row) && <Checkbox size="xs" checked={has(row.id)} disabled={selected.length >= 100 && !has(row.id)}
          aria-label={t("cdc.select", { table: entry(row).name })}
          onChange={() => setSelected(prev => has(row.id) ? prev.filter(item => item.id !== row.id) : [...prev, entry(row)])} />}
        {setting.mirror_id
          ? <Anchor size="sm" component={ConsoleLink} href={mirrorDetailHref(setting.mirror_id, href)}>{t("mirrors.status." + status)}</Anchor>
          : setting.enabled && <Text size="sm">{t("mirrors.status." + status)}</Text>}
        {writable && !sync_ready && setting.can_enable && !setting.enabled && !setting.deletion_pending
          ? <Button size="compact-xs" variant="light" disabled>{t(setting.mirror_id ? "cdc.resume" : "cdc.sync")}</Button>
          : canStart(row) ? <Button size="compact-xs" variant="light" onClick={() => setStarting([entry(row)])}>
          {t(setting.mirror_id ? "cdc.resume" : "cdc.sync")}
        </Button> : setting.enabled && writable && setting.can_disable
          ? <Button size="compact-xs" variant="subtle" onClick={() => setStop(entry(row))}>{t("mirrors.disable")}</Button>
          : !setting.mirror_id && !setting.enabled && <Text size="xs" c="dimmed">{t("mirrors.status.disabled")}</Text>}
      </Group></Table.Td>;
    },
    action: <>
      {!sync_ready && writable && <SiteReadyHint />}
      {writable && selected.length > 0 && <>
        <Button size="sm" onClick={() => setStarting(selected)}>{t("cdc.reviewTables", { count: selected.length })}</Button>
        <Button size="sm" variant="subtle" onClick={() => setSelected([])}>{t("cdc.clear")}</Button>
      </>}
    </>,
    dialogs: writable && sid && <>
      {starting && <StartDrawer sid={sid} selection={starting} close={() => setStarting(undefined)}
        onAccepted={ids => { refresh(); setSelected(prev => prev.filter(item => !ids.includes(item.id))); void reload(); }} />}
      <ConfirmActionModal opened={!!stop} onClose={() => setStop(undefined)} onConfirm={() => void disable()} loading={busy}
        title={t("mirrors.disable")} body={t("mirrors.impact.disable", { table: stop?.name })} />
    </>,
  };
}
