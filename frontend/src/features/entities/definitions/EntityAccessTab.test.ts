/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { isLeaveBlocked } from "@/components/navigation/leaveGuard";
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

function stubSubjectSearch(search: (params: URLSearchParams) => Response) {
  const calls: URLSearchParams[] = [];
  vi.stubGlobal("fetch", async (path: string) => {
    if (path === "/api/time-zones") return Response.json({ items: [] });
    const url = new URL(path, "http://localhost");
    calls.push(url.searchParams);
    if (url.pathname !== "/api/entities/ent_1/access/subjects") {
      return Response.json({ code: "AUTH_FORBIDDEN" }, { status: 403 });
    }
    return search(url.searchParams);
  });
  return calls;
}

async function changeSubjectType(from: string, to: string) {
  fireEvent.click(screen.getByDisplayValue("entities.access.subject." + from));
  fireEvent.click(await screen.findByRole("option", { name: "entities.access.subject." + to }));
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

  it.each(["user", "group", "role"])("searches and grants to a %s without directory rights", async type => {
    useSessionStore.setState({ user: { id: "manager", permissions: ["entity:access_manage"] } as CurrentUser });
    const subject = { type, id: "target" };
    const calls = stubSubjectSearch(params => {
      const items = params.get("q") === "Lee" ? [{ ...subject, display_name: "Lee" }] : [];
      return Response.json({ items, total: items.length, offset: 0, limit: 20 });
    });
    const port = memoryAccessPort(populatedSummary);
    renderTab({ port });
    fireEvent.click((await screen.findAllByText("entities.access.grants.add"))[0]!);
    if (type !== "user") await changeSubjectType("user", type);
    fireEvent.click(screen.getByText("recordPicker.placeholder"));
    await screen.findByText("recordPicker.empty");
    fireEvent.change(screen.getByRole("textbox", { name: "recordPicker.placeholder" }), {
      target: { value: " Lee " },
    });
    fireEvent.click(await screen.findByRole("option", { name: "Lee" }));
    expect(screen.getByText("Lee")).toBeTruthy();
    fireEvent.click(screen.getByText("entities.access.grants.save"));
    await waitFor(() => expect(port.commands[0]?.op).toBe("createGrant"));
    expect((port.commands[0]!.payload as { subject: unknown }).subject).toEqual(subject);
    expect(calls.map(params => Object.fromEntries(params))).toEqual([
      { type, offset: "0", limit: "20" },
      { type, offset: "0", limit: "20", q: "Lee" },
    ]);
  });

  it("clears the selected grant target when its type changes", async () => {
    const calls = stubSubjectSearch(() => Response.json({
      items: [{ type: "user", id: "usr_lee", display_name: "Lee" }], total: 1, offset: 0, limit: 20,
    }));
    renderTab({ port: memoryAccessPort(populatedSummary) });
    fireEvent.click((await screen.findAllByText("entities.access.grants.add"))[0]!);
    fireEvent.click(screen.getByText("recordPicker.placeholder"));
    fireEvent.click(await screen.findByRole("option", { name: "Lee" }));
    const save = screen.getByText("entities.access.grants.save").closest("button")!;
    expect(save.disabled).toBe(false);
    await changeSubjectType("user", "group");
    expect(save.disabled).toBe(true);
    expect(screen.queryByText("Lee")).toBeNull();
    expect(calls).toHaveLength(1);
  });

  it("adds mixed subjects to an only restriction without directory rights", async () => {
    useSessionStore.setState({ user: { id: "manager", permissions: ["entity:access_manage"] } as CurrentUser });
    const calls = stubSubjectSearch(params => {
      const type = params.get("type");
      return Response.json({
        items: [{ type, id: "id_" + type, display_name: "Target " + type }],
        total: 1, offset: 0, limit: 20,
      });
    });
    const port = memoryAccessPort({
      ...populatedSummary,
      restrictions: [{
        id: "guard", actions: ["read"], ceilings: [], row_rule: null, deny_columns: ["att_email"],
        applies_to: { mode: "only", subjects: [{ type: "group", id: "ops", display_name: "Ops" }] },
      }],
    });
    renderTab({ port });
    fireEvent.click(await screen.findByText("entities.access.restrictions.applies.only"));
    const types = ["user", "group", "role"];
    for (const [index, type] of types.entries()) {
      if (index) await changeSubjectType(types[index - 1]!, type);
      fireEvent.click(screen.getByText("recordPicker.placeholder"));
      fireEvent.click(await screen.findByRole("option", { name: "Target " + type }));
      expect(screen.getByLabelText("recordPicker.remove Target " + type)).toBeTruthy();
    }
    fireEvent.click(screen.getByText("entities.access.workbench.saveGuardrail"));
    expect(port.commands.at(-1)?.op).toBe("patchRestriction");
    const payload = port.commands.at(-1)!.payload as { body: { applies_to: unknown } };
    expect(payload.body.applies_to).toEqual({
      mode: "only",
      subjects: [{ type: "group", id: "ops" }, ...types.map(type => ({ type, id: "id_" + type }))],
    });
    expect(calls.map(params => params.get("type"))).toEqual(types);
  });

  it("retries and pages assigned policy searches without consulting the directory", async () => {
    useSessionStore.setState({ user: {
      id: "assigned", permissions: ["entity:access_manage_assigned"],
    } as CurrentUser });
    let first = true;
    const calls = stubSubjectSearch(params => {
      if (first) {
        first = false;
        return Response.json({ code: "AUTH_FORBIDDEN" }, { status: 403 });
      }
      const offset = Number(params.get("offset"));
      const items = Array.from({ length: offset ? 1 : 20 }, (_, i) => ({
        type: "user", id: "usr_" + (offset + i), display_name: "Person " + (offset + i),
      }));
      return Response.json({ items, total: 21, offset, limit: 20 });
    });
    const port = memoryAccessPort(populatedSummary);
    renderTab({ port });
    fireEvent.click(await screen.findByText("entities.access.workbench.inspectUserPlaceholder"));
    fireEvent.click(await screen.findByText("common.retry"));
    fireEvent.click(await screen.findByText("recordPicker.more"));
    fireEvent.click(await screen.findByRole("option", { name: "Person 20" }));
    await waitFor(() => expect(port.commands[0]?.op).toBe("preview"));
    expect((port.commands[0]!.payload as { subject: unknown }).subject).toEqual({ type: "user", id: "usr_20" });
    expect(port.commands[0]?.payload).toMatchObject({ include_rows: false });
    expect(calls.map(params => params.get("offset"))).toEqual(["0", "0", "20"]);
    expect(calls.every(params => params.get("type") === "user")).toBe(true);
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
    useSessionStore.setState({ user: {
      id: "manager", permissions: ["entity:access_manage", "users:read"],
    } as CurrentUser });
    const calls = stubSubjectSearch(() => Response.json({ items: [other], total: 1, offset: 0, limit: 20 }));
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
    expect(screen.getByText("Lee1").closest("button")?.textContent).toContain("Lee");
    fireEvent.click(screen.getByText("Lee1"));
    fireEvent.click(await screen.findByRole("option", { name: /ec002/ }));
    await waitFor(() => expect(screen.getByText("ec002").closest("button")?.textContent).toContain("Lee"));
    expect(labels()).toContain("Lee (ec002)");
    expect(port.commands.at(-1)).toMatchObject({ op: "preview", payload: { subject: { type: "user", id: "usr_B" } } });
    fireEvent.click(screen.getByText("entities.access.workbench.saveGuardrail"));
    expect(port.commands.at(-1)).toMatchObject({ op: "patchRestriction" });
    const payload = port.commands.at(-1)!.payload as { body: { applies_to: unknown } };
    expect(calls.map(params => params.get("type"))).toEqual(["user", "user"]);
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
    await screen.findByText("owner");
    expect(requested).toEqual([]);
    fireEvent.click(screen.getByText("entities.access.lens.rows"));
    expect(await screen.findByText("Lee (ec002)")).toBeTruthy();
    expect(screen.getByText("usr_M")).toBeTruthy();
    expect(requested).toEqual([["usr_B"]]);
  });

  it("shows field access first, then paged reference titles with per-cell grant evidence", async () => {
    const reference = { attribute_id: "dept", attribute_name: "dept", attribute_display_name: "Department",
      type: "reference", levels: [{ key: "clear", mode: "clear" as const }] };
    const port = memoryAccessPort({ ...populatedSummary, ladders: [reference, ...populatedSummary.ladders] }, {
      policy_revision: 1, effective_grants: ["grt_1"],
      schema: { withheld_field: "__withheld", attributes: [
        { name: "dept", display_name: "Department", type: "reference",
          presentation: { levels: reference.levels, row_varying: false, may_be_withheld: false } },
      ] },
      rows: { total: 26, items: Array.from({ length: 26 }, (_, i) => ({
        dept: 1032, __sources: { dept: ["grt_1"] },
        __references: { dept: { status: "resolved" as const, label: "Research " + i } },
      })) },
    });
    renderTab({ port, canPreviewRows: true });
    fireEvent.click(await screen.findByLabelText("entities.access.workbench.pinUser"));
    expect(await screen.findByText("Department")).toBeTruthy();
    expect(port.commands[0]?.payload).toMatchObject({ include_rows: false });
    fireEvent.click(screen.getByText("entities.access.lens.hidden", { selector: "button" }));
    expect(screen.queryByText("Department")).toBeNull();
    fireEvent.click(screen.getByText("entities.access.lens.rows"));
    expect((await screen.findByText("Research 0")).closest("button")?.title).toContain("1032");
    expect(screen.queryByText("Research 25")).toBeNull();
    expect(port.commands.at(-1)?.payload).toMatchObject({ include_rows: true, resolve_references: true, limit: 25, offset: 0 });
    fireEvent.click(screen.getByLabelText("common.next"));
    fireEvent.click(await screen.findByText("Research 25"));
    expect(port.commands.at(-1)?.payload).toMatchObject({ offset: 25 });
    expect(await screen.findByText("entities.access.lens.sources")).toBeTruthy();
    expect(screen.getAllByText("1032").length).toBeGreaterThan(0);
    expect(screen.getByText(/Analyst .*entities.access.action.read/)).toBeTruthy();
    expect(port.commands).toHaveLength(3);
  });

  it("compares schemes by field and updates just the selected scheme", async () => {
    const second = { ...populatedSummary.profiles[0]!, id: "other", name: "Other", key: "other" };
    const port = memoryAccessPort({ ...populatedSummary, profiles: [...populatedSummary.profiles, second] });
    renderTab({ port });
    fireEvent.click(await screen.findByText("entities.access.workbench.lensMatrixTitle"));
    fireEvent.click(screen.getByLabelText("entities.access.lens.differences"));
    expect(screen.getByText("common.noMatch")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("entities.access.lens.differences"));
    fireEvent.click(screen.getByLabelText("Other email"));
    fireEvent.click(await screen.findByText("entities.access.mask.clear"));
    expect(port.commands).toHaveLength(0);
    fireEvent.click(screen.getByLabelText("entities.access.lens.differences"));
    expect(screen.getByLabelText("Other email").textContent).toContain("entities.access.mask.clear");
    expect(screen.getByLabelText("Other email").dataset.dirty).toBe("true");
    expect(isLeaveBlocked()).toBe(true);
    expect((screen.getByLabelText("Analyst email") as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByLabelText("entities.access.workbench.pinUser"));
    await waitFor(() => expect(port.commands).toHaveLength(1));
    expect(port.commands[0].op).toBe("preview");
    expect(screen.getByText("entities.access.lens.unsaved")).toBeTruthy();
    fireEvent.click(screen.getByText("entities.access.workbench.lensMatrixTitle"));
    expect(screen.getByLabelText("Other email").textContent).toContain("entities.access.mask.clear");
    fireEvent.click(screen.getByText("entities.access.lens.save"));
    await waitFor(() => expect(screen.queryByText("entities.access.lens.unsaved")).toBeNull());
    expect(isLeaveBlocked()).toBe(false);
    expect(port.commands.slice(1)).toEqual([{
      op: "patchProfiles", payload: { changes: [{ profile_id: "other", attribute_id: "att_email", level: "clear" }] },
    }]);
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
    expect(screen.getByText("ec001").closest("button")?.textContent).toContain("Ada");
    port.setSummary(populatedSummary);
    act(() => useSessionStore.setState({ user: { ...viewer, permissions: ["entity:access_manage"] } }));
    await waitFor(() => expect(screen.queryAllByText(/ec001/)).toHaveLength(0));
    fireEvent.click(await screen.findByLabelText("entities.access.workbench.pinUser"));
    expect(screen.getAllByText("Ada").length).toBeGreaterThan(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
