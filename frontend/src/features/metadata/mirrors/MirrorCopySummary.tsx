"use client";

import { useId } from "react";
import { Progress, Stack, Text, Tooltip } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { DisplayField } from "@/components/display/DisplayField";
import { Instant } from "@/components/display/Instant";
import { StatusBadge } from "@/components/display/StatusBadge";
import { useSessionStore } from "@/providers/session-store";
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

function formatCompactCount(value: number) {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value >= 10_000_000 ? 0 : 1)}M`;
  if (value >= 10_000) return `${Math.round(value / 1_000)}k`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return value.toLocaleString();
}

function formatHourTick(iso: string, timeZone?: string | null, locale?: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return new Intl.DateTimeFormat(locale || undefined, {
      timeZone: timeZone || undefined,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(date);
  } catch {
    return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hour12: false }).format(date);
  }
}

function formatHourRange(iso: string, timeZone?: string | null, locale?: string) {
  const start = new Date(iso);
  if (Number.isNaN(start.getTime())) return iso;
  const end = new Date(start.getTime() + 3_600_000);
  try {
    const startText = new Intl.DateTimeFormat(locale || undefined, {
      timeZone: timeZone || undefined,
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(start);
    const endText = new Intl.DateTimeFormat(locale || undefined, {
      timeZone: timeZone || undefined,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(end);
    return `${startText}–${endText}`;
  } catch {
    return `${start.toISOString().slice(5, 16).replace("T", " ")}–${end.toISOString().slice(11, 16)}`;
  }
}

const HOUR_TICK_INDICES = new Set([0, 6, 12, 18, 23]);
const CHART_W = 1000;
const CHART_H = 100;
const CHART_PAD_TOP = 8;
const CHART_PAD_BOTTOM = 2;

type CurvePoint = { x: number; y: number };

/** Monotone cubic Hermite spline (Fritsch-Carlson) so curves never overshoot below zero or above peaks. */
function buildCurvePath(points: CurvePoint[]) {
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  const n = points.length;
  const dx: number[] = [];
  const dy: number[] = [];
  const m: number[] = [];
  for (let i = 0; i < n - 1; i++) {
    dx.push(points[i + 1].x - points[i].x);
    dy.push(points[i + 1].y - points[i].y);
    m.push(dx[i] === 0 ? 0 : dy[i] / dx[i]);
  }
  const tangents = new Array<number>(n).fill(0);
  tangents[0] = m[0];
  tangents[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) {
    if (m[i - 1] * m[i] <= 0) {
      tangents[i] = 0;
    } else {
      tangents[i] = (m[i - 1] + m[i]) / 2;
    }
  }
  for (let i = 0; i < n - 1; i++) {
    if (Math.abs(m[i]) < 1e-6) {
      tangents[i] = 0;
      tangents[i + 1] = 0;
    } else {
      const a = tangents[i] / m[i];
      const b = tangents[i + 1] / m[i];
      const h = Math.hypot(a, b);
      if (h > 3) {
        const t = 3 / h;
        tangents[i] = t * a * m[i];
        tangents[i + 1] = t * b * m[i];
      }
    }
  }
  let d = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < n - 1; i++) {
    const step = dx[i] / 3;
    const cp1x = points[i].x + step;
    const cp1y = points[i].y + tangents[i] * step;
    const cp2x = points[i + 1].x - step;
    const cp2y = points[i + 1].y - tangents[i + 1] * step;
    d += ` C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)}, ${cp2x.toFixed(2)} ${cp2y.toFixed(2)}, ${points[i + 1].x.toFixed(2)} ${points[i + 1].y.toFixed(2)}`;
  }
  return d;
}

function buildAreaPath(points: CurvePoint[], curvePath: string, baselineY: number) {
  if (points.length === 0 || !curvePath) return "";
  const first = points[0];
  const last = points[points.length - 1];
  return `${curvePath} L ${last.x.toFixed(2)} ${baselineY.toFixed(2)} L ${first.x.toFixed(2)} ${baselineY.toFixed(2)} Z`;
}

function HourChart({ hours, observedAt }: { hours: { at: string; changes: number }[]; observedAt: string | null }) {
  const t = useTranslate();
  const timeZone = useSessionStore(s => s.user?.display_timezone ?? null);
  const locale = useSessionStore(s => s.user?.locale);
  const series = hourBuckets(hours, observedAt);
  const total = series.reduce((sum, hour) => sum + hour.changes, 0);
  const peak = Math.max(0, ...series.map(hour => hour.changes));
  const scaleMax = Math.max(1, peak);
  const hasData = total > 0;
  const baselineY = CHART_H - CHART_PAD_BOTTOM;
  const plotH = baselineY - CHART_PAD_TOP;
  const points: CurvePoint[] = series.map((hour, index) => ({
    x: series.length > 0 ? ((index + 0.5) / series.length) * CHART_W : 0,
    y: hasData ? baselineY - (hour.changes / scaleMax) * plotH : baselineY,
  }));
  const curvePath = buildCurvePath(points);
  const areaPath = hasData ? buildAreaPath(points, curvePath, baselineY) : "";
  const gradientId = useId();
  return (
    <div className={styles.hourCard} aria-label={t("sync.hours")}>
      <div className={styles.hourHeader}>
        <Text size="sm" fw={500}>{t("sync.hours")}</Text>
        <Text size="xs" c="dimmed" className={styles.hourSummary}>
          {hasData
            ? t("sync.hoursTotal", { total: total.toLocaleString(), peak: peak.toLocaleString() })
            : t("sync.hoursEmpty")}
        </Text>
      </div>
      <div className={styles.hourBody}>
        <div className={styles.hourAxis} aria-hidden="true">
          <span>{hasData ? formatCompactCount(scaleMax) : ""}</span>
          <span>{hasData && scaleMax >= 2 ? formatCompactCount(Math.round(scaleMax / 2)) : ""}</span>
          <span>0</span>
        </div>
        <div className={styles.hourPlotWrap}>
          <div className={styles.hours} data-empty-series={!hasData || undefined}>
            <div className={styles.hourGrid} aria-hidden="true">
              <span />
              <span />
            </div>
            <svg
              className={styles.hourSvg}
              viewBox={`0 0 ${CHART_W} ${CHART_H}`}
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              {hasData && (
                <defs>
                  <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--mantine-primary-color-filled)" stopOpacity="0.22" />
                    <stop offset="100%" stopColor="var(--mantine-primary-color-filled)" stopOpacity="0.01" />
                  </linearGradient>
                </defs>
              )}
              {hasData && <path d={areaPath} fill={`url(#${gradientId})`} className={styles.hourArea} />}
              <path
                d={curvePath}
                fill="none"
                className={styles.hourLine}
                data-empty={!hasData || undefined}
                vectorEffect="non-scaling-stroke"
              />
            </svg>
            {series.map((hour, index) => {
              const range = formatHourRange(hour.at, timeZone, locale);
              const count = hour.changes.toLocaleString();
              const isEmpty = hour.changes === 0;
              const isPeak = hasData && hour.changes === peak;
              const yPct = (points[index].y / CHART_H) * 100;
              return (
                <Tooltip
                  key={hour.at}
                  withArrow
                  openDelay={60}
                  position="top"
                  label={
                    <div className={styles.hourTooltip}>
                      <span className={styles.hourTooltipTime}>{range}</span>
                      <span className={styles.hourTooltipValue}>{count}</span>
                    </div>
                  }
                >
                  <button
                    type="button"
                    className={styles.hourSlot}
                    aria-label={`${range}: ${count}`}
                    data-hour={hour.at}
                    data-changes={hour.changes}
                  >
                    <span className={styles.hourGuide} aria-hidden="true" />
                    <span
                      className={styles.hourDot}
                      data-empty={isEmpty || undefined}
                      data-peak={isPeak || undefined}
                      style={{ top: `${yPct}%` }}
                      aria-hidden="true"
                    />
                  </button>
                </Tooltip>
              );
            })}
          </div>
          {series.length === 24 && (
            <div className={styles.hourLabels} aria-hidden="true">
              {series.map((hour, index) => (
                <span
                  key={hour.at}
                  data-tick={HOUR_TICK_INDICES.has(index) ? (index === 0 ? "start" : index === 23 ? "end" : "mid") : undefined}
                >
                  {HOUR_TICK_INDICES.has(index) ? formatHourTick(hour.at, timeZone, locale) : ""}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
