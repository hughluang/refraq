/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, useState, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PermissionCatalogEntry } from "@/features/identity/roles/types";

const catalog: PermissionCatalogEntry[] = [
  { key: "users:read", description: "Read users" },
  { key: "users:write", description: "Write users" },
  { key: "roles:read", description: "Read roles" },
  { key: "entity:read", description: "Read entities" },
  { key: "entity:write_assigned", description: "Write assigned entities" },
  { key: "entity:create", description: "Create entities" },
].map((entry) => ({
  ...entry,
  group: entry.key.split(":")[0],
  scope: ["site"],
  access_level: "read" as const,
  data_access: false,
  privileged: false,
  read_preset: false,
  requires:
    entry.key === "entity:create"
      ? ["entity:write_assigned", "entity:read"]
      : entry.key === "entity:write_assigned"
        ? ["entity:read"]
        : [],
}));

vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, _options?: unknown, defaultMessage?: string) =>
    (
      ({
        "roles.group.users": "Users",
        "roles.group.roles": "Roles",
        "roles.fields.permissions": "Permissions",
        "roles.permissions.filter": "Filter permissions",
        "roles.permissions.selectAll": "Select all in this group",
        "roles.permissions.dependencyTitle": "Remove dependent permissions?",
        "roles.permissions.dependencyBody": "This also removes {{names}}.",
        "roles.permissions.dependencyConfirm": "Remove permissions",
        "common.cancel": "Cancel",
        "common.confirm": "Confirm",
        "recordReference.copy": "Copy {{value}}",
        "common.copy.success": "Copied",
        "common.copy.failed": "Copy failed",
      }) as Record<string, string>
    )[key] ?? defaultMessage ?? key,
  useNotification: () => ({ open: vi.fn() }),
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
}

function shell(node: ReactNode) {
  return createElement(MantineProvider, { env: "test" }, node);
}

describe("permission editor", () => {
  beforeEach(() => {
    stubDomApis();
  });

  afterEach(() => {
    cleanup();
  });

  it("groups permissions, filters in place, and selects a group", async () => {
    const { PermissionEditor } = await import("@/features/identity/roles/PermissionEditor");
    function Live() {
      const [selected, setSelected] = useState<string[]>([]);
      return createElement(PermissionEditor, {
        catalog,
        selected,
        locked: false,
        onChange: setSelected,
      });
    }
    render(shell(createElement(Live)));

    expect(screen.getByRole("group", { name: "Users" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Roles" })).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox", { name: "Filter permissions" }), {
      target: { value: "write" },
    });
    expect(screen.queryByRole("checkbox", { name: "Read users" })).toBeNull();
    expect(screen.getByRole("checkbox", { name: "Write users" })).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox", { name: "Filter permissions" }), {
      target: { value: "" },
    });
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Select all in this group" })[0]!);
    expect(
      (screen.getByRole("checkbox", { name: "Read users" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(
      (screen.getByRole("checkbox", { name: "Write users" }) as HTMLInputElement).checked,
    ).toBe(true);

    fireEvent.click(screen.getByRole("checkbox", { name: "Write users" }));
    const selectAll = screen.getAllByRole("checkbox", {
      name: "Select all in this group",
    })[0] as HTMLInputElement;
    expect(selectAll.indeterminate).toBe(true);
  });

  it("shows a locked role as a read-only list of granted permissions", async () => {
    const { PermissionEditor } = await import("@/features/identity/roles/PermissionEditor");
    render(
      shell(
        createElement(PermissionEditor, {
          catalog,
          selected: ["users:read"],
          locked: true,
          onChange: () => undefined,
        }),
      ),
    );
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByText("Read users")).toBeTruthy();
    expect(screen.getByText("users:read")).toBeTruthy();
    expect(screen.queryByText("Write users")).toBeNull();
  });

  it("auto-selects create dependencies and confirms a prerequisite removal", async () => {
    const { PermissionEditor } = await import("@/features/identity/roles/PermissionEditor");
    function Live() {
      const [selected, setSelected] = useState<string[]>([]);
      return createElement(PermissionEditor, {
        catalog,
        selected,
        locked: false,
        onChange: setSelected,
      });
    }
    render(shell(createElement(Live)));

    fireEvent.click(screen.getByRole("checkbox", { name: "Create entities" }));
    expect(
      (screen.getByRole("checkbox", { name: "Create entities" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(
      (screen.getByRole("checkbox", { name: "Write assigned entities" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    expect(
      (screen.getByRole("checkbox", { name: "Read entities" }) as HTMLInputElement).checked,
    ).toBe(true);

    fireEvent.click(screen.getByRole("checkbox", { name: "Read entities" }));
    expect(screen.getByText("Remove dependent permissions?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      (screen.getByRole("checkbox", { name: "Read entities" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect(
      (screen.getByRole("checkbox", { name: "Create entities" }) as HTMLInputElement).checked,
    ).toBe(true);

    fireEvent.click(screen.getByRole("checkbox", { name: "Read entities" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove permissions" }));
    expect(
      (screen.getByRole("checkbox", { name: "Read entities" }) as HTMLInputElement).checked,
    ).toBe(false);
    expect(
      (screen.getByRole("checkbox", { name: "Create entities" }) as HTMLInputElement).checked,
    ).toBe(false);
    expect(
      (screen.getByRole("checkbox", { name: "Write assigned entities" }) as HTMLInputElement)
        .checked,
    ).toBe(false);
  });
  it("confirms hidden prerequisites before changing the draft", async () => {
    const { PermissionEditor } = await import("@/features/identity/roles/PermissionEditor");
    const onChange = vi.fn();
    render(
      shell(
        createElement(PermissionEditor, { catalog, selected: [], locked: false, onChange }),
      ),
    );
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "entity:create" } });
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    fireEvent.click(screen.getByRole("checkbox"));
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(onChange).toHaveBeenCalledWith([
      "entity:create",
      "entity:write_assigned",
      "entity:read",
    ]);
  });
});
