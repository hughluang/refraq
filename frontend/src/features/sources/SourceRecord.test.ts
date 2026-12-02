/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import en from "@/locales/en-US/common.json";
import zh from "@/locales/zh-CN/common.json";
import { ConsoleNotifications } from "@/providers/notification-provider";

const copy = en as Record<string, string>;
const locale = vi.hoisted(() => ({ current: "en-US" as "en-US" | "zh-CN" }));
const search = vi.hoisted(() => ({ value: "" }));
const replace = vi.hoisted(() => vi.fn());
const gate = vi.hoisted(() => ({ canEdit: true, canDelete: true }));
const permissions = vi.hoisted(() => ({
  data: ["sources:read", "sources:write"] as string[],
}));
const getSource = vi.hoisted(() => vi.fn());
const listSources = vi.hoisted(() => vi.fn());
const listSourceMemberships = vi.hoisted(() => vi.fn());
const createSourceMembership = vi.hoisted(() => vi.fn());
const changeSourceMembership = vi.hoisted(() => vi.fn());
const deleteSourceMembership = vi.hoisted(() => vi.fn());
const userSearch = vi.hoisted(() => vi.fn());
const testStored = vi.hoisted(() => vi.fn());
const testDraft = vi.hoisted(() => vi.fn());
const checkStored = vi.hoisted(() => vi.fn());
const checkDraft = vi.hoisted(() => vi.fn());
const getSourceAccess = vi.hoisted(() => vi.fn());
const getAccessSchema = vi.hoisted(() => vi.fn());
const createSource = vi.hoisted(() => vi.fn());
const patchSource = vi.hoisted(() => vi.fn());
const deleteSource = vi.hoisted(() => vi.fn());
const listStructureDiffs = vi.hoisted(() => vi.fn());
const notify = vi.hoisted(() => vi.fn());

vi.mock("@/features/sources/api/sources", () => ({
  getSource: (...args: unknown[]) => getSource(...args),
  getSourceAccess: (...args: unknown[]) => getSourceAccess(...args),
  getAccessSchema: (...args: unknown[]) => getAccessSchema(...args),
  createSource: (...args: unknown[]) => createSource(...args),
  patchSource: (...args: unknown[]) => patchSource(...args),
  deleteSource: (...args: unknown[]) => deleteSource(...args),
  listSources: (...args: unknown[]) => listSources(...args),
  testSource: (...args: unknown[]) => testStored(...args),
  testSourceDraft: (...args: unknown[]) => testDraft(...args),
  checkCapture: (...args: unknown[]) => checkStored(...args),
  checkCaptureDraft: (...args: unknown[]) => checkDraft(...args),
}));

vi.mock("@/features/sources/api/memberships", () => ({
  listSourceMemberships: (...args: unknown[]) => listSourceMemberships(...args),
  createSourceMembership: (...args: unknown[]) => createSourceMembership(...args),
  changeSourceMembership: (...args: unknown[]) => changeSourceMembership(...args),
  deleteSourceMembership: (...args: unknown[]) => deleteSourceMembership(...args),
}));

vi.mock("@/components/form/recordPickerAdapters", () => ({
  userRecordAdapter: () => ({
    search: (...args: unknown[]) => userSearch(...args),
    resolve: async (ids: readonly string[]) =>
      ids.filter(Boolean).map((id) => ({ id, name: "Ada", key: "ada" })),
  }),
  userGroupRecordAdapter: () => ({
    search: async () => [],
    resolve: async () => [],
  }),
  roleRecordAdapter: () => ({
    search: async () => [],
    resolve: async () => [],
  }),
}));

vi.mock("@/features/sources/api/structure-diffs", () => ({
  listStructureDiffs: (...args: unknown[]) => listStructureDiffs(...args),
}));

vi.mock("@/features/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));

vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleNavigation: () => ({ push: vi.fn(), replace, refresh: vi.fn(), pending: false }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/console/sources/src_1",
  useRouter: () => ({ push: vi.fn(), replace, refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search.value),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => (key: string, options?: Record<string, unknown>) => {
    const messages: Record<string, string> = locale.current === "zh-CN" ? zh : en;
    const template = messages[key] ?? key;
    if (!options) return template;
    return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(options[name] ?? ""));
  },
  useNotification: () => ({ open: notify }),
  useCan: ({ action }: { resource?: string; action?: string }) => {
    if (action === "list") return { data: { can: true } };
    return { data: { can: action === "delete" ? gate.canDelete : gate.canEdit } };
  },
  usePermissions: () => ({ data: permissions.data, isLoading: false }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
  CanAccess: ({ children }: { children?: ReactNode }) => children,
}));

const LEDGER = {
  id: "src_1",
  key: "ledger",
  locator_key: "ledger",
  name: "Ledger",
  kind: "database",
  status: "active",
  description: "",
  engine: "postgresql",
  access: { host: "db.internal" },
  can_write: true,
  has_access: true,
  access_updated_at: null,
};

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
  if (document.fonts == null) {
    Object.defineProperty(document, "fonts", {
      configurable: true,
      value: { addEventListener() {}, removeEventListener() {} },
    });
  }
}

function resetNotifications() {
  const state = notificationsStore.getState();
  for (const item of [...state.notifications, ...state.queue]) {
    notifications.hide(item.id);
  }
  notifications.clean();
}

function shell(node: ReactNode) {
  return createElement(
    MantineProvider,
    { env: "test" },
    createElement(ConsoleNotifications),
    node,
  );
}

function rejection(details: { field: string; message: string }[]) {
  return new ApiError(422, "REQUEST_INVALID", "Request validation failed", "req-source", {}, details);
}

function schema() {
  return { engine: "postgresql", schema: { type: "object", properties: {} } };
}

async function renderRecord(props: { mode: "create" } | { mode: "show" | "edit"; sourceId: string }) {
  const { SourceRecord } = await import("@/features/sources/SourceRecord");
  render(shell(createElement(SourceRecord, props)));
}

