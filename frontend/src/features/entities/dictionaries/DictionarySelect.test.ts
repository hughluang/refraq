/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getDictionary, listDictionaries } from "@/features/entities/dictionaries/api";
import { DictionarySelect } from "@/features/entities/dictionaries/DictionarySelect";
import type { Dictionary } from "@/features/entities/dictionaries/types";

const held = vi.hoisted(() => ({ data: ["dictionary:read", "dictionary:write"] }));
vi.mock("@refinedev/core", () => ({
  usePermissions: () => held,
  useTranslate: () => (key: string) => key,
  useNotification: () => ({ open: vi.fn() }),
}));

vi.mock("@/features/entities/dictionaries/api", () => ({
  listDictionaries: vi.fn(),
  getDictionary: vi.fn(),
  createDictionary: vi.fn(),
}));

const LOAD_FAILED = "common.error.loadFailed";
const PREVIEW_EMPTY = "entities.fields.dictionaryPreviewEmpty";

function stubDomApis() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }),
  });
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub;
}

function dictionary(entries: Dictionary["entries"]): { dictionary: Dictionary } {
  return {
    dictionary: {
      id: "cl_status",
      name: "order_status",
      display_name: "Order status",
      description: null,
      revision: 1,
      deprecated_at: null,
      entry_count: entries?.length ?? 0,
      entries,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  };
}

function renderSelect(onChange = vi.fn()) {
  return render(
    createElement(
      MantineProvider,
      { env: "test" },
      createElement(DictionarySelect, {
        editable: true,
        value: "cl_status",
        name: "order_status",
        displayName: "Order status",
        deprecated: false,
        behind: false,
        onChange,
      }),
    ),
  );
}

describe("DictionarySelect", () => {
  beforeEach(() => {
    stubDomApis();
    vi.mocked(listDictionaries).mockResolvedValue({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    vi.mocked(getDictionary).mockResolvedValue(dictionary([]));
  });

  afterEach(() => {
    held.data = ["dictionary:read", "dictionary:write"];
    cleanup();
  });

  it("uses the current available option when selecting a renamed dictionary", async () => {
    const onChange = vi.fn();
    vi.mocked(listDictionaries).mockResolvedValue({
      items: [{ ...dictionary([]).dictionary, display_name: "Updated status" }],
      total: 1,
      limit: 20,
      offset: 0,
    });
    renderSelect(onChange);
    fireEvent.click(screen.getByRole("button", { name: "entities.fields.dictionary" }));
    fireEvent.click(await screen.findByRole("option", { name: /Updated status/ }));
    expect(listDictionaries).toHaveBeenCalledWith(
      expect.objectContaining({ status: ["available"] }),
    );
    expect(onChange).toHaveBeenCalledWith({
      dictionary_id: "cl_status",
      dictionary_name: "order_status",
      dictionary_display_name: "Updated status",
      dictionary_deprecated: false,
      behind: false,
    });
  });

  it("shows a load failure instead of an empty preview", async () => {
    vi.mocked(listDictionaries).mockRejectedValue(new Error("down"));
    vi.mocked(getDictionary).mockRejectedValue(new Error("down"));
    renderSelect();
    expect((await screen.findAllByText(LOAD_FAILED)).length).toBeGreaterThan(0);
    expect(screen.queryByText(PREVIEW_EMPTY)).toBeNull();
  });

  it("shows the empty preview only after codes load with none active", async () => {
    vi.mocked(getDictionary).mockResolvedValue(dictionary([{ code: "open", active: false }]));
    renderSelect();
    expect(await screen.findByText(PREVIEW_EMPTY)).toBeTruthy();
    expect(screen.queryByText(LOAD_FAILED)).toBeNull();
  });
  it("keeps the binding without looking up codes when dictionary read is absent", () => {
    held.data = ["entity:write"];
    vi.mocked(getDictionary).mockClear();
    renderSelect();
    expect(getDictionary).not.toHaveBeenCalled();
    expect(screen.queryByText("entities.fields.openDictionary")).toBeNull();
    expect(screen.queryByText("entities.fields.dictionaryPreview")).toBeNull();
    expect(screen.queryByText("entities.fields.createDictionary")).toBeNull();
  });
});
