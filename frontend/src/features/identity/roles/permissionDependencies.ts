export const PERMISSION_DEPENDENCIES: Record<string, readonly string[]> = {
  "entity:write_assigned": ["entity:read"],
  "entity:create": ["entity:write_assigned", "entity:read"],
};

export function withPermissionDependencies(selected: readonly string[]): string[] {
  const next = new Set(selected);
  let changed = true;
  while (changed) {
    changed = false;
    for (const key of [...next]) {
      for (const dep of PERMISSION_DEPENDENCIES[key] ?? []) {
        if (!next.has(dep)) {
          next.add(dep);
          changed = true;
        }
      }
    }
  }
  return [...next];
}

export function dependentsToRemove(
  selected: readonly string[],
  removing: readonly string[],
): string[] {
  const chosen = new Set(selected);
  const drop = new Set(removing);
  let changed = true;
  while (changed) {
    changed = false;
    for (const key of [...chosen]) {
      if (drop.has(key)) continue;
      const deps = PERMISSION_DEPENDENCIES[key] ?? [];
      if (deps.some((dep) => drop.has(dep) || !chosen.has(dep))) {
        drop.add(key);
        changed = true;
      }
    }
  }
  return [...drop].filter((key) => chosen.has(key) && !removing.includes(key));
}

export function canCreateEntity(permissions: readonly string[]): boolean {
  if (permissions.includes("entity:write")) return true;
  return (
    permissions.includes("entity:read") &&
    permissions.includes("entity:write_assigned") &&
    permissions.includes("entity:create")
  );
}
