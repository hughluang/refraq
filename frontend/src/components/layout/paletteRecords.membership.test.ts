import { beforeEach, describe, expect, it, vi } from "vitest";

import { searchPaletteRecords } from "@/components/layout/paletteRecords";
import { GENERATED_MODULE_CATALOG } from "@/features/console/module-identity/generated-catalog";

const definitionSearch = vi.hoisted(() => vi.fn());
const membershipSearch = vi.hoisted(() => vi.fn());
const otherSummarySearch = vi.hoisted(() => vi.fn());

vi.mock("@/components/form/recordPickerAdapters", () => ({
  entityRecordAdapter: () => ({ search: definitionSearch }),
  entitySummaryRecordAdapter: (purpose: string) => ({
    search: purpose === "membership" ? membershipSearch : otherSummarySearch,
  }),
  dictionaryRecordAdapter: () => ({ search: vi.fn() }),
  roleRecordAdapter: () => ({ search: vi.fn() }),
  sourceRecordAdapter: () => ({ search: vi.fn() }),
  userGroupRecordAdapter: () => ({ search: vi.fn() }),
  userRecordAdapter: () => ({ search: vi.fn() }),
}));

describe("palette entity search for membership assignment", () => {
  beforeEach(() => {
    definitionSearch.mockReset();
    membershipSearch.mockReset();
    otherSummarySearch.mockReset();
  });

  it("searches membership summaries when the caller can assign memberships", async () => {
    definitionSearch.mockResolvedValue([]);
    membershipSearch.mockResolvedValue([
      { id: "ent_hidden", name: "Hidden", key: "hidden" },
    ]);
    const entities = GENERATED_MODULE_CATALOG.find((module) => module.id === "entities");
    expect(entities).toBeDefined();
    if (!entities) return;

    const result = await searchPaletteRecords({
      query: "Hidden",
      moduleIds: ["entities"],
      identities: [entities],
      signal: new AbortController().signal,
      permissions: ["entity:read", "entity:membership_manage"],
    });

    expect(membershipSearch).toHaveBeenCalled();
    expect(definitionSearch).not.toHaveBeenCalled();
    expect(result.hits).toEqual([
      {
        moduleId: "entities",
        id: "ent_hidden",
        title: "Hidden",
        href: "/console/entities/ent_hidden",
      },
    ]);
  });

  it("keeps definition search when the caller cannot assign memberships", async () => {
    definitionSearch.mockResolvedValue([
      { id: "ent_1", name: "Material", key: "material" },
    ]);
    membershipSearch.mockResolvedValue([]);
    const entities = GENERATED_MODULE_CATALOG.find((module) => module.id === "entities");
    expect(entities).toBeDefined();
    if (!entities) return;

    await searchPaletteRecords({
      query: "Material",
      moduleIds: ["entities"],
      identities: [entities],
      signal: new AbortController().signal,
      permissions: ["entity:read"],
    });

    expect(definitionSearch).toHaveBeenCalled();
    expect(membershipSearch).not.toHaveBeenCalled();
  });
});
