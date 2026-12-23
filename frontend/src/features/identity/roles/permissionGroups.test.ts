import { it, expect } from "vitest";
import { groupPermissions, validCatalog } from "@/features/identity/roles/permissionGroups";
const entry = {
  key: "a",
  description: "A",
  group: "other",
  access_level: "read" as const,
  scope: ["site"],
  requires: [] as string[],
  privileged: false,
  data_access: false,
  read_preset: true,
};
it("groups by catalog metadata independent of navigation", () => {
  expect(groupPermissions([entry, { ...entry, key: "b" }]).map((g) => g.id)).toEqual(["other"]);
  expect(validCatalog([entry])).toBe(true);
  expect(validCatalog([entry, entry])).toBe(false);
  expect(validCatalog([{ ...entry, requires: ["b"] }])).toBe(false);
  expect(validCatalog([{ ...entry, requires: ["a"] }])).toBe(false);
});
