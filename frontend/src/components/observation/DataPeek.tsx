"use client";

import classes from "./observation.module.css";

export type DataPeekColumn = {
  key: string;
  label: string;
};

export type DataPeekProps = {
  columns: DataPeekColumn[];
  rows: Array<Record<string, unknown>>;
};

function colTierClass(index: number): string {
  if (index === 2 || index === 3) return classes.peekColTier3;
  if (index >= 4) return classes.peekColTier4;
  return "";
}

function formatCell(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "object") return JSON.stringify(val);
  return String(val);
}

export function DataPeek({ columns, rows }: DataPeekProps) {
  const cols = columns.slice(0, 5);

  return (
    <div className={classes.peekScroll}>
      <table className={classes.peekTable}>
        <thead>
          <tr>
            {cols.map((col, idx) => (
              <th
                key={col.key}
                className={`${classes.peekTh} ${colTierClass(idx)}`}
                title={col.label}
              >
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIdx) => (
            <tr key={rowIdx}>
              {cols.map((col, colIdx) => {
                const text = formatCell(row[col.key]);
                return (
                  <td
                    key={col.key}
                    className={`${classes.peekTd} ${colTierClass(colIdx)}`}
                    title={text}
                  >
                    {text}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
