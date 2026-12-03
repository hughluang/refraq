"use client";

import classes from "./observation.module.css";

export type StatTone = "neutral" | "danger" | "warning" | "running";

export type StatCell = {
  id: string;
  label: string;
  value: string | number;
  unit?: string;
  tone?: StatTone;
};

export type StatStripProps = {
  items: StatCell[];
  hero?: boolean;
  standalone?: boolean;
};

function valueToneClass(tone: StatTone | undefined): string {
  if (tone === "danger") return classes.toneDanger;
  if (tone === "warning") return classes.toneWarning;
  if (tone === "running") return classes.toneRunning;
  return "";
}

export function StatStrip({
  items,
  hero = false,
  standalone = false,
}: StatStripProps) {
  const stripClass = standalone
    ? `${classes.statStrip} ${classes.statStripSingle}`
    : classes.statStrip;

  return (
    <div className={stripClass}>
      {items.slice(0, 4).map((item) => {
        const valueClass = [
          classes.statValue,
          hero ? classes.statValueHero : "",
          valueToneClass(item.tone),
        ]
          .filter(Boolean)
          .join(" ");

        return (
          <div key={item.id} className={classes.statCell}>
            <div className={valueClass}>
              {item.value}
              {item.unit ? (
                <span className={classes.statUnit}>{item.unit}</span>
              ) : null}
            </div>
            <div className={classes.statLabel} title={item.label}>
              {item.label}
            </div>
          </div>
        );
      })}
    </div>
  );
}
