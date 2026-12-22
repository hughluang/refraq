import { describe, expect, it } from "vitest";

import {
  canCreateEntity,
  dependentsToRemove,
  withPermissionDependencies,
} from "@/features/identity/roles/permissionDependencies";

describe("permission dependencies", () => {
  it("fills assigned definition and create prerequisites", () => {
    expect(withPermissionDependencies(["entity:write_assigned"]).sort()).toEqual(
      ["entity:read", "entity:write_assigned"].sort(),
    );
    expect(withPermissionDependencies(["entity:create"]).sort()).toEqual(
      ["entity:create", "entity:read", "entity:write_assigned"].sort(),
    );
  });

  it("lists dependents when a prerequisite is removed", () => {
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:read"],
      ).sort(),
    ).toEqual(["entity:create", "entity:write_assigned"].sort());
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:write_assigned"],
      ),
    ).toEqual(["entity:create"]);
    expect(
      dependentsToRemove(
        ["entity:read", "entity:write_assigned", "entity:create"],
        ["entity:create"],
      ),
    ).toEqual([]);
  });

  it("requires the full create combination", () => {
    expect(canCreateEntity(["entity:write"])).toBe(true);
    expect(
      canCreateEntity(["entity:read", "entity:write_assigned", "entity:create"]),
    ).toBe(true);
    expect(canCreateEntity(["entity:create"])).toBe(false);
    expect(canCreateEntity(["entity:read", "entity:write_assigned"])).toBe(false);
  });
});