describe("SourceRecord", () => {
  beforeEach(() => {
    stubDomApis();
    locale.current = "en-US";
    search.value = "";
    gate.canEdit = true;
    gate.canDelete = true;
    replace.mockReset();
    notify.mockReset();
    permissions.data = ["sources:read", "sources:write"];
    getSource.mockReset();
    listSources.mockReset();
    listSourceMemberships.mockReset();
    createSourceMembership.mockReset();
    changeSourceMembership.mockReset();
    deleteSourceMembership.mockReset();
    userSearch.mockReset();
    listSourceMemberships.mockResolvedValue({ items: [] });
    userSearch.mockResolvedValue([{ id: "usr_ada", name: "Ada", key: "ada" }]);
    testStored.mockReset();
    testDraft.mockReset();
    checkStored.mockReset();
    checkDraft.mockReset();
    getSourceAccess.mockReset();
    getAccessSchema.mockReset();
    createSource.mockReset();
    patchSource.mockReset();
    deleteSource.mockReset();
    listStructureDiffs.mockReset();
    getSource.mockResolvedValue({ source: LEDGER });
    getSourceAccess.mockResolvedValue({ access: { host: "db.internal", password: "secret" } });
    getAccessSchema.mockResolvedValue(schema());
    listStructureDiffs.mockResolvedValue({
      items: [
        {
          id: "diff_1",
          source_id: "src_1",
          job_id: "job_1",
          class: "unchanged",
          counts: {},
          created_at: "2026-09-10T04:00:00Z",
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });
    resetNotifications();
  });

  afterEach(() => {
    cleanup();
    resetNotifications();
  });

  it("marks the mapped field, notifies once, and keeps the form free of an alert", async () => {
    createSource.mockRejectedValue(
      rejection([
        { field: "name", message: "Name is taken" },
        { field: "retired", message: "Unknown field" },
      ]),
    );
    await renderRecord({ mode: "create" });
    fireEvent.change(await screen.findByLabelText(/^Key/), { target: { value: "ledger" } });
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Ledger" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));

    expect(await screen.findAllByRole("alert")).toHaveLength(1);
    const form = document.querySelector("form");
    expect(form?.querySelector("[role='alert']")).toBeNull();
    expect((await screen.findAllByText("Name is taken")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText(copy["form.error.details"]));
    const disclosure = screen.getByText(copy["form.error.details"]).closest("details");
    expect(disclosure?.textContent).toContain("retired: Unknown field");
    expect(disclosure?.textContent).not.toContain("Name is taken");
    expect(form?.textContent).not.toContain("Unknown field");
    expect(form?.textContent).not.toContain("Request validation failed");
  });

  it("marks every mapped field and sends no notification when the 422 is fully mapped", async () => {
    createSource.mockRejectedValue(rejection([{ field: "name", message: "Name is taken" }]));
    await renderRecord({ mode: "create" });
    fireEvent.change(await screen.findByLabelText(/^Key/), { target: { value: "ledger" } });
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Ledger" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));

    expect((await screen.findAllByText("Name is taken")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.querySelector("form")?.querySelector("[role='alert']")).toBeNull();
    expect(screen.queryByText(copy["form.error.details"])).toBeNull();
  });

  it("shows fields as text and keeps a reader off the edit route", async () => {
    gate.canEdit = false;
    getSource.mockResolvedValue({ source: { ...LEDGER, capture_credential_set: true, capture_state: "configured", snapshot_window: { start: "23:00", end: "02:00" }, schedule_timezone: "Asia/Tokyo" } });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.getByText(copy["sources.capture.set"])).toBeTruthy();
    expect(screen.getByText("23:00")).toBeTruthy();
    expect(screen.getByText("02:00")).toBeTruthy();
    expect(screen.getByText("Asia/Tokyo")).toBeTruthy();
    expect(screen.queryByLabelText(/^Capture password/)).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: copy["common.save"] })).toBeNull();
    expect(screen.queryByRole("link", { name: copy["sources.edit"] })).toBeNull();
    expect(getSourceAccess).not.toHaveBeenCalled();
  });

  it("keeps the key visible and saves an edit without leaving the page", async () => {
    patchSource.mockResolvedValue({ source: { ...LEDGER, name: "Ledger West" } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    const name = await screen.findByLabelText(/^Name/);
    expect(screen.queryByRole("textbox", { name: /^Key/ })).toBeNull();
    expect(screen.getByText("ledger")).toBeTruthy();
    expect(screen.getByRole("combobox", { name: /^Status/ })).toBeTruthy();
    fireEvent.change(name, { target: { value: "Ledger West" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));

    await waitFor(() => expect(patchSource).toHaveBeenCalled());
    expect(patchSource).toHaveBeenCalledWith("src_1", { name: "Ledger West" });
    expect(replace).not.toHaveBeenCalled();
    expect(getSourceAccess).not.toHaveBeenCalled();
  });

  it("can configure a legacy Source after saving a name without assigning an engine", async () => {
    const legacy = { ...LEDGER, engine: null, has_access: false, access: null };
    getSource.mockResolvedValue({ source: legacy });
    patchSource.mockResolvedValue({ source: { ...legacy, name: "Ledger West" } });
    getAccessSchema.mockResolvedValue({ schema: { properties: { host: { type: "string", default: "db.local" } }, required: ["host"] } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.change(await screen.findByLabelText(/^Name/), { target: { value: "Ledger West" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", { name: "Ledger West" }));

    fireEvent.click(await screen.findByRole("button", { name: "Edit connection" }));
    const host = await screen.findByRole("textbox", { name: /^Host/ });
    expect((host as HTMLInputElement).value).toBe("db.local");
    fireEvent.change(host, { target: { value: "legacy.internal" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenLastCalledWith("src_1", {
      engine: "postgresql", access: { host: "legacy.internal" },
    }));
    expect(getSourceAccess).not.toHaveBeenCalled();
  });

  it("tests the saved connection without fetching credentials and hides writer actions for a viewer", async () => {
    testStored.mockResolvedValue({ ok: true });
    await renderRecord({ mode: "show", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: copy["sources.test"] }));
    await waitFor(() => expect(testStored).toHaveBeenCalledWith("src_1", {}));
    expect(await screen.findByText(copy["sources.test.success"])).toBeTruthy();
    expect(getSourceAccess).not.toHaveBeenCalled();
    cleanup();

    getSource.mockResolvedValue({ source: { ...LEDGER, can_write: false } });
    await renderRecord({ mode: "show", sourceId: "src_1" });
    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.test"] })).toBeNull();
    expect(screen.queryByRole("link", { name: copy["sources.edit"] })).toBeNull();
    expect(screen.queryByRole("button", { name: copy["sources.delete"] })).toBeNull();
  });

  it("keeps a draft probe current during metadata edits and preserves untouched saved text", async () => {
    const saved = { ...LEDGER, description: "  imported notes  " };
    getSource.mockResolvedValue({ source: saved });
    getAccessSchema.mockResolvedValue({ schema: { properties: { host: { type: "string" } }, required: ["host"] } });
    let finishProbe!: (result: { ok: boolean }) => void;
    testStored.mockImplementationOnce(() => new Promise((resolve) => { finishProbe = resolve; }));
    patchSource.mockResolvedValue({ source: { ...saved, name: "Ledger West" } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Edit connection" }));
    const host = await screen.findByRole("textbox", { name: /^Host/ });
    fireEvent.change(host, { target: { value: "another.internal" } });
    fireEvent.click(screen.getByRole("button", { name: copy["sources.test"] }));
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Ledger West" } });
    await act(async () => finishProbe({ ok: true }));
    expect(screen.getByText(copy["sources.test.success"])).toBeTruthy();
    expect(notify).toHaveBeenCalledWith(expect.objectContaining({ type: "success" }));
    fireEvent.change(host, { target: { value: saved.access.host } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", { name: "Ledger West" }));
  });

  it("retries access loading, tests an edited draft and discards obsolete probe feedback", async () => {
    getAccessSchema.mockResolvedValue({ schema: { properties: { host: { type: "string" } }, required: ["host"] } });
    getSourceAccess.mockRejectedValueOnce(new ApiError(503, "UNAVAILABLE", "Unavailable"));
    let finishProbe!: (result: { ok: boolean }) => void;
    testStored.mockImplementationOnce(() => new Promise((resolve) => { finishProbe = resolve; }));
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    const editConnection = await screen.findByRole("button", { name: "Edit connection" });
    fireEvent.click(editConnection);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: /^Host/ })).toBeNull();
    fireEvent.click(editConnection);
    const host = await screen.findByRole("textbox", { name: /^Host/ });
    fireEvent.change(host, { target: { value: "second.internal" } });
    fireEvent.click(screen.getByRole("button", { name: copy["sources.test"] }));
    expect(testStored).toHaveBeenCalledWith("src_1", {
      engine: "postgresql",
      access: { host: "second.internal", password: "secret" },
    });
    expect((screen.getByRole("button", { name: copy["jobs.refresh"] }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(host, { target: { value: "third.internal" } });
    await act(async () => finishProbe({ ok: true }));
    expect(screen.queryByText(copy["sources.test.success"])).toBeNull();
    expect(patchSource).not.toHaveBeenCalled();
  });

  it.each([null, { start: "23:00", end: "02:00" }])(
    "omits the unchanged snapshot window (%j) when renaming a Source",
    async (snapshot_window) => {
      const source = { ...LEDGER, snapshot_window };
      getSource.mockResolvedValue({ source });
      patchSource.mockResolvedValue({ source: { ...source, name: "Ledger West" } });
      await renderRecord({ mode: "edit", sourceId: "src_1" });
      fireEvent.change(await screen.findByLabelText(/^Name/), { target: { value: "Ledger West" } });
      fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
      await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({ name: "Ledger West" })));
      expect(patchSource.mock.calls[0][1]).not.toHaveProperty("snapshot_window");
    },
  );

  it("retains capture credentials by default without loading a capture secret", async () => {
    getSource.mockResolvedValue({ source: { ...LEDGER, capture_credential_set: true, capture_state: "configured", schedule_timezone: "Asia/Tokyo" } });
    patchSource.mockResolvedValue({ source: LEDGER });
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    expect(await screen.findByText("Asia/Tokyo")).toBeTruthy();
    expect(screen.getByText("Capture credential")).toBeTruthy();
    expect(screen.queryByLabelText(/^Capture password/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalled());
    expect(patchSource.mock.calls[0][1]).not.toHaveProperty("capture_credential");
    expect(getSourceAccess).not.toHaveBeenCalled();
  });

  it("replaces capture credentials explicitly and clears the drafts after save", async () => {
    patchSource.mockResolvedValue({ source: { ...LEDGER, capture_credential_set: true } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
    const username = screen.getByLabelText(/^Capture username/) as HTMLInputElement;
    const password = screen.getByLabelText(/^Capture password/) as HTMLInputElement;
    expect(username.value).toBe("");
    expect(password.value).toBe("");
    fireEvent.change(username, { target: { value: " capture-user " } });
    fireEvent.change(password, { target: { value: " replacement-value " } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({
      capture_credential: { username: " capture-user ", password: " replacement-value " },
    })));
    await waitFor(() => expect(screen.queryByLabelText(/^Capture password/)).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Replace capture credential" }));
    expect((screen.getByLabelText(/^Capture username/) as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText(/^Capture password/) as HTMLInputElement).value).toBe("");
  });

  it("clears capture explicitly and retains it again on the next save", async () => {
    getSource.mockResolvedValue({ source: { ...LEDGER, capture_credential_set: true } });
    patchSource.mockResolvedValue({ source: { ...LEDGER, capture_credential_set: false } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Clear capture credential" }));
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({ capture_credential: null })));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Clear capture credential" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledTimes(2));
    expect(patchSource.mock.calls[1][1]).not.toHaveProperty("capture_credential");
  });

  it("replaces the loaded snapshot window when only its end changes", async () => {
    getSource.mockResolvedValue({ source: { ...LEDGER, snapshot_window: { start: "23:00", end: "01:00" } } });
    const replacement = { start: "23:00", end: "02:00" };
    patchSource.mockResolvedValue({ source: { ...LEDGER, snapshot_window: replacement } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.change(await screen.findByRole("textbox", { name: /^Window end/ }), { target: { value: "02:00" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({ snapshot_window: replacement })));
  });

  it("validates the window and saves a cross-midnight interval in the Schedule Timezone", async () => {
    getSource.mockResolvedValue({ source: { ...LEDGER, schedule_timezone: "Pacific/Auckland" } });
    patchSource.mockResolvedValue({ source: { ...LEDGER, snapshot_window: { start: "23:00", end: "02:00" }, schedule_timezone: "Pacific/Auckland" } });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    expect(await screen.findByText("Pacific/Auckland")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Any time" }));
    const start = screen.getByRole("textbox", { name: /^Window start/ });
    const end = screen.getByRole("textbox", { name: /^Window end/ });
    fireEvent.change(start, { target: { value: "23:00" } });
    fireEvent.change(end, { target: { value: "23:00" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    expect(await screen.findByText("Start and end must differ")).toBeTruthy();
    expect(patchSource).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("textbox", { name: /^Window end/ }), { target: { value: "24:00" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    expect(screen.getByRole("textbox", { name: /^Window end/ }).getAttribute("aria-invalid")).toBe("true");
    expect(patchSource).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("textbox", { name: /^Window end/ }), { target: { value: "02:00" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({ snapshot_window: { start: "23:00", end: "02:00" } })));
    expect(patchSource.mock.calls[0][1]).not.toHaveProperty("schedule_timezone");
    fireEvent.click(screen.getByRole("switch", { name: "Any time" }));
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalledWith("src_1", expect.objectContaining({ snapshot_window: null })));
  });

  it("requires both capture fields and preserves the draft when scope locking rejects save", async () => {
    patchSource.mockRejectedValue(new ApiError(409, "SOURCE_CAPTURE_SCOPE_LOCKED", "Capture scope is locked"));
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
    fireEvent.change(screen.getByLabelText(/^Capture username/), { target: { value: "capture-user" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    expect(await screen.findByText("Required")).toBeTruthy();
    expect(patchSource).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/^Capture password/, { selector: "input" }), { target: { value: "draft-value" } });
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByLabelText(/^Capture password/, { selector: "input" }) as HTMLInputElement).value).toBe("draft-value");
  });

  it("creates with a separate capture credential and an any-time window", async () => {
    const prior = window.location;
    const locationReplace = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...prior, replace: locationReplace } });
    createSource.mockResolvedValue({ source: LEDGER });
    try {
      await renderRecord({ mode: "create" });
      fireEvent.change(await screen.findByLabelText(/^Key/), { target: { value: "ledger" } });
      fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Ledger" } });
      fireEvent.click(screen.getByRole("button", { name: "Show capture settings" }));
      expect(screen.getByText(copy["sources.capture.timezonePending"])).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
      fireEvent.change(screen.getByLabelText(/^Capture username/), { target: { value: "capture-user" } });
      fireEvent.change(screen.getByLabelText(/^Capture password/), { target: { value: "draft-value" } });
      fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
      await waitFor(() => expect(locationReplace).toHaveBeenCalledWith("/console/sources/src_1/edit"));
      expect(createSource).toHaveBeenCalledWith(expect.objectContaining({ capture_credential: { username: "capture-user", password: "draft-value" }, snapshot_window: null, access: {} }));
      expect(screen.queryByLabelText(/^Capture password/)).toBeNull();
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: prior });
    }
  });

  it("checks a stored source without a capture secret and sends a draft capture login when replacing", async () => {
    checkStored.mockResolvedValue({
      ok: true,
      credential: "stored",
      stages: [
        { key: "connectivity", status: "pass", items: [] },
        { key: "privileges", status: "pass", items: [] },
        { key: "changelog", status: "pass", items: [{ key: "wal_level", result: "pass" }] },
        { key: "tables", status: "pass", items: [], tables: { total: 0, truncated: false, limit: 200, items: [] } },
      ],
    });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    await waitFor(() => expect(checkStored).toHaveBeenCalledWith("src_1", {}));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(copy["sources.precheck.advisory"])).toBeTruthy();
    expect(within(dialog).getByText(copy["sources.precheck.credential.stored"])).toBeTruthy();
    expect(within(dialog).getByRole("list", { name: copy["sources.precheck.stages"] })).toBeTruthy();
    expect(within(dialog).queryByText(copy["sources.precheck.tables.none"])).toBeNull();
    expect(within(dialog).queryByText(copy["sources.precheck.item.wal_level"])).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: /Table capture/ }));
    expect(within(dialog).getByText(copy["sources.precheck.tables.none"])).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: copy["form.dialog.close"] }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText(copy["sources.precheck.advisory"])).toBeNull();
    expect(checkStored).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    expect(checkStored).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText("Required").length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText(/^Capture username/, { selector: "input" }), { target: { value: "capture-user" } });
    fireEvent.change(screen.getByLabelText(/^Capture password/, { selector: "input" }), { target: { value: "draft-value" } });
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    await waitFor(() => expect(checkStored).toHaveBeenLastCalledWith("src_1", {
      capture_credential: { username: "capture-user", password: "draft-value" },
    }));
    const again = await screen.findByRole("dialog");
    expect(within(again).queryByText(copy["sources.precheck.item.wal_level"])).toBeNull();
    expect(within(again).queryByText(copy["sources.precheck.tables.none"])).toBeNull();
  });

  it("renders capture check failures and keeps the button off a read-only source", async () => {
    checkStored.mockResolvedValue({
      ok: true,
      credential: "access",
      stages: [
        { key: "connectivity", status: "pass", items: [] },
        { key: "privileges", status: "pass", items: [] },
        {
          key: "changelog",
          status: "fail",
          items: [
            { key: "wal_level", result: "fail", observed: "replica", action: "set_wal_level" },
            { key: "retention", result: "blocked", blocked_by: "wal_level" },
          ],
        },
        {
          key: "tables",
          status: "fail",
          items: [],
          tables: {
            total: 3,
            truncated: true,
            limit: 200,
            items: [
              { name: "public.orders", result: "fail", cause: "schema", observed: "unpublished" },
              { name: "public.customers", result: "pass" },
            ],
          },
        },
      ],
    });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(copy["sources.precheck.item.wal_level"])).toBeTruthy();
    expect(within(dialog).getByText(copy["sources.precheck.action.set_wal_level"])).toBeTruthy();
    expect(within(dialog).getByText(copy["sources.precheck.note.access_credential"])).toBeTruthy();
    expect(within(dialog).queryByText(copy["sources.precheck.item.retention"])).toBeNull();
    expect(within(dialog).queryByText("public.orders")).toBeNull();
    expect(within(dialog).queryByText("public.customers")).toBeNull();
    expect(within(dialog).getByText("1 failing, 0 blocked, 1 passing")).toBeTruthy();
    expect(within(dialog).getByText("Checked 2 of 3 tables, in name order")).toBeTruthy();
    expect(within(dialog).getByRole("list", { name: copy["sources.precheck.tables.causes"] })).toBeTruthy();
    const unpublished = within(dialog).getByRole("button", { name: /Capture shape/ });
    expect(unpublished.textContent).toContain("Observed: unpublished");
    expect(unpublished.textContent).toContain("1 tables");
    fireEvent.click(within(dialog).getByRole("button", { name: "1 blocked by an earlier condition" }));
    expect(within(dialog).getByText(copy["sources.precheck.item.retention"])).toBeTruthy();
    expect(within(dialog).getByText("Blocked by WAL level")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Show table details (2)" }));
    expect(within(dialog).getByText("public.orders")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("radio", { name: "Pass (1)" }));
    expect(within(dialog).getByText("public.customers")).toBeTruthy();
    expect(within(dialog).queryByText("public.orders")).toBeNull();
    fireEvent.click(within(dialog).getByRole("radio", { name: "All (2)" }));
    expect(within(dialog).getByText("public.orders")).toBeTruthy();
    expect(within(dialog).getByText("public.customers")).toBeTruthy();
    cleanup();

    getSource.mockResolvedValue({ source: { ...LEDGER, can_write: false } });
    await renderRecord({ mode: "show", sourceId: "src_1" });
    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.precheck.check"] })).toBeNull();
  });

  it("sends the draft access when checking a source that has not been saved", async () => {
    checkDraft.mockResolvedValue({
      ok: false,
      code: "SOURCE_CAPTURE_CHECK_FAILED",
      stages: [
        {
          key: "connectivity",
          status: "fail",
          items: [
            { key: "endpoint_connection", result: "fail", action: "connect_failed" },
            { key: "catalog_scope", result: "blocked", blocked_by: "endpoint_connection" },
          ],
        },
        { key: "privileges", status: "blocked", blocked_by: "endpoint_connection", items: [] },
        {
          key: "changelog",
          status: "blocked",
          blocked_by: "endpoint_connection",
          items: [{ key: "wal_level", result: "blocked", blocked_by: "endpoint_connection" }],
        },
        {
          key: "tables",
          status: "blocked",
          blocked_by: "endpoint_connection",
          items: [],
          tables: { total: 0, truncated: false, limit: 200, items: [] },
        },
      ],
    });
    await renderRecord({ mode: "create" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    notify.mockClear();
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    await waitFor(() => expect(checkDraft).toHaveBeenCalledWith({ engine: "postgresql", access: {} }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(copy["sources.precheck.failed"])).toBeTruthy();
    expect(within(dialog).getByText(copy["sources.precheck.action.connect_failed"])).toBeTruthy();
    expect(within(dialog).queryByText(copy["sources.precheck.item.wal_level"])).toBeNull();
    expect(within(dialog).queryByText(copy["sources.precheck.item.catalog_scope"])).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "1 blocked by an earlier condition" }));
    expect(within(dialog).getByText(copy["sources.precheck.item.catalog_scope"])).toBeTruthy();
    expect(within(dialog).getByText("Blocked by Server connection")).toBeTruthy();
    expect(notify).not.toHaveBeenCalled();
  });

  it("groups table capture results and keeps the detail list paged", async () => {
    const failing = Array.from({ length: 11 }, (_, index) => ({
      name: `public.table_${String(index + 1).padStart(2, "0")}`,
      result: "fail" as const,
      cause: "schema" as const,
      observed: "unpublished",
    }));
    checkStored.mockResolvedValue({
      ok: true,
      credential: "stored",
      stages: [
        { key: "connectivity", status: "pass", items: [] },
        { key: "privileges", status: "pass", items: [] },
        { key: "changelog", status: "pass", items: [] },
        {
          key: "tables",
          status: "fail",
          items: [],
          tables: {
            total: 15,
            truncated: false,
            limit: 200,
            items: [
              ...failing,
              { name: "public.secret", result: "fail", cause: "permission", observed: "select=0" },
              { name: "public.mystery", result: "fail", cause: "schema", observed: "name_rejected" },
              { name: "public.held", result: "blocked", blocked_by: "wal_level" },
              { name: "public.quiet", result: "pass" },
            ],
          },
        },
      ],
    });
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("button", { name: "Show capture settings" }));
    fireEvent.click(screen.getByRole("button", { name: copy["sources.precheck.check"] }));
    const dialog = await screen.findByRole("dialog");

    expect(within(dialog).queryByText("public.table_01")).toBeNull();
    expect(within(dialog).getByText("13 failing, 1 blocked, 1 passing")).toBeTruthy();
    const causes = within(dialog).getByRole("list", { name: copy["sources.precheck.tables.causes"] });
    const grouped = within(causes).getAllByRole("listitem").map((item) => item.textContent ?? "");
    expect(grouped[0]).toContain("Capture shape");
    expect(grouped[0]).toContain("11 tables");
    expect(grouped[1]).toContain("Read permission");
    expect(grouped[1]).toContain("1 tables");
    expect(grouped[2]).toContain("Observed: name_rejected");
    expect(grouped[3]).toContain("Blocked by WAL level");

    fireEvent.click(within(dialog).getByRole("button", { name: "Show table details (15)" }));
    expect(within(dialog).getByText("public.table_01")).toBeTruthy();
    expect(within(dialog).queryByText("public.table_11")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Page 2" }));
    expect(within(dialog).getByText("public.table_11")).toBeTruthy();
    expect(within(dialog).getByText("public.quiet")).toBeTruthy();
    expect(within(dialog).queryByText("public.table_01")).toBeNull();

    const search = within(dialog).getByRole("textbox", { name: copy["sources.precheck.tables.search"] });
    fireEvent.change(search, { target: { value: "TABLE_11" } });
    expect(within(dialog).getByText("public.table_11")).toBeTruthy();
    expect(within(dialog).queryByText("public.quiet")).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Page 2" })).toBeNull();
    fireEvent.change(search, { target: { value: "missing" } });
    expect(within(dialog).getByText(copy["sources.precheck.tables.empty"])).toBeTruthy();
    expect(within(dialog).queryByText("public.table_11")).toBeNull();
    fireEvent.change(search, { target: { value: "" } });
    expect(within(dialog).getByText("public.table_01")).toBeTruthy();

    fireEvent.click(within(dialog).getByRole("radio", { name: "Blocked (1)" }));
    expect(within(dialog).getByText("public.held")).toBeTruthy();
    expect(within(dialog).queryByText("public.mystery")).toBeNull();
    fireEvent.click(within(dialog).getByRole("radio", { name: "Pass (1)" }));
    expect(within(dialog).getByText("public.quiet")).toBeTruthy();
    expect(within(dialog).queryByText("public.held")).toBeNull();

    fireEvent.click(within(dialog).getByRole("button", { name: copy["sources.precheck.tables.details.hide"] }));
    expect(within(dialog).queryByRole("textbox", { name: copy["sources.precheck.tables.search"] })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: /Read permission/ }));
    expect(within(dialog).getByRole("radio", { name: "Fail (13)", checked: true })).toBeTruthy();
    expect(within(dialog).getByText("public.table_01")).toBeTruthy();
    expect(within(dialog).queryByText("public.quiet")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Page 2" }));
    expect(within(dialog).getByText("public.secret")).toBeTruthy();
    expect(within(dialog).queryByText("public.table_01")).toBeNull();
  });

  it("sends an edit visit without write permission back to show and keeps the tab", async () => {
    gate.canEdit = false;
    search.value = "tab=diffs";
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/console/sources/src_1?tab=diffs"),
    );
    expect(getSource).not.toHaveBeenCalled();
    expect(getSourceAccess).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("keeps the edit form mounted while the diffs tab is selected", async () => {
    search.value = "tab=diffs";
    patchSource.mockResolvedValue({ source: LEDGER });
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    const diffs = await screen.findByRole("tab", { name: copy["structureDiffs.title"] });
    expect(diffs.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByLabelText(/^Name/, { selector: "input", hidden: true })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(patchSource).toHaveBeenCalled());
  });

  it("returns to the record tab when a hidden definition field needs correction", async () => {
    await renderRecord({ mode: "edit", sourceId: "src_1" });
    const name = await screen.findByLabelText(/^Name/);
    fireEvent.change(name, { target: { value: "" } });
    fireEvent.click(screen.getByRole("tab", { name: copy["structureDiffs.title"] }));
    fireEvent.click(screen.getByRole("button", { name: copy["common.save"] }));
    await waitFor(() => expect(screen.getByRole("tab", { name: copy["sources.tabs.record"] }).getAttribute("aria-selected")).toBe("true"));
    expect(patchSource).not.toHaveBeenCalled();
    await waitFor(() => expect(document.activeElement).toBe(name));
  });

  it("shows delete on show and edit when the actor can delete", async () => {
    await renderRecord({ mode: "show", sourceId: "src_1" });
    const showDelete = await screen.findByRole("button", { name: copy["sources.delete"] });
    expect((showDelete as HTMLButtonElement).disabled).toBe(true);
    cleanup();

    await renderRecord({ mode: "edit", sourceId: "src_1" });
    const editDelete = await screen.findByRole("button", { name: copy["sources.delete"] });
    expect((editDelete as HTMLButtonElement).disabled).toBe(true);
  });

  it("hides delete on show and edit when the actor cannot delete", async () => {
    gate.canDelete = false;
    await renderRecord({ mode: "show", sourceId: "src_1" });
    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.delete"] })).toBeNull();
    cleanup();

    await renderRecord({ mode: "edit", sourceId: "src_1" });
    expect(await screen.findByRole("button", { name: copy["common.save"] })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.delete"] })).toBeNull();
  });

  it("confirms delete of a disabled source and returns to the list", async () => {
    getSource.mockResolvedValue({ source: { ...LEDGER, status: "disabled" } });
    deleteSource.mockResolvedValue(undefined);
    const assign = vi.fn();
    const prior = window.location;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { assign, href: prior.href },
    });
    try {
      await renderRecord({ mode: "show", sourceId: "src_1" });

      fireEvent.click(await screen.findByRole("button", { name: copy["sources.delete"] }));
      const dialog = await screen.findByRole("dialog", {
        name: copy["sources.delete.confirmTitle"],
      });
      expect(within(dialog).getByText(copy["sources.delete.consequence"])).toBeTruthy();
      fireEvent.click(within(dialog).getByRole("button", { name: copy["sources.delete"] }));

      await waitFor(() => expect(deleteSource).toHaveBeenCalledWith("src_1"));
      await waitFor(() => expect(assign).toHaveBeenCalledWith("/console/sources"));
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: prior });
    }
  });

  it("lists this source's diffs and links each one to the detail route", async () => {
    await renderRecord({ mode: "show", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("tab", { name: copy["structureDiffs.title"] }));

    await waitFor(() => {
      expect(
        document.querySelector('a[href="/console/sources/src_1/structure-diffs/diff_1"]'),
      ).toBeTruthy();
    });
    expect(listStructureDiffs).toHaveBeenCalled();
  });

  it("shows members to a manager and writes a user at viewer", async () => {
    permissions.data = ["sources:read", "sources:write", "sources:access_manage"];
    listSourceMemberships.mockResolvedValue({
      items: [
        {
          id: "mem_ada",
          subject: { type: "user", id: "usr_ada", display_name: "Ada", missing: false },
          target: "src_1",
          level: "steward",
          created_at: "2026-09-10T04:00:00Z",
          updated_at: "2026-09-10T04:00:00Z",
        },
      ],
    });
    createSourceMembership.mockResolvedValue({ membership: { id: "mem_new" } });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    fireEvent.click(await screen.findByRole("tab", { name: copy["sources.tabs.members"] }));
    expect(await screen.findByText("Ada")).toBeTruthy();
    expect(screen.getByText(copy["sources.membership.level.steward"])).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: copy["sources.membership.add"] }));
    const dialog = await screen.findByRole("dialog", { name: copy["sources.membership.add"] });
    const level = within(dialog).getByRole("combobox", { name: copy["sources.membership.level"] });
    fireEvent.mouseDown(level);
    const levelList = screen.getAllByRole("listbox", { hidden: true }).find((list) =>
      within(list).queryByRole("option", {
        name: copy["sources.membership.level.viewer"],
        hidden: true,
      }),
    );
    expect(levelList).toBeTruthy();
    expect(
      within(levelList!).getAllByRole("option", { hidden: true }).map((option) => option.textContent),
    ).toEqual([
      copy["sources.membership.level.viewer"],
      copy["sources.membership.level.steward"],
      copy["sources.membership.level.maintainer"],
    ]);
    fireEvent.click(within(levelList!).getByRole("option", { name: copy["sources.membership.level.viewer"], hidden: true }));
    fireEvent.click(within(dialog).getByRole("button", { name: /^Subject/ }));
    await waitFor(() => expect(userSearch).toHaveBeenCalled(), { timeout: 10000 });
    fireEvent.click(await screen.findByRole("option", { name: /Ada/, hidden: true }));
    fireEvent.click(within(dialog).getByRole("button", { name: copy["sources.membership.add"] }));

    await waitFor(() => expect(createSourceMembership).toHaveBeenCalled());
    expect(createSourceMembership).toHaveBeenCalledWith("src_1", {
      subject: { type: "user", id: "usr_ada" },
      level: "viewer",
    });
  });

  it("changes and deletes a membership through the source routes", async () => {
    permissions.data = ["sources:access_manage", "sources:read"];
    listSourceMemberships.mockResolvedValue({
      items: [
        {
          id: "mem_ada",
          subject: { type: "role", id: "role_1", display_name: "Analyst", missing: false },
          target: "src_1",
          level: "viewer",
          created_at: "2026-09-10T04:00:00Z",
          updated_at: "2026-09-10T04:00:00Z",
        },
      ],
    });
    changeSourceMembership.mockResolvedValue({ membership: { id: "mem_ada" } });
    deleteSourceMembership.mockResolvedValue(undefined);
    await renderRecord({ mode: "show", sourceId: "src_1" });
    fireEvent.click(await screen.findByRole("tab", { name: copy["sources.tabs.members"] }));
    fireEvent.click(await screen.findByRole("button", { name: copy["sources.membership.change"] }));
    const dialog = await screen.findByRole("dialog", { name: copy["sources.membership.change"] });
    expect(within(dialog).getByText("Analyst")).toBeTruthy();
    expect(within(dialog).queryByRole("combobox", { name: copy["sources.membership.subjectKind"] })).toBeNull();
    fireEvent.mouseDown(within(dialog).getByRole("combobox", { name: copy["sources.membership.level"] }));
    fireEvent.click(
      screen.getByRole("option", { name: copy["sources.membership.level.steward"], hidden: true }),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: copy["sources.membership.change"] }));
    await waitFor(() =>
      expect(changeSourceMembership).toHaveBeenCalledWith("src_1", "mem_ada", "steward"),
    );

    fireEvent.click(screen.getByRole("button", { name: copy["sources.membership.remove"] }));
    const confirm = await screen.findByRole("dialog", { name: copy["sources.membership.removeTitle"] });
    fireEvent.click(within(confirm).getByRole("button", { name: copy["sources.membership.remove"] }));
    await waitFor(() => expect(deleteSourceMembership).toHaveBeenCalledWith("src_1", "mem_ada"));
  });

  it("lets a maintainer read members and hides write controls", async () => {
    listSourceMemberships.mockResolvedValue({
      items: [
        {
          id: "mem_ada",
          subject: { type: "user", id: "usr_ada", display_name: "Ada", missing: false },
          target: "src_1",
          level: "viewer",
          created_at: "2026-09-10T04:00:00Z",
          updated_at: "2026-09-10T04:00:00Z",
        },
      ],
    });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    fireEvent.click(await screen.findByRole("tab", { name: copy["sources.tabs.members"] }));
    expect(await screen.findByText("Ada")).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.membership.add"] })).toBeNull();
    expect(screen.queryByRole("button", { name: copy["sources.membership.change"] })).toBeNull();
    expect(screen.queryByRole("button", { name: copy["sources.membership.remove"] })).toBeNull();
  });

  it("labels a missing subject and offers only delete to a manager", async () => {
    permissions.data = ["sources:access_manage", "sources:read"];
    listSourceMemberships.mockResolvedValue({
      items: [
        {
          id: "mem_gone",
          subject: { type: "group", id: "grp_gone", display_name: null, missing: true },
          target: "src_1",
          level: "viewer",
          created_at: "2026-09-10T04:00:00Z",
          updated_at: "2026-09-10T04:00:00Z",
        },
      ],
    });
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    fireEvent.click(await screen.findByRole("tab", { name: copy["sources.tabs.members"] }));
    expect(await screen.findByText(copy["sources.membership.subjectMissing"])).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["sources.membership.change"] })).toBeNull();
    expect(screen.getByRole("button", { name: copy["sources.membership.remove"] })).toBeTruthy();
  });

  it("omits the members tab when the caller cannot list memberships", async () => {
    listSourceMemberships.mockRejectedValue(
      new ApiError(403, "AUTH_FORBIDDEN", "Membership list refused"),
    );
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    await waitFor(() => expect(listSourceMemberships).toHaveBeenCalledWith("src_1"));
    expect(screen.queryByRole("tab", { name: copy["sources.tabs.members"] })).toBeNull();
    expect(screen.queryByRole("button", { name: copy["sources.membership.add"] })).toBeNull();
  });

  it("shows identity fields for access manage without opening the access document", async () => {
    permissions.data = ["sources:access_manage"];
    gate.canEdit = false;
    listSources.mockResolvedValue({
      items: [
        {
          id: "src_1",
          key: "ledger",
          name: "Ledger",
          kind: "database",
          engine: "postgresql",
          status: "active",
        },
      ],
      total: 1,
      limit: 100,
      offset: 0,
    });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("tab", { name: copy["sources.tabs.members"] })).toBeTruthy();
    expect(screen.getByText("ledger")).toBeTruthy();
    expect(screen.getByText(copy["sources.engines.postgresql"])).toBeTruthy();
    expect(screen.getByText(copy["sources.status.active"])).toBeTruthy();
    expect(screen.queryByText(copy["sources.capture.credential"])).toBeNull();
    expect(screen.queryByText(copy["sources.capture.timezone"])).toBeNull();
    expect(screen.queryByRole("heading", { name: copy["sources.workflow.connection"] })).toBeNull();
    expect(screen.queryByRole("button", { name: copy["sources.test"] })).toBeNull();
    expect(screen.queryByRole("tab", { name: copy["structureDiffs.title"] })).toBeNull();
    expect(screen.queryByLabelText(copy["sources.fields.description"])).toBeNull();
    expect(document.querySelector('a[href*="structure-diffs"]')).toBeNull();
    expect(getSource).not.toHaveBeenCalled();
    expect(getSourceAccess).not.toHaveBeenCalled();
    expect(getAccessSchema).not.toHaveBeenCalled();
  });

  it("keeps an identity record in display mode on the edit route", async () => {
    permissions.data = ["sources:access_manage", "sources:write"];
    listSources.mockResolvedValue({
      items: [
        {
          id: "src_1",
          key: "ledger",
          name: "Ledger",
          kind: "database",
          engine: "postgresql",
          status: "active",
        },
      ],
      total: 1,
      limit: 100,
      offset: 0,
    });
    await renderRecord({ mode: "edit", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["common.save"] })).toBeNull();
    expect(screen.queryByRole("link", { name: copy["sources.edit"] })).toBeNull();
    expect(document.querySelector("form")).toBeNull();
    expect(getSource).not.toHaveBeenCalled();
    expect(getAccessSchema).not.toHaveBeenCalled();
  });

  it("does not describe a refused membership list as an empty tab", async () => {
    let calls = 0;
    listSourceMemberships.mockImplementation(() => {
      calls += 1;
      if (calls === 1) return Promise.resolve({ items: [] });
      return Promise.reject(new ApiError(403, "AUTH_FORBIDDEN", "Membership list refused"));
    });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    fireEvent.click(await screen.findByRole("tab", { name: copy["sources.tabs.members"] }));
    expect(await screen.findByText(copy["problems.unknown"])).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.queryByText(copy["sources.membership.empty"])).toBeNull();
    expect(screen.queryByRole("button", { name: copy["status.unloaded"] })).toBeNull();
  });

  it("shows not-found when a reader has no level, without a retry notice", async () => {
    permissions.data = ["sources:read"];
    getSource.mockRejectedValue(
      new ApiError(404, "SOURCE_NOT_FOUND", "Source not found", "req-absent"),
    );
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: copy["layout.notFound.title"] })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["status.unloaded"] })).toBeNull();
    expect(screen.queryByText(copy["problems.unknown"])).toBeNull();
    expect(screen.queryByText("Source not found")).toBeNull();
    expect(screen.queryByText("Ledger")).toBeNull();
    expect(listSources).not.toHaveBeenCalled();
    expect(getAccessSchema).not.toHaveBeenCalled();
  });

  it("keeps a reader load failure as unloaded with one retry notice", async () => {
    permissions.data = ["sources:read"];
    getSource.mockRejectedValue(new ApiError(500, "NO_SUCH_CODE", "boom", "req-down"));
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("button", { name: copy["status.unloaded"] })).toBeTruthy();
    expect(await screen.findByText(copy["problems.unknown"])).toBeTruthy();
    expect(screen.queryByRole("heading", { name: copy["layout.notFound.title"] })).toBeNull();
    expect(screen.getByText(`${copy["common.requestId"]}: req-down`)).toBeTruthy();
  });

  it("shows an identity row when access manage can list a source the read missed", async () => {
    permissions.data = ["sources:access_manage", "sources:read"];
    gate.canEdit = false;
    getSource.mockRejectedValue(
      new ApiError(404, "SOURCE_NOT_FOUND", "Source not found", "req-hidden"),
    );
    listSources.mockResolvedValue({
      items: [
        {
          id: "src_1",
          key: "ledger",
          name: "Ledger",
          kind: "database",
          engine: "postgresql",
          status: "active",
        },
      ],
      total: 1,
      limit: 100,
      offset: 0,
    });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: "Ledger" })).toBeTruthy();
    expect(screen.getByText("ledger")).toBeTruthy();
    expect(screen.getByText(copy["sources.engines.postgresql"])).toBeTruthy();
    expect(screen.queryByRole("heading", { name: copy["layout.notFound.title"] })).toBeNull();
    expect(screen.queryByText(copy["problems.unknown"])).toBeNull();
    expect(getSourceAccess).not.toHaveBeenCalled();
    expect(getAccessSchema).not.toHaveBeenCalled();
  });

  it("shows not-found when access manage cannot list the missing source either", async () => {
    permissions.data = ["sources:access_manage", "sources:read"];
    getSource.mockRejectedValue(
      new ApiError(404, "SOURCE_NOT_FOUND", "Source not found", "req-missing"),
    );
    listSources.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
    await renderRecord({ mode: "show", sourceId: "src_1" });

    expect(await screen.findByRole("heading", { name: copy["layout.notFound.title"] })).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["status.unloaded"] })).toBeNull();
    expect(screen.queryByText(copy["problems.unknown"])).toBeNull();
    expect(listSources).toHaveBeenCalled();
  });
});
