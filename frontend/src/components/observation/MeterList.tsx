"use client";

import classes from "./observation.module.css";

export type MeterTone = "info" | "warning" | "danger";

export type MeterItem = {
  id: string;
  label: string;
  valueLabel: string;
  ratio: number;
  tone?: MeterTone;
};

export type MeterListProps = {
  items: MeterItem[];
  dividedTop?: boolean;
};

function fillToneClass(tone: MeterTone | undefined): string {
  if (tone === "danger") return `${classes.meterFill} ${classes.bgDanger}`;
  if (tone === "warning") return `${classes.meterFill} ${classes.bgWarning}`;
  return classes.meterFill;
}

export function MeterList({ items, dividedTop = false }: MeterListProps) {
  const listClass = dividedTop
    ? `${classes.meterList} ${classes.archetypeDivider}`
    : classes.meterList;

  return (
    <div className={listClass}>
      {items.map((item) => {
        const pct = Math.max(0, Math.min(100, item.ratio * 100));
        return (
          <div key={item.id} className={classes.meterItem}>
            <div className={classes.meterHeader}>
              <span className={classes.meterLabel} title={item.label}>
                {item.label}
              </span>
              <span className={classes.meterValue}>{item.valueLabel}</span>
            </div>
            <div className={classes.meterTrack}>
              <div
                className={fillToneClass(item.tone)}
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}
