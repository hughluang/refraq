/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const deferFunctionalUpdates = vi.hoisted(() => ({ current: false }));

vi.mock("react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react")>();
  function useState<S>(initialState: S | (() => S)) {
    const [state, setState] = actual.useState(initialState);
    const setStateMaybeDeferred: typeof setState = (update) => {
      if (deferFunctionalUpdates.current && typeof update === "function") {
        queueMicrotask(() => {
          setState(update);
        });
        return;
      }
      setState(update);
    };
    return [state, setStateMaybeDeferred] as const;
  }
  return { ...actual, useState };
});

import {
  createEntityMembership,
  listEntityMemberships,
  patchEntityMembership,
} from "@/features/entities/definitions/membershipApi";
import { EntityMembershipTab } from "@/features/entities/definitions/EntityMembershipTab";

const permissions = vi.hoisted(() => ({ data: ["users:read", "roles:read"] as string[] }));

vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, values?: Record<string, unknown>) => {
    const labels: Record<string, string> = {
      "entities.memberships.add": "Add member",
      "entities.memberships.edit": "Edit member",
      "entities.memberships.subject": "Subject",
      "entities.memberships.type": "Type",
      "entities.memberships.definition": "Definition",
      "entities.memberships.accessPolicy": "Access policy",
      "entities.memberships.actions": "Actions",
      "entities.memberships.empty": "No management members yet.",
      "entities.memberships.readOnly": "Read only",
      "entities.memberships.subjectType.user": "User",
      "entities.memberships.subjectType.group": "User group",
      "entities.memberships.subjectType.role": "Role",
      "actions.edit": "Edit",
      "actions.delete": "Delete",
      "actions.create": "Create",
      "actions.save": "Save",
      "common.loading": "Loading",
    };
    const template = labels[key] ?? key;
    if (!values) return template;
    return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values[name] ?? ""));
  },
  useNotification: () => ({ open: vi.fn() }),
  usePermissions: () => ({ data: permissions.data }),
}));

vi.mock("@/features/entities/definitions/membershipApi", () => ({
  listEntityMemberships: vi.fn(),
  createEntityMembership: vi.fn(),
  patchEntityMembership: vi.fn(),
  deleteEntityMembership: vi.fn(),
}));

