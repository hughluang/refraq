"use client";

import { Progress, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { DisplayField } from "@/components/display/DisplayField";
import { Instant } from "@/components/display/Instant";
import { StatusBadge } from "@/components/display/StatusBadge";
import styles from "./MirrorCopySummary.module.css";
import { dataThroughText, hourBuckets, syncProgressText } from "./syncView";
import type { MirrorDetail } from "./types";

export function MirrorStatusFreshness({ stale, lastSuccessAt, refresh }: {
  stale: boolean; lastSuccessAt: string | null; refresh: () => Promise<void>;
}) {
  return stale ? <StatusBadge tone="warning" labelKey="mirrors.refreshStale"
    freshness={{ updatedAt: lastSuccessAt, onRefresh: () => void refresh() }} /> : null;
}

export function MirrorCopySummary({ mirror }: { mirror: MirrorDetail; origin?: string }) {
  const t = useTranslate();
  const sync = mirror.sync;
  const copying = sync?.phase === "copying" && sync.total;
  const percent = copying ? Math.min(100, Math.round((sync.written ?? 0) / sync.total! * 100)) : null;
  return <Stack gap="sm">
    <Text fw={600}>{syncProgressText(sync, t)}</Text>
    {sync?.stale && <Text size="sm" role="status">{t("sync.expired", { time: sync.observed_at ?? "" })}</Text>}
    {percent != null && <Progress value={percent} aria-label={t("sync.column.progress")} />}
    {sync?.phase === "copying" ? <>
      <DisplayField label={t("sync.written")} value={sync.written?.toLocaleString() ?? "—"} />
      <DisplayField label={t("sync.total")} value={sync.total?.toLocaleString() ?? "—"} />
      <DisplayField label={t("sync.remainingLabel")} value={sync.remaining_seconds == null ? "—" : t("sync.remaining", { minutes: Math.max(1, Math.round(sync.remaining_seconds / 60)) })} />
    </> : <>
      <DisplayField label={t("sync.column.dataThrough")} value={sync?.data_through && sync.data_through_supported && !sync.stale
        ? <Instant value={sync.data_through} /> : dataThroughText(sync, t)} />
      <DisplayField label={t("sync.behindLabel")} value={sync?.pending == null ? "—" : sync.pending.toLocaleString()} />
      <DisplayField label={t("sync.lastChange")} value={<Instant value={sync?.last_change_at ?? null} />} />
      <DisplayField label={t("sync.rows")} value={sync?.row_count?.toLocaleString() ?? "—"} />
    </>}
    {sync && <HourChart hours={sync.hours ?? []} observedAt={sync.observed_at} />}
  </Stack>;
}

function HourChart({ hours, observedAt }: { hours: { at: string; changes: number }[]; observedAt: string | null }) {
  const t = useTranslate();
  const series = hourBuckets(hours, observedAt);
  const total = series.reduce((sum, hour) => sum + hour.changes, 0);
  const max = Math.max(1, ...series.map(hour => hour.changes));
  return <Stack gap={4} aria-label={t("sync.hours")}>
    <Text size="sm">{t("sync.hours")}</Text>
    {total === 0 && <Text size="sm" c="dimmed">{t("sync.hoursEmpty")}</Text>}
    <div className={styles.hours}>
      {series.map(hour => <div key={hour.at} className={styles.hour} data-empty={hour.changes === 0 || undefined}
        title={`${hour.at}: ${hour.changes}`}
        style={hour.changes ? { height: `${Math.max(8, hour.changes / max * 100)}%` } : undefined} />)}
    </div>
    {series.length === 24 && <div className={styles.hourLabels}>
      <span><Instant value={series[0].at} /></span>
      <span><Instant value={series[23].at} /></span>
    </div>}
  </Stack>;
}
