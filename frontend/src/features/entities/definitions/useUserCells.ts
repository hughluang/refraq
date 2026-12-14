"use client";

import type { DataAttribute } from "./accessTypes";
import { useUserLabels } from "@/features/identity/users/useUserLabels";

type Row = Record<string, unknown>;

/** The allow-list must come from the same response as the rows. */
export function useUserCells(
  rows: readonly Row[], fields: readonly DataAttribute[], clearFields?: readonly string[],
) {
  const clear = new Set(clearFields);
  const users = new Set(fields.filter(attr => attr.type === "user" && clear.has(attr.name)).map(attr => attr.name));
  function userId(row: Row, name: string) {
    if (Array.isArray(row.__withheld) && row.__withheld.includes(name)) return;
    const value = row[name];
    return typeof value === "string" && value.trim() ? value : undefined;
  }
  const ids = new Set<string>();
  for (const row of rows) {
    for (const name of users) {
      const id = userId(row, name);
      if (id) ids.add(id);
    }
  }
  const labels = useUserLabels([...ids], rows);
  return (row: Row, attr: DataAttribute) => {
    if (!users.has(attr.name)) return;
    const id = userId(row, attr.name);
    return id ? labels?.get(id) : undefined;
  };
}