vi.mock("@/components/form/RecordPicker", () => ({
  RecordPicker: ({
    onChange,
  }: {
    onChange: (value: string | null) => void;
  }) =>
    createElement(
      "button",
      { type: "button", onClick: () => onChange("usr_1") },
      "Pick subject",
    ),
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

describe("entity membership tab", () => {
  beforeEach(() => {
    stubDomApis();
    permissions.data = ["users:read", "roles:read"];
    vi.mocked(listEntityMemberships).mockResolvedValue({
      items: [
        {
          id: "emm_1",
          entity_id: "ent_1",
          subject: {
            type: "user",
            id: "usr_1",
            display_name: "Alice",
            missing: false,
          },
          capabilities: ["definition"],
          created_at: "2026-09-10T04:00:00Z",
          updated_at: "2026-09-10T04:00:00Z",
        },
      ],
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("stays read-only without membership assignment", async () => {
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(EntityMembershipTab, {
          entityId: "ent_1",
          entityName: "Material",
          canManage: false,
        }),
      ),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    expect(screen.getByText("Read only")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add member" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("creates a membership when assignment is allowed", async () => {
    vi.mocked(createEntityMembership).mockResolvedValue({
      membership: {
        id: "emm_2",
        entity_id: "ent_1",
        subject: {
          type: "user",
          id: "usr_1",
          display_name: "Alice",
          missing: false,
        },
        capabilities: ["definition"],
        created_at: "2026-09-10T04:00:00Z",
        updated_at: "2026-09-10T04:00:00Z",
      },
    });
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(EntityMembershipTab, {
          entityId: "ent_1",
          entityName: "Material",
          canManage: true,
        }),
      ),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));
    fireEvent.click(await screen.findByRole("button", { name: "Pick subject" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => {
      expect(createEntityMembership).toHaveBeenCalledWith("ent_1", {
        subject: { type: "user", id: "usr_1" },
        capabilities: ["definition"],
      });
    });
  });

  it("keeps the dialog open and submits access policy after checking it", async () => {
    vi.mocked(createEntityMembership).mockResolvedValue({
      membership: {
        id: "emm_2",
        entity_id: "ent_1",
        subject: {
          type: "user",
          id: "usr_1",
          display_name: "Alice",
          missing: false,
        },
        capabilities: ["definition", "access_policy"],
        created_at: "2026-09-10T04:00:00Z",
        updated_at: "2026-09-10T04:00:00Z",
      },
    });
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(EntityMembershipTab, {
          entityId: "ent_1",
          entityName: "Material",
          canManage: true,
        }),
      ),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));
    fireEvent.click(await screen.findByRole("button", { name: "Pick subject" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Access policy" }));
    expect(screen.getByRole("button", { name: "Create" })).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Access policy" }) as HTMLInputElement).checked).toBe(
      true,
    );
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => {
      expect(createEntityMembership).toHaveBeenCalledWith("ent_1", {
        subject: { type: "user", id: "usr_1" },
        capabilities: ["definition", "access_policy"],
      });
    });
  });

  it("submits only access policy after unchecking definition", async () => {
    vi.mocked(createEntityMembership).mockResolvedValue({
      membership: {
        id: "emm_2",
        entity_id: "ent_1",
        subject: {
          type: "user",
          id: "usr_1",
          display_name: "Alice",
          missing: false,
        },
        capabilities: ["access_policy"],
        created_at: "2026-09-10T04:00:00Z",
        updated_at: "2026-09-10T04:00:00Z",
      },
    });
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(EntityMembershipTab, {
          entityId: "ent_1",
          entityName: "Material",
          canManage: true,
        }),
      ),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));
    fireEvent.click(await screen.findByRole("button", { name: "Pick subject" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Definition" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Access policy" }));
    expect(screen.getByRole("button", { name: "Create" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => {
      expect(createEntityMembership).toHaveBeenCalledWith("ent_1", {
        subject: { type: "user", id: "usr_1" },
        capabilities: ["access_policy"],
      });
    });
  });

  it("patches capabilities after editing member checkboxes", async () => {
    vi.mocked(patchEntityMembership).mockResolvedValue({
      membership: {
        id: "emm_1",
        entity_id: "ent_1",
        subject: {
          type: "user",
          id: "usr_1",
          display_name: "Alice",
          missing: false,
        },
        capabilities: ["definition", "access_policy"],
        created_at: "2026-09-10T04:00:00Z",
        updated_at: "2026-09-10T04:00:00Z",
      },
    });
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(EntityMembershipTab, {
          entityId: "ent_1",
          entityName: "Material",
          canManage: true,
        }),
      ),
    );
    expect(await screen.findByText("Alice")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("button", { name: "Save" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Access policy" }));
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(patchEntityMembership).toHaveBeenCalledWith("ent_1", "emm_1", [
        "definition",
        "access_policy",
      ]);
    });
  });

  it("keeps checkbox changes after the event currentTarget is cleared", async () => {
    vi.mocked(createEntityMembership).mockResolvedValue({
      membership: {
        id: "emm_2",
        entity_id: "ent_1",
        subject: {
          type: "user",
          id: "usr_1",
          display_name: "Alice",
          missing: false,
        },
        capabilities: ["definition", "access_policy"],
        created_at: "2026-09-10T04:00:00Z",
        updated_at: "2026-09-10T04:00:00Z",
      },
    });
    const currentTargetDescriptor = Object.getOwnPropertyDescriptor(
      Event.prototype,
      "currentTarget",
    );
    const expiredEvents = new WeakSet<Event>();
    const expireCurrentTarget = (event: Event) => {
      expiredEvents.add(event);
    };
    Object.defineProperty(Event.prototype, "currentTarget", {
      configurable: true,
      get() {
        if (expiredEvents.has(this)) return null;
        return currentTargetDescriptor?.get?.call(this) ?? null;
      },
    });
    window.addEventListener("click", expireCurrentTarget);
    window.addEventListener("change", expireCurrentTarget);
    try {
      render(
        createElement(
          MantineProvider,
          { env: "test" },
          createElement(EntityMembershipTab, {
            entityId: "ent_1",
            entityName: "Material",
            canManage: true,
          }),
        ),
      );
      expect(await screen.findByText("Alice")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Add member" }));
      fireEvent.click(await screen.findByRole("button", { name: "Pick subject" }));
      deferFunctionalUpdates.current = true;
      fireEvent.click(screen.getByRole("checkbox", { name: "Access policy" }));
      await waitFor(() => {
        expect(
          (screen.getByRole("checkbox", { name: "Access policy" }) as HTMLInputElement)
            .checked,
        ).toBe(true);
      });
      expect(screen.getByRole("button", { name: "Create" })).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Create" }));
      await waitFor(() => {
        expect(createEntityMembership).toHaveBeenCalledWith("ent_1", {
          subject: { type: "user", id: "usr_1" },
          capabilities: ["definition", "access_policy"],
        });
      });
    } finally {
      deferFunctionalUpdates.current = false;
      window.removeEventListener("click", expireCurrentTarget);
      window.removeEventListener("change", expireCurrentTarget);
      if (currentTargetDescriptor) {
        Object.defineProperty(Event.prototype, "currentTarget", currentTargetDescriptor);
      }
    }
  });
});
