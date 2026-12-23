import { describe, expect, it } from "vitest";

import {
  canCreateEntity,
  rebaseRole,
  dependentsToRemove,
  withPermissionDependencies,
} from "@/features/identity/roles/permissionDependencies";

const catalog = ["entity:read", "entity:write_assigned", "entity:create"].map(
  (key, i, keys) => ({
    key,
    requires: keys.slice(0, i),
    description: key,
    group: "entity",
    scope: ["site"],
    access_level: "read" as const,
    privileged: false,
    data_access: false,
    read_preset: false,
  }),
);
describe("permission dependencies", () => {
  it("fills assigned definition and create prerequisites", () => {
    expect(withPermissionDependencies(["entity:write_assigned"], catalog).sort()).toEqual(
      ["entity:read", "entity:write_assigned"].sort(),
    );
    expect(withPermissionDependencies(["entity:create"], catalog).sort()).toEqual(
      ["entity:create", "entity:read", "entity:write_assigned"].sort(),
    );
  });

  it("lists dependents when a prerequisite is removed", () => {
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:read"],
        catalog,
      ).sort(),
    ).toEqual(["entity:create", "entity:write_assigned"].sort());
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:write_assigned"],
        catalog,
      ),
    ).toEqual(["entity:create"]);
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:create"],
        catalog,
      ),
    ).toEqual([]);
  });

  it("requires the full create combination", () => {
    expect(canCreateEntity(["entity:write"])).toBe(true);
    expect(canCreateEntity(["entity:read", "entity:write_assigned", "entity:create"])).toBe(
      true,
    );
    expect(canCreateEntity(["entity:create"])).toBe(false);
    expect(canCreateEntity(["entity:read", "entity:write_assigned"])).toBe(false);
  });
});
it("reapplies deltas while preserving remote additions and resolving dependent changes", () => {
  const base = { key: "a", name: "one", permissions: ["entity:read"] };
  const draft = { ...base, name: "two", permissions: ["jobs:read"] };
  const latest = {
    ...base,
    name: "three",
    permissions: ["entity:read", "entity:write_assigned", "dictionary:read"],
  };
  const merge = rebaseRole(base, draft, latest, catalog);
  expect(merge.nameConflict).toBe(true);
  expect(merge.dependencyConflict).toContain("entity:write_assigned");
  expect(merge.local.permissions.sort()).toEqual(["dictionary:read", "jobs:read"]);
  expect(merge.remote.permissions.sort()).toEqual([...latest.permissions, "jobs:read"].sort());
  const inverse = rebaseRole(base, latest, draft, catalog);
  expect(inverse.local.permissions.sort()).toEqual([...latest.permissions, "jobs:read"].sort());
  expect(inverse.remote.permissions.sort()).toEqual(["dictionary:read", "jobs:read"]);
});
