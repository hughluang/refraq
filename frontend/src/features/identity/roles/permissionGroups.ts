import type { PermissionCatalogEntry as Entry } from "@/features/identity/roles/types";

export function groupPermissions(entries: readonly Entry[]) {
  const groups = new Map<string, Entry[]>();
  for (const entry of entries) {
    if (!groups.has(entry.group)) groups.set(entry.group, []);
    groups.get(entry.group)!.push(entry);
  }
  return Array.from(groups, ([id, entries]) => ({ id, entries }));
}

export function validCatalog(entries: Entry[]): boolean {
  if (!Array.isArray(entries) || !entries.length || entries.some((entry) => !entry))
    return false;
  const index = new Map(entries.map((entry) => [entry.key, entry]));
  const visited = new Set<string>();
  const path = new Set<string>();
  function valid(key: string): boolean {
    if (visited.has(key)) return true;
    const entry = index.get(key);
    if (
      !entry ||
      path.has(key) ||
      typeof key !== "string" ||
      !key ||
      !entry.group ||
      typeof entry.group !== "string" ||
      !entry.description ||
      typeof entry.description !== "string" ||
      !["read", "write", "execute", "manage_permissions"].includes(entry.access_level) ||
      !Array.isArray(entry.scope) ||
      !entry.scope.length ||
      !entry.scope.every((s) => typeof s === "string" && s) ||
      !Array.isArray(entry.requires) ||
      ![entry.privileged, entry.data_access, entry.read_preset].every(
        (x) => typeof x === "boolean",
      )
    )
      return false;
    path.add(key);
    if (!entry.requires.every(valid)) return false;
    path.delete(key);
    visited.add(key);
    return true;
  }
  return index.size === entries.length && entries.every((entry) => valid(entry.key));
}
