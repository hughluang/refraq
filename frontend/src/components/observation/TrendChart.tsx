"use client";

import { useMemo, useState } from "react";

import classes from "./observation.module.css";

export type TrendPoint = {
  ts: string;
  value: number | null;
};

export type TrendSeries = {
  id: string;
  label: string;
  tone?: "primary" | "info" | "danger";
  points: TrendPoint[];
  unit?: string;
};

export type TrendChartProps = {
  series: TrendSeries[];
  yMax?: number;
  dividedTop?: boolean;
};

const SVG_W = 480;
const SVG_H = 120;
const PAD_L = 28;
const PAD_R = 8;
const PAD_T = 8;
const PAD_B = 16;

function strokeColor(tone: TrendSeries["tone"]): string {
  if (tone === "info") return "var(--refraq-tone-info)";
  if (tone === "danger") return "var(--refraq-tone-danger)";
  return "var(--mantine-primary-color-filled)";
}

function buildSegments(
  points: TrendPoint[],
  maxV: number,
): string[] {
  const innerW = SVG_W - PAD_L - PAD_R;
  const innerH = SVG_H - PAD_T - PAD_B;
  const n = points.length;
  if (n === 0) return [];
  const denom = Math.max(1, n - 1);

  const paths: string[] = [];
  let current: string[] = [];

  for (let i = 0; i < n; i += 1) {
    const pt = points[i];
    if (pt.value === null || Number.isNaN(pt.value)) {
      if (current.length > 0) {
        paths.push(current.join(" "));
        current = [];
      }
      continue;
    }
    const x = PAD_L + (i / denom) * innerW;
    const clamped = Math.max(0, Math.min(maxV, pt.value));
    const y = PAD_T + innerH - (clamped / maxV) * innerH;
    const cmd = current.length === 0 ? "M" : "L";
    current.push(`${cmd}${x.toFixed(1)},${y.toFixed(1)}`);
  }
  if (current.length > 0) {
    paths.push(current.join(" "));
  }
  return paths;
}

export function TrendChart({
  series,
  yMax,
  dividedTop = false,
}: TrendChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const computedMax = useMemo(() => {
    if (yMax && yMax > 0) return yMax;
    let peak = 0;
    for (const s of series) {
      for (const p of s.points) {
        if (p.value !== null && p.value > peak) peak = p.value;
      }
    }
    return peak > 0 ? peak * 1.15 : 100;
  }, [series, yMax]);

  const count = series[0]?.points.length ?? 0;
  const wrapClass = dividedTop
    ? `${classes.chartWrap} ${classes.archetypeDivider}`
    : classes.chartWrap;

  const hoverSummary = useMemo(() => {
    if (hoverIdx === null) return null;
    const ts = series[0]?.points[hoverIdx]?.ts ?? "";
    const parts = series
      .map((s) => {
        const val = s.points[hoverIdx]?.value;
        const formatted =
          val === null || val === undefined ? "—" : `${val}${s.unit ?? ""}`;
        return `${s.label}: ${formatted}`;
      })
      .join(" · ");
    return ts ? `${ts} · ${parts}` : parts;
  }, [hoverIdx, series]);

  return (
    <div className={wrapClass}>
      <div className={classes.chartLegend}>
        <div className={classes.chartLegendItems}>
          {series.map((s) => (
            <span key={s.id} className={classes.chartLegendItem}>
              <span
                className={classes.chartSwatch}
                style={{ background: strokeColor(s.tone) }}
              />
              <span>{s.label}</span>
            </span>
          ))}
        </div>
        {hoverSummary ? <span>{hoverSummary}</span> : null}
      </div>

      <div className={classes.chartSvgBox}>
        <svg
          className={classes.chartSvg}
          viewBox={`0 0 ${SVG_W} ${SVG_H}`}
          preserveAspectRatio="none"
          onMouseLeave={() => setHoverIdx(null)}
          onMouseMove={(event) => {
            if (count <= 1) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const relX =
              ((event.clientX - rect.left) / Math.max(1, rect.width)) * SVG_W;
            const norm = (relX - PAD_L) / (SVG_W - PAD_L - PAD_R);
            const idx = Math.max(
              0,
              Math.min(count - 1, Math.round(norm * (count - 1))),
            );
            setHoverIdx(idx);
          }}
        >
          {[0, 0.5, 1].map((frac) => {
            const innerH = SVG_H - PAD_T - PAD_B;
            const y = PAD_T + innerH * (1 - frac);
            const label = Math.round(computedMax * frac);
            return (
              <g key={frac}>
                <line
                  x1={PAD_L}
                  y1={y}
                  x2={SVG_W - PAD_R}
                  y2={y}
                  stroke="var(--mantine-color-default-border)"
                  strokeWidth={0.75}
                />
                <text
                  x={PAD_L - 4}
                  y={y + 3}
                  textAnchor="end"
                  fontSize="9"
                  fill="var(--mantine-color-dimmed)"
                  className={classes.chartYLabel}
                >
                  {label}
                </text>
              </g>
            );
          })}

          {series.map((s) => {
            const segs = buildSegments(s.points, computedMax);
            const color = strokeColor(s.tone);
            return segs.map((d, idx) => (
              <path
                key={`${s.id}-${idx}`}
                d={d}
                fill="none"
                stroke={color}
                strokeWidth={1.75}
                vectorEffect="non-scaling-stroke"
              />
            ));
          })}

          {hoverIdx !== null && count > 1 ? (
            <line
              x1={
                PAD_L +
                (hoverIdx / Math.max(1, count - 1)) * (SVG_W - PAD_L - PAD_R)
              }
              y1={PAD_T}
              x2={
                PAD_L +
                (hoverIdx / Math.max(1, count - 1)) * (SVG_W - PAD_L - PAD_R)
              }
              y2={SVG_H - PAD_B}
              stroke="var(--mantine-color-dimmed)"
              strokeDasharray="2 2"
              strokeWidth={1}
            />
          ) : null}
        </svg>
      </div>
    </div>
  );
}
