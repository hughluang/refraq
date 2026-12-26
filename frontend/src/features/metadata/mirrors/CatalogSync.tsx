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
import { useMirrorService } from "./ServiceStatus";
import { MIRROR_STATUSES } from "./types";
import classes from "./setup/MirrorSetup.module.css";

type Selection = { id: string; name: string };
type BatchResult = { object_id: string; ok: boolean; operation_id?: string | null; code?: string };

function StartDrawer({ sid, selection, close, onAccepted }: {
  sid: string; selection: Selection[]; close: () => void; onAccepted: (ids: string[]) => void;
}) {
  const t = useTranslate();
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<BatchResult[]>();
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
        body: JSON.stringify({ object_ids: selection.map(row => row.id), enabled: true }),
      });
      if (controller.signal.aborted) return;
      setResults(items);
      onAccepted(items.filter(row => row.ok).map(row => row.object_id));
    } catch (e) {
      if (!controller.signal.aborted) presentProblemNotification(t, e);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
      pending.current = null;
    }
  }
  return <Drawer opened position="right" size="lg" title={t("cdc.selection", { count: selection.length })}
    onClose={() => { if (!busy) close(); }} closeButtonProps={{ "aria-label": t("mirrors.closeDrawer") }}>
    <Stack gap="md" className={classes.setup}>
      <Stack gap={4} mah={200} style={{ overflow: "auto" }}>
        {selection.map(row => {
          const result = results?.find(item => item.object_id === row.id);
          return <Group key={row.id} gap="xs" justify="space-between">
            <Text size="sm">{row.name}</Text>
            {results && <Text size="sm" c={result?.ok ? "teal" : "red"}>
              {result?.ok ? t("mirrors.accepted") : t("cdc.rejected")} {result?.code ?? result?.operation_id}
            </Text>}
          </Group>;
        })}
      </Stack>
      {results ? <>
        <Text role="status" size="sm">{t("cdc.batchResult", { count: results.filter(r => r.ok).length, total: selection.length })}</Text>
        <Group>
          <Button variant="default" onClick={close}>{t("form.dialog.close")}</Button>
          <Button component={ConsoleLink} href={operationsHref("inventory", { source_id: sid })}>{t("fleet.inventory")}</Button>
        </Group>
      </> : <fieldset className={classes.fields} disabled={busy}>
        <SourceConnection sid={sid} tables={selection.map(row => row.name)} readyAction={
          <Button size="sm" loading={busy} onClick={() => void start()}>{t("cdc.start", { count: selection.length })}</Button>
        } />
      </fieldset>}
    </Stack>
  </Drawer>;
}

export function useCatalogSync(sid: string | null, rows: CatalogObject[], reload: () => Promise<void>) {
  const t = useTranslate();
  const { href } = useConsoleLocation();
  const { enabled } = useMirrorService();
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
  }, [sid, enabled, writer]);
  const writable = !!(enabled && sid && writer);
  const canStart = (row: CatalogObject) => !!(writable && sid === row.source_id && row.mirror?.can_enable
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
    enabled,
    header: enabled && <Table.Th>
      <Group gap="xs" wrap="nowrap">
        {eligible.length > 0 && <Checkbox size="xs" checked={all} indeterminate={some && !all} aria-label={t("cdc.selectPage")}
          onChange={() => setSelected(prev => all ? prev.filter(row => !eligible.some(r => r.id === row.id))
            : [...prev, ...eligible.filter(row => !has(row.id)).map(entry)].slice(0, 100))} />}
        {t("mirrors.synchronization")}
      </Group>
    </Table.Th>,
    cell(row: CatalogObject) {
      if (!enabled) return null;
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
        {canStart(row) ? <Button size="compact-xs" variant="light" onClick={() => setStarting([entry(row)])}>
          {t(setting.mirror_id ? "cdc.resume" : "cdc.sync")}
        </Button> : setting.enabled && writable && setting.can_disable
          ? <Button size="compact-xs" variant="subtle" onClick={() => setStop(entry(row))}>{t("mirrors.disable")}</Button>
          : !setting.mirror_id && !setting.enabled && <Text size="xs" c="dimmed">{t("mirrors.status.disabled")}</Text>}
      </Group></Table.Td>;
    },
    action: writable && selected.length > 0 && <>
      <Button size="sm" variant="light" onClick={() => setStarting(selected)}>{t("cdc.selection", { count: selected.length })}</Button>
      <Button size="sm" variant="subtle" onClick={() => setSelected([])}>{t("cdc.clear")}</Button>
    </>,
    dialogs: writable && sid && <>
      {starting && <StartDrawer sid={sid} selection={starting} close={() => setStarting(undefined)}
        onAccepted={ids => { setSelected(prev => prev.filter(item => !ids.includes(item.id))); void reload(); }} />}
      <ConfirmActionModal opened={!!stop} onClose={() => setStop(undefined)} onConfirm={() => void disable()} loading={busy}
        title={t("mirrors.disable")} body={t("mirrors.impact.disable", { table: stop?.name })} />
    </>,
  };
}
