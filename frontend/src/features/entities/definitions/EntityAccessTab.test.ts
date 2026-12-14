/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EntityAccessTab } from "@/features/entities/definitions/EntityAccessTab";
import type { AccessSummary } from "@/features/entities/definitions/accessTypes";
import {
  type AccessPort,
  type LiveSchedulePort,
} from "@/features/entities/definitions/accessWorkbench";
import { manualLiveSchedule, memoryAccessPort } from "./accessWorkbench.fixtures";
import { useSessionStore, type CurrentUser } from "@/providers/session-store";
import { ApiError } from "@/lib/api";
import { ConsoleNotifications } from "@/providers/notification-provider";

const translate = vi.hoisted(() => (key: string) => key);

vi.mock("@refinedev/core", () => ({
  useTranslate: () => translate,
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
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub;
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = () => {};
  }
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ items: [] }), { status: 200 })),
  );
}

function resetNotifications() {
  const state = notificationsStore.getState();
  for (const item of [...state.notifications, ...state.queue]) {
    notifications.hide(item.id);
  }
  notifications.clean();
}

const populatedSummary: AccessSummary = {
  entity_id: "ent_1",
  head_version_id: "ver_1",
  policy_revision: 1,
  views: {
    state: "ready",
    revision: 1,
    single_profile_views: 1,
    combinations: 1,
    combination_limit: 64,
    subjects_over_limit: 0,
    latest_job_id: null,
  },
  ladders: [
    {
      attribute_id: "att_email",
      attribute_name: "email",
      attribute_display_name: "Email",
      type: "string",
      value_type: "string",
      accepted_masks: ["clear", "email", "redact"],
      operators: ["eq", "neq", "contains", "is_null", "is_not_null"],
      compatible_subject_attributes: [],
      levels: [
        { key: "clear", mode: "clear" },
        { key: "masked", mode: { type: "email" } },
      ],
    },
  ],
  profiles: [
    {
      id: "prf_1",
      entity_id: "ent_1",
      key: "analyst",
      name: "Analyst",
      description: null,
      columns: [{ attribute_id: "att_email", attribute_name: "email", level: "masked" }],
      broken: false,
      broken_reasons: [],
    },
  ],
  grants: [
    {
      id: "grt_1",
      subject: { type: "user", id: "usr_ada", display_name: "Ada" },
      profile_id: "prf_1",
      row_rule: null,
      actions: ["read"],
      status: "active",
      valid_until: null,
      locked: false,
      broken: false,
      broken_reasons: [],
      warnings: [],
    },
  ],
  restrictions: [],
};

function shell(node: ReactNode) {
  return createElement(
    MantineProvider,
    { env: "test" },
    createElement(ConsoleNotifications),
    node,
  );
}

function renderTab(props: {
  entityId?: string;
  canPreviewRows?: boolean;
  port: AccessPort;
  schedule?: LiveSchedulePort;
}) {
  return render(
    shell(
      createElement(EntityAccessTab, {
        entityId: props.entityId ?? "ent_1",
        canPreviewRows: props.canPreviewRows ?? false,
        port: props.port,
        schedule: props.schedule ?? manualLiveSchedule(),
      }),
    ),
  );
}

