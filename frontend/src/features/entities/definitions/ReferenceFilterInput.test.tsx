/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { queryDataRows } from "@/features/entities/definitions/accessApi";
import type { DataAttribute } from "@/features/entities/definitions/accessTypes";
import en from "@/locales/en-US/common.json";

import { ReferenceFilterInput } from "./ReferenceFilterInput";

vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string) => en[key as keyof typeof en] ?? key,
}));

vi.mock("@/features/entities/definitions/accessApi", () => ({
  queryDataRows: vi.fn(),
}));

const FAILED = "Could not load matching records.";

const field: DataAttribute = {
  name: "locator_id",
  type: "reference",
  operators: ["eq", "contains"],
  target: {
    entity_id: "ent_loc",
    name: "Locators",
    table_name: "locators",
    business_key: "code",
    title_attribute: "label",
  },
};

function mount() {
  function Harness() {
    const [value, setValue] = useState("");
    return (
      <MantineProvider env="test">
        <ReferenceFilterInput
          field={field}
          label="Locator"
          value={value}
          onChange={setValue}
          submit={vi.fn()}
        />
      </MantineProvider>
    );
  }
  render(<Harness />);
}

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: () => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    }),
  });
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe("reference filter lookup", () => {
  it("shows a rejected lookup and clears it when a later lookup succeeds", async () => {
    vi.mocked(queryDataRows)
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce({ items: [], total: null, has_more: false, limit: 20, offset: 0 });
    mount();
    fireEvent.focus(screen.getByRole("textbox", { name: "Locator" }));
    expect(await screen.findByText(FAILED)).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox", { name: "Locator" }), {
      target: { value: "A" },
    });
    await waitFor(() => {
      expect(screen.queryByText(FAILED)).toBeNull();
    });
    expect(queryDataRows).toHaveBeenCalledTimes(2);
  });

  it("does not report an empty lookup as a failure", async () => {
    vi.mocked(queryDataRows).mockResolvedValue({
      items: [],
      total: null,
      has_more: false,
      limit: 20,
      offset: 0,
    });
    mount();
    fireEvent.focus(screen.getByRole("textbox", { name: "Locator" }));
    await waitFor(() => expect(queryDataRows).toHaveBeenCalledWith(
      "locators", expect.objectContaining({ total_mode: "none" }),
    ));
    expect(screen.queryByText(FAILED)).toBeNull();
  });
});
