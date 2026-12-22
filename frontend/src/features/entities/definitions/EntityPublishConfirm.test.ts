/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { previewEntityPublish } from "@/features/entities/definitions/api";
import { EntityPublishConfirm } from "@/features/entities/definitions/EntityPublishConfirm";

const noRemoval = {
  eligible: false,
  blockers: ["shape_changed"],
  removed_attributes: [],
  affected_channels: [],
  affected_policies: {},
};

const LABELS: Record<string, string> = {
  "entities.publish.confirmTitle": "Publish this Business Entity?",
  "entities.publish.preserveRows": "Copy existing rows",
  "entities.publish.confirmBodyPreserve": "Keep rows and row IDs",
  "entities.publish.removed": "Removing {{names}}",
  "entities.publish.confirmBody": "Publish “{{name}}”. Creates the table.",
  "entities.publish.confirmBodySuccessor":
    "Publish “{{name}}”. Creates an empty table. Rows stay on the previous table.",
  "entities.publish.confirmDeleteAll":
    "This publish will delete every change entry.",
  "entities.publish.confirmDeleteExpired":
    "This publish will delete change entries already past the new retention.",
  "entities.publish": "Publish",
  "entities.publish.firstGrant": "First publish grants the publisher all-clear access.",
  "entities.publish.allClearAdds": "All-clear access will also cover {{names}}.",
  "entities.publish.noIncompatible": "No incompatible write nodes",
  "common.cancel": "Cancel",
};

vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, values?: Record<string, unknown>) => {
    const template = LABELS[key] ?? key;
    if (!values) return template;
    return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
      String(values[name] ?? ""),
    );
  },
}));

vi.mock("@/features/entities/definitions/api", () => ({
  previewEntityPublish: vi.fn(),
}));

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

function renderConfirm(onConfirm: (preserve: boolean) => void = () => undefined) {
  render(
    createElement(
      MantineProvider,
      null,
      createElement(EntityPublishConfirm, {
        opened: true,
        onClose: () => undefined,
        entityId: "ent_1",
        versionId: "ver_1",
        name: "Material",
        everPublished: true,
        loading: false,
        onConfirm,
      }),
    ),
  );
}

describe("publish confirmation change-log sentence", () => {
  beforeEach(() => {
    stubDomApis();
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("copies rows only when explicitly selected after preview", async () => {
    const confirm = vi.fn();
    vi.mocked(previewEntityPublish).mockResolvedValue({
      incompatible_write_nodes: [],
      change_log_effect: "none",
      preserve_rows: {
        eligible: true,
        blockers: [],
        removed_attributes: ["sync_time"],
        affected_channels: [],
        affected_policies: {},
      },
    });
    renderConfirm(confirm);
    const checkbox = await screen.findByRole("checkbox", { name: "Copy existing rows" });
    expect((checkbox as HTMLInputElement).checked).toBe(false);
    expect(screen.getByText("Removing sync_time")).toBeTruthy();
    fireEvent.click(checkbox);
    expect(screen.getByText("Keep rows and row IDs")).toBeTruthy();
    expect(screen.queryByText(/Rows stay on the previous table/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(confirm).toHaveBeenCalledWith(true);
  });

  it("names a full delete only when the preview says delete_all", async () => {
    vi.mocked(previewEntityPublish).mockResolvedValue({
      incompatible_write_nodes: [],
      change_log_effect: "delete_all",
      preserve_rows: noRemoval,
    });
    renderConfirm();
    expect(
      await screen.findByText("This publish will delete every change entry."),
    ).toBeTruthy();
    expect(
      screen.queryByText(
        "This publish will delete change entries already past the new retention.",
      ),
    ).toBeNull();
  });

  it("names a past-retention delete only when the preview says delete_expired", async () => {
    vi.mocked(previewEntityPublish).mockResolvedValue({
      incompatible_write_nodes: [],
      change_log_effect: "delete_expired",
      preserve_rows: noRemoval,
    });
    renderConfirm();
    expect(
      await screen.findByText(
        "This publish will delete change entries already past the new retention.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByText("This publish will delete every change entry."),
    ).toBeNull();
  });

  it("adds no change-entry sentence when the preview says none", async () => {
    vi.mocked(previewEntityPublish).mockResolvedValue({
      incompatible_write_nodes: [],
      change_log_effect: "none",
      preserve_rows: noRemoval,
    });
    renderConfirm();
    await screen.findByText("No incompatible write nodes");
    await waitFor(() => {
      expect(screen.queryByText(/change entry/i)).toBeNull();
    });
    expect(screen.getByText(/Rows stay on the previous table/)).toBeTruthy();
  });

  it("explains first-publish grant and all-clear field impact", async () => {
    vi.mocked(previewEntityPublish).mockResolvedValue({
      incompatible_write_nodes: [],
      change_log_effect: "none",
      preserve_rows: noRemoval,
      all_clear_effect: {
        added_attributes: ["note"],
        removed_attributes: [],
        expands_access: true,
      },
    });
    render(
      createElement(
        MantineProvider,
        null,
        createElement(EntityPublishConfirm, {
          opened: true,
          onClose: () => undefined,
          entityId: "ent_1",
          versionId: "ver_1",
          name: "Material",
          everPublished: false,
          loading: false,
          onConfirm: () => undefined,
        }),
      ),
    );
    expect(
      await screen.findByText("First publish grants the publisher all-clear access."),
    ).toBeTruthy();
    expect(screen.getByText("All-clear access will also cover note.")).toBeTruthy();
  });
});
