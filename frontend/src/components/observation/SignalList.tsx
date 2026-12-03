"use client";

import type { ReactNode } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";

import classes from "./observation.module.css";

export type SignalTone = "neutral" | "danger" | "warning" | "running" | "info";

export type SignalRow = {
  id: string;
  label: string;
  href?: string | null;
  tone?: SignalTone;
  icon?: ReactNode;
  reason?: string | null;
  meta?: string | null;
};

export type SignalListProps = {
  items: SignalRow[];
  maxRows?: number;
  footerHref?: string | null;
  footerLabel?: string;
  dividedTop?: boolean;
};

function dotClass(tone: SignalTone | undefined): string {
  if (tone === "danger") return `${classes.signalDot} ${classes.bgDanger}`;
  if (tone === "warning") return `${classes.signalDot} ${classes.bgWarning}`;
  if (tone === "running") return `${classes.signalDot} ${classes.bgRunning}`;
  if (tone === "info") return `${classes.signalDot} ${classes.bgInfo}`;
  return `${classes.signalDot} ${classes.bgNeutral}`;
}

export function SignalList({
  items,
  maxRows,
  footerHref,
  footerLabel,
  dividedTop = false,
}: SignalListProps) {
  const limit = maxRows && maxRows > 0 ? maxRows : items.length;
  const visible = items.slice(0, limit);
  const truncated = items.length > visible.length;
  const wrapClass = dividedTop
    ? `${classes.signalList} ${classes.archetypeDivider}`
    : classes.signalList;

  return (
    <div className={wrapClass}>
      {visible.map((row) => (
        <div key={row.id} className={classes.signalRow}>
          {row.icon ? row.icon : <span className={dotClass(row.tone)} />}
          <span className={classes.signalPrimary} title={row.label}>
            {row.href ? (
              <ConsoleLink href={row.href}>{row.label}</ConsoleLink>
            ) : (
              row.label
            )}
          </span>
          {row.reason ? (
            <span className={classes.signalMeta}>{row.reason}</span>
          ) : null}
          {row.meta ? (
            <span className={classes.signalMeta}>{row.meta}</span>
          ) : null}
        </div>
      ))}
      {truncated && footerHref && footerLabel ? (
        <div className={classes.signalFooter}>
          <ConsoleLink href={footerHref}>{footerLabel}</ConsoleLink>
        </div>
      ) : null}
    </div>
  );
}
