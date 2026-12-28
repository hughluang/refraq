import { Button, Group, Progress, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { AlertIcon, CheckIcon, ClockIcon } from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { apiClient } from "@/lib/api";
import { mirrorDetailHref } from "./mirrorNavigation";
import { SyncSteps } from "./CdcGuide";
import { syncProgressText } from "./syncView";
import type { Mirror, MirrorSync } from "./types";

export type Selection = { id: string; name: string };
type Reference = { object_id: string; mirror_id: string; operation_id: string };
export type BatchResult = (Reference & { ok: true }) | { object_id: string; ok: false; code: string };
type Observation = Reference & {
  status: Mirror["status"]; state: "pending" | "applied" | "superseded"; published: boolean;
  scan_percent: number | null; waiting_for: string | null; sync?: MirrorSync | null;
};

export function SyncResults({ sid, selection, results, retry }: {
  sid: string; selection: Selection[]; results: BatchResult[]; retry: (failed: Selection[]) => void;
}) {
  const t = useTranslate();
  const { href } = useConsoleLocation();
  const [progress, setProgress] = useState<Observation[]>([]);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const items = results.flatMap(r => r.ok && r.mirror_id && r.operation_id
      ? [{ object_id: r.object_id, mirror_id: r.mirror_id, operation_id: r.operation_id }] : []);
    if (!items.length) return;
    const controller = new AbortController();
    let timer: number;
    async function update() {
      if (!document.hidden) {
        try {
          const data = await apiClient<{ items: Observation[] }>("/sources/" + encodeURIComponent(sid) + "/mirror-batch/progress", {
            method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items }),
          });
          if (controller.signal.aborted) return;
          setProgress(data.items);
          setError(false);
          if (data.items.every(row => row.state !== "pending")) return;
        } catch {
          if (!controller.signal.aborted) setError(true);
          return;
        }
      }
      timer = window.setTimeout(update, 5000);
    }
    void update();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [attempt, sid, results]);

  const rejected = selection.filter(row => !results.some(r => r.object_id === row.id && r.ok));
  const count = results.filter(r => r.ok).length;
  return <Stack gap="sm">
    <SyncSteps current="status" />
    <Text role="status" size="sm">{t("cdc.batchResult", { count, total: selection.length,
      published: count && !progress.length ? "…" : progress.filter(row => row.published).length })}</Text>
    {error && <Button size="xs" variant="default" onClick={() => setAttempt(v => v + 1)}>{t("cdc.retryStatus")}</Button>}
    {selection.map(row => {
      const receipt = results.find(item => item.object_id === row.id);
      const item = receipt?.ok ? progress.find(p => p.operation_id === receipt.operation_id && p.object_id === row.id) : undefined;
      const status = !receipt?.ok ? "cdc.rejected" : !item ? "mirrors.accepted"
        : item.state === "superseded" ? "cdc.superseded" : item.published ? "cdc.published"
        : "mirrors.status." + item.status;
      const percent = item?.sync?.phase === "copying" && item.sync.total
        ? Math.min(100, Math.round((item.sync.written ?? 0) / item.sync.total * 100))
        : item && item.state === "pending" && item.status === "snapshotting" ? item.scan_percent : null;
      return <Stack key={row.id} gap={4} pt="xs" style={{ borderTop: "1px solid var(--mantine-color-default-border)", overflowWrap: "anywhere" }}>
        <Group justify="space-between" gap="xs">
          {receipt?.ok && receipt.mirror_id
            ? <ConsoleLink href={mirrorDetailHref(receipt.mirror_id, href)}>{row.name}</ConsoleLink>
            : <Text size="sm">{row.name}</Text>}
          <Group gap={4} c={!receipt?.ok || status === "mirrors.status.needs_attention" ? "red" : item && item.published ? "teal" : undefined}>
            {!receipt?.ok || status === "mirrors.status.needs_attention" ? <AlertIcon />
              : item && item.published ? <CheckIcon /> : <ClockIcon />}
            <Text size="sm">{t(status)}</Text>
          </Group>
        </Group>
        {percent != null && <Group gap="sm">
          <Progress flex={1} value={percent} aria-label={row.name} />
          <Text size="xs">{Math.round(percent)}%</Text>
        </Group>}
        {item?.sync && <Text size="xs">{syncProgressText(item.sync, t)}</Text>}
        {item && item.waiting_for && <Text size="xs">{t("cdc.waitingFor", { table: item.waiting_for })}</Text>}
        {receipt && <details style={{ fontSize: "var(--mantine-font-size-xs)", color: "var(--mantine-color-dimmed)" }}><summary style={{ cursor: "pointer" }}>{t("cdc.receipt")}</summary>
          <Text size="xs">{receipt.ok ? receipt.operation_id : receipt.code}</Text>
        </details>}
      </Stack>;
    })}
    {!!rejected.length && <Button variant="light" onClick={() => retry(rejected)}>
      {t("cdc.retryFailed", { count: rejected.length })}
    </Button>}
  </Stack>;
}