describe("EntityAccessTab", () => {
  beforeEach(() => {
    stubDomApis();
    resetNotifications();
  });

  afterEach(() => {
    cleanup();
    resetNotifications();
    vi.unstubAllGlobals();
    useSessionStore.setState({ user: null });
  });

  it("notifies once on initial load failure and retries via common.retry", async () => {
    const port = memoryAccessPort(populatedSummary);
    let attempts = 0;
    port.loadSummary = async () => {
      attempts += 1;
      throw new ApiError(500, "NO_SUCH_CODE", "Database unavailable", "req-17");
    };

    renderTab({ port });

    expect(await screen.findAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "common.retry" })).toBeTruthy();

    fireEvent.click(screen.getByText("form.error.details"));
    expect(screen.getAllByText("Database unavailable")).toHaveLength(1);
    expect(screen.getByText("common.requestId: req-17").closest("details")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
    await waitFor(() => {
      expect(attempts).toBe(2);
    });
  });

  it("notifies on a later entity failure while keeping the loaded workbench", async () => {
    const port = memoryAccessPort(populatedSummary);
    const origLoad = port.loadSummary;
    port.loadSummary = async (entityId) => {
      if (entityId === "ent_2") {
        throw new ApiError(500, "NO_SUCH_CODE", "Database unavailable", "req-18");
      }
      return origLoad(entityId);
    };

    const view = renderTab({ entityId: "ent_1", port });
    expect(await screen.findByText("Ada")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();

    view.rerender(
      shell(
        createElement(EntityAccessTab, {
          entityId: "ent_2",
          canPreviewRows: false,
          port,
          schedule: manualLiveSchedule(),
        }),
      ),
    );

    expect(await screen.findAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "common.retry" })).toBeTruthy();
  });

  it("renders topology + specimen lens and opens inline inspector on node click", async () => {
    const port = memoryAccessPort(populatedSummary);
    renderTab({ port });

    expect(await screen.findByText("Ada")).toBeTruthy();
    expect(screen.getAllByText("Analyst").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("entities.access.workbench.lensMatrixTitle")).toBeTruthy();

    fireEvent.click(screen.getByText("Ada"));
    expect(await screen.findByText("entities.access.grants.save")).toBeTruthy();
  });

  it("keeps permitted labels across grant pins, picked users and restriction drafts", async () => {
    const user = { type: "user" as const, id: "usr_A", display_name: "Lee", account: "Lee1" };
    const other = { ...user, id: "usr_B", account: "ec002" };
    const port = memoryAccessPort({
      ...populatedSummary,
      grants: [{ ...populatedSummary.grants[0]!, subject: user }],
      restrictions: [{
        id: "guard", actions: ["read"], ceilings: [], row_rule: null, deny_columns: ["att_email"],
        applies_to: { mode: "except", subjects: [
          { type: "group", id: "grp_A", display_name: "People Ops" },
          { type: "role", id: "role_B", display_name: null, missing: true },
        ] },
      }],
    });
    vi.stubGlobal("fetch", async () => Response.json({ items: [other], total: 1 }));
    renderTab({ port });
    const labels = () => Array.from(document.querySelectorAll(".mantine-Badge-root"), b => b.textContent);
    fireEvent.click(await screen.findByText("entities.access.restrictions.applies.except"));
    expect(labels()).toContain("People Ops");
    expect(labels()).toContain("recordPicker.missing (role_B)");
    fireEvent.click(screen.getByLabelText("recordPicker.remove recordPicker.missing (role_B)"));
    fireEvent.click(screen.getByText("recordPicker.placeholder"));
    fireEvent.click(await screen.findByText("ec002"));
    expect(labels()).toContain("Lee (ec002)");
    expect(screen.getByLabelText("recordPicker.remove Lee (ec002)")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("entities.access.workbench.pinUser"));
    expect(labels()).toContain("Lee (Lee1)");
    fireEvent.click(screen.getByText("Lee1"));
    fireEvent.click(await screen.findByRole("option", { name: /ec002/ }));
    await waitFor(() => expect(labels().filter(label => label === "Lee (ec002)")).toHaveLength(2));
    expect(port.commands.at(-1)).toMatchObject({ op: "preview", payload: { subject: { type: "user", id: "usr_B" } } });
    fireEvent.click(screen.getByText("entities.access.workbench.saveGuardrail"));
    expect(port.commands.at(-1)).toMatchObject({ op: "patchRestriction" });
    const payload = port.commands.at(-1)!.payload as { body: { applies_to: unknown } };
    expect(payload.body.applies_to).toEqual({ mode: "except", subjects: [
      { type: "group", id: "grp_A" }, { type: "user", id: "usr_B" },
    ] });
  });

  it("refreshes a renamed group without undoing a draft removal", async () => {
    const schedule = manualLiveSchedule();
    const summary = (name: string): AccessSummary => ({
      ...populatedSummary,
      views: { ...populatedSummary.views, state: name === "Old" ? "pending" : "ready" },
      restrictions: [{
        id: "guard", actions: ["read"], ceilings: [], row_rule: null, deny_columns: ["att_email"],
        applies_to: { mode: "only", subjects: [
          { type: "group", id: "grp_A", display_name: name },
          { type: "role", id: "role_B", display_name: "Reviewer" },
        ] },
      }],
    });
    const port = memoryAccessPort(summary("Old"));
    renderTab({ port, schedule });
    fireEvent.click(await screen.findByText("entities.access.restrictions.applies.only"));
    fireEvent.click(screen.getByLabelText("recordPicker.remove Reviewer"));
    expect(screen.getByText("Old")).toBeTruthy();
    port.setSummary(summary("Renamed"));
    await act(async () => { await schedule.tick(); });
    expect(screen.getByText("Renamed")).toBeTruthy();
    expect(screen.queryByText("Reviewer")).toBeNull();
  });

  it("uses only exclusively clear fields in the current preview to resolve row identities", async () => {
    useSessionStore.setState({ user: { id: "operator", permissions: ["users:read"] } as CurrentUser });
    const requested: string[][] = [];
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      requested.push(JSON.parse(String(init.body)).ids);
      return Response.json({ items: [{ id: "usr_B", display_name: "Lee", account: "ec002" }] });
    });
    const fields = ["owner", "mixed", "hidden"];
    const port = memoryAccessPort({
      ...populatedSummary,
      ladders: fields.map(name => ({
        attribute_id: "att_" + name, attribute_name: name, type: "user", levels: [{ key: "clear", mode: "clear" }],
      })),
    }, {
      policy_revision: 1, effective_grants: ["grt_1"],
      rows: { items: [{ owner: "usr_B", mixed: "usr_M", hidden: "usr_H", __withheld: ["hidden"] }], total: 1 },
      schema: {
        entity: { name: "Team", table_name: "team", writable: false },
        business_key: null, withheld_field: "__withheld",
        attributes: fields.map(name => ({
          name, type: "user", presentation: {
            row_varying: true, may_be_withheld: true,
            levels: name === "mixed"
              ? [{ key: "clear", mode: "clear" }, { key: "redact", mode: { type: "redact" } }]
              : [{ key: "clear", mode: "clear" }],
          },
        })),
      },
    });
    renderTab({ port, canPreviewRows: true });
    fireEvent.click(await screen.findByLabelText("entities.access.workbench.pinUser"));
    expect(await screen.findByText("Lee (ec002)")).toBeTruthy();
    expect(screen.getByText("usr_M")).toBeTruthy();
    expect(requested).toEqual([["usr_B"]]);
  });

  it("discards a pinned account when the viewer loses directory access", async () => {
    const viewer = { id: "manager", permissions: ["entity:access_manage", "users:read"] } as CurrentUser;
    useSessionStore.setState({ user: viewer });
    const port = memoryAccessPort({
      ...populatedSummary,
      grants: populatedSummary.grants.map(g => ({ ...g, subject: { ...g.subject, account: "ec001" } })),
    });
    renderTab({ port });
    fireEvent.click(await screen.findByLabelText("entities.access.workbench.pinUser"));
    expect(screen.getAllByText("Ada (ec001)").length).toBeGreaterThan(1);
    port.setSummary(populatedSummary);
    act(() => useSessionStore.setState({ user: { ...viewer, permissions: ["entity:access_manage"] } }));
    await waitFor(() => expect(screen.queryAllByText(/ec001/)).toHaveLength(0));
    fireEvent.click(await screen.findByLabelText("entities.access.workbench.pinUser"));
    expect(screen.getAllByText("Ada").length).toBeGreaterThan(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
