import type {
  PermissionCatalogEntry as Entry,
  RoleFormValues,
} from "@/features/identity/roles/types";

export function withPermissionDependencies(
  selected: readonly string[],
  catalog: readonly Entry[],
): string[] {
  const next = new Set(selected);
  let changed = true;
  while (changed) {
    changed = false;
    for (const key of [...next]) {
      for (const dep of catalog.find((entry) => entry.key === key)?.requires ?? []) {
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
  catalog: readonly Entry[],
): string[] {
  const chosen = new Set(selected);
  const drop = new Set(removing);
  let changed = true;
  while (changed) {
    changed = false;
    for (const key of [...chosen]) {
      if (drop.has(key)) continue;
      const deps = catalog.find((entry) => entry.key === key)?.requires ?? [];
      if (deps.some((dep) => drop.has(dep))) {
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

export function rebaseRole(
  base: RoleFormValues,
  draft: RoleFormValues,
  latest: RoleFormValues,
  catalog: readonly Entry[],
) {
  const adds = draft.permissions.filter((key) => !base.permissions.includes(key));
  const removes = base.permissions.filter((key) => !draft.permissions.includes(key));
  const merged = [
    ...new Set([
      ...latest.permissions.filter((key) => !removes.includes(key)),
      ...adds,
    ]),
  ];
  const cascade = dependentsToRemove(merged, removes, catalog);
  const required = withPermissionDependencies(merged, catalog).filter(
    (key) => !merged.includes(key),
  );
  const nameChanged = draft.name !== base.name;
  const nameConflict = nameChanged && latest.name !== base.name && latest.name !== draft.name;
  // Preserve unrelated changes. A new dependent or a removed prerequisite requires a choice.
  const local = {
    key: latest.key,
    name: nameChanged ? draft.name : latest.name,
    permissions: withPermissionDependencies(
      merged.filter((key) => !cascade.includes(key)),
      catalog,
    ),
  };
  const remote = {
    ...local,
    name: nameConflict ? latest.name : local.name,
    permissions: withPermissionDependencies(
      merged.filter(
        (key) =>
          !dependentsToRemove(
            merged,
            required.filter((item) => !removes.includes(item)),
            catalog,
          ).includes(key),
      ),
      catalog,
    ),
  };
  return { local, remote, nameConflict, dependencyConflict: [...cascade, ...required] };
}
