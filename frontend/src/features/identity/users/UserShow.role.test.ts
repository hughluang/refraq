/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/locales/en-US/common.json";
import type { RoleRow } from "@/features/identity/roles/types";
import type { UserRow } from "@/features/identity/users/types";
import { ApiError } from "@/lib/api";
import { ConsoleNotifications } from "@/providers/notification-provider";

const copy = en as Record<string, string>;
const translate = (key: string, options?: Record<string, string>) => {
  const template = copy[key] ?? key;
  if (!options) return template;
  return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) => options[name] ?? "");
};
const USER_ID = "usr_ada";
const canWrite = vi.hoisted(() => ({ value: true }));
const heldPermissions = vi.hoisted(() => ({ value: ["users:read"] as string[] }));
const getUser = vi.hoisted(() => vi.fn());
const replaceUserRoles = vi.hoisted(() => vi.fn());
const getUserEffectivePermissions = vi.hoisted(() => vi.fn());
const listRoles = vi.hoisted(() => vi.fn());
const reloadIdentity = vi.hoisted(() => vi.fn());
const notify = vi.hoisted(() => vi.fn());
const sessionUser = vi.hoisted(() => ({
  id: null as string | null,
  permissions: ["console:access", "users:write"] as string[],
}));

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => translate,
  useNotification: () => ({ open: notify }),
  useCan: () => ({ data: { can: canWrite.value } }),
  usePermissions: () => ({ data: heldPermissions.value }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
}));

vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => `/console/users/${USER_ID}`,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/providers/session-store", () => ({
  useSessionStore: (selector?: (state: { user: { id: string; permissions: string[] } | null }) => unknown) =>
    selector ? selector({ user: sessionUser.id ? { id: sessionUser.id, permissions: ["users:read"] } : null }) : { user: null },
  getCurrentUser: () =>
    sessionUser.id
      ? { id: sessionUser.id, permissions: sessionUser.permissions }
      : null,
}));

vi.mock("@/providers/auth-provider", () => ({
  reloadIdentity: () => reloadIdentity(),
}));

vi.mock("@/features/identity/subjects/api", () => ({
  getUser: (...args: unknown[]) => getUser(...args),
  getUserGroups: vi.fn().mockResolvedValue({ groups: [] }),
  getUserSubjectValues: vi.fn().mockResolvedValue({ values: {}, effective: {} }),
  listAllSubjectAttributes: vi.fn().mockResolvedValue([]),
  putUserGroups: vi.fn(),
  putUserSubjectValues: vi.fn(),
  getUserSourceAccess: vi.fn().mockResolvedValue({ items: [] }),
}));

vi.mock("@/features/identity/users/api", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/features/identity/users/api")>(),
  replaceUserRoles: (...args: unknown[]) => replaceUserRoles(...args),
  getUserEffectivePermissions: (...args: unknown[]) => getUserEffectivePermissions(...args),
}));

vi.mock("@/features/identity/roles/api", () => ({
  listRoles: (...args: unknown[]) => listRoles(...args),
  getRole: vi.fn(),
}));

function user(role: Partial<UserRow> = {}): UserRow {
  return {
    id: USER_ID,
    account: "ada",
    display_name: "Ada",
    email: null,
    locale: "en-US",
    display_timezone: null,
    roles: [{ id: "role_1", key: "analyst", name: "Analyst" }],
    roles_revision: 1,
    status: "active",
    identity_source: "local",
    last_login_at: null,
    ...role,
  };
}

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

async function renderUser() {
  const { UserShow } = await import("@/features/identity/users/UserShow");
  render(shell(createElement(UserShow, { userId: USER_ID })));
}

function operatorRole(): RoleRow {
  return {
    id: "role_2",
    key: "operator",
    name: "Operator",
    permissions: [],
    locked: false,
    user_count: 0,
  };
}

function roleControl(): HTMLElement {
  const label = screen.getByText(copy["users.fields.roles"]);
  const control = label.closest(".field-chrome");
  if (!control) throw new Error("role control missing");
  return control as HTMLElement;
}

function rolePills(): string[] {
  return [...roleControl().querySelectorAll(".mantine-Pill-label")].map(
    (node) => node.textContent ?? "",
  );
}

async function chooseOperator() {
  listRoles.mockResolvedValue({
    items: [operatorRole()],
    total: 1,
    limit: 20,
    offset: 0,
  });
  await waitFor(() => {
    expect(rolePills().some((label) => label.includes("Analyst"))).toBe(true);
  });
  const input = roleControl().querySelector("input");
  if (!input) throw new Error("role control missing");
  fireEvent.focus(input);
  fireEvent.click(await screen.findByRole("option", { name: /Operator/ }));
  await waitFor(() => {
    expect(roleControl().textContent).toContain("Operator");
  });
}

describe("User role binding", () => {
  beforeEach(() => {
    stubDomApis();
    canWrite.value = true;
    heldPermissions.value = ["users:read"];
    sessionUser.id = null;
    sessionUser.permissions = ["console:access", "users:write"];
    notify.mockClear();
    reloadIdentity.mockReset();
    reloadIdentity.mockResolvedValue(undefined);
    replaceUserRoles.mockReset();
    getUserEffectivePermissions.mockReset();
    getUserEffectivePermissions.mockResolvedValue({ items: [] });
    listRoles.mockReset();
    listRoles.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    getUser.mockResolvedValue({ user: user() });
    resetNotifications();
    void import("@/features/identity/subjects/api").then((directory) => {
      vi.mocked(directory.getUserGroups).mockResolvedValue({ groups: [] });
      vi.mocked(directory.getUserSubjectValues).mockResolvedValue({
        values: {},
        effective: {},
      });
      vi.mocked(directory.getUserSourceAccess).mockReset();
      vi.mocked(directory.getUserSourceAccess).mockResolvedValue({ items: [] });
      vi.mocked(directory.putUserGroups).mockReset();
    });
  });

  afterEach(() => {
    cleanup();
    resetNotifications();
    vi.unstubAllGlobals();
  });

  it("uses embedded groups and resolves inherited User values by definition", async () => {
    sessionUser.id = "viewer";
    const directory = await import("@/features/identity/subjects/api");
    vi.mocked(directory.getUserGroups).mockResolvedValueOnce({ groups: [{
      id: "grp_ops", key: "ops", name: "Operations", description: null, member_count: 1, created_at: "", updated_at: "",
    }] });
    vi.mocked(directory.listAllSubjectAttributes).mockResolvedValueOnce([{
      id: "att_1", key: "lead", name: "Lead", description: null, dictionary_id: null,
      value_type: "user", multi_value: false, created_at: "", updated_at: "",
    }]);
    vi.mocked(directory.getUserSubjectValues).mockResolvedValueOnce({
      values: {}, effective: { lead: ["usr_1"], note: ["usr_1"] },
    });
    vi.stubGlobal("fetch", async () => Response.json({
      items: [{ id: "usr_1", display_name: "Lee", account: "ec002" }],
    }));
    await renderUser();
    expect(await screen.findByText(/lead: Lee \(ec002\).*note: usr_1/)).toBeTruthy();
    expect(screen.getByText("Operations")).toBeTruthy();
  });

  it("shows the current role and saves a replacement", async () => {
    const saved = user({
      roles: [{ id: "role_2", key: "operator", name: "Operator" }],
    });
    replaceUserRoles.mockResolvedValue({ user: saved });
    await renderUser();

    expect(await screen.findByText("Analyst")).toBeTruthy();
    expect(screen.getByText(copy["users.fields.role.help"])).toBeTruthy();
    expect(screen.getByText(copy["users.role.membershipHint"])).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    expect(replaceUserRoles).toHaveBeenCalledWith(USER_ID, ["role_1"], 1);
    expect(await screen.findByText("Operator")).toBeTruthy();
    expect(notify).toHaveBeenCalledWith(
      expect.objectContaining({ type: "success", description: copy["users.role.saved"] }),
    );
    expect(reloadIdentity).not.toHaveBeenCalled();
  });

  it("saves a cleared role", async () => {
    getUser.mockResolvedValue({
      user: user({ roles: [] }),
    });
    replaceUserRoles.mockResolvedValue({
      user: user({ roles: [] }),
    });
    await renderUser();

    expect(await screen.findByPlaceholderText(copy["users.roles.none"])).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));
    expect(replaceUserRoles).toHaveBeenCalledWith(USER_ID, [], 1);
  });

  it("restores the loaded role when the save is refused", async () => {
    replaceUserRoles.mockRejectedValue(
      new ApiError(
        409,
        "USER_LAST_LOCAL_SUPER_ADMIN",
        "The last active local super admin cannot leave that role",
        "req-last",
      ),
    );
    await renderUser();
    await chooseOperator();

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    expect(replaceUserRoles).toHaveBeenCalledWith(USER_ID, ["role_1", "role_2"], 1);
    await waitFor(() => {
      expect(rolePills().some((label) => label.includes("Analyst"))).toBe(true);
      expect(rolePills().some((label) => label.includes("Operator"))).toBe(false);
    });
    expect(notify).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "error",
        message: copy["users.title"],
        description: copy["problems.USER_LAST_LOCAL_SUPER_ADMIN"],
      }),
    );
  });

  it("keeps the selected role when the save fails without a response", async () => {
    replaceUserRoles.mockRejectedValue(new Error("network down"));
    await renderUser();
    await chooseOperator();

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    await waitFor(() => {
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "error",
          message: copy["users.title"],
          description: copy["common.error.loadFailed"],
        }),
      );
    });
    expect(rolePills().some((label) => label.includes("Analyst"))).toBe(true);
    expect(rolePills().some((label) => label.includes("Operator"))).toBe(true);
  });

  it("hides save when the actor cannot write users", async () => {
    canWrite.value = false;
    await renderUser();

    expect(await screen.findByText("Analyst")).toBeTruthy();
    expect(screen.getByText(copy["users.fields.role.help"])).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["users.role.save"] })).toBeNull();
  });

  it("keeps a successful self-clear as saved and shows lost console access", async () => {
    sessionUser.id = USER_ID;
    heldPermissions.value = [
      "console:access",
      "users:read",
      "users:write",
      "roles:read",
    ];
    sessionUser.permissions = heldPermissions.value;
    const directory = await import("@/features/identity/subjects/api");
    vi.mocked(directory.getUserSourceAccess).mockClear();
    replaceUserRoles.mockImplementation(async () => {
      vi.mocked(directory.getUserSourceAccess).mockRejectedValue(
        new ApiError(403, "AUTH_FORBIDDEN", "Access denied", "req-self"),
      );
      getUserEffectivePermissions.mockRejectedValue(
        new ApiError(403, "AUTH_FORBIDDEN", "Access denied", "req-self"),
      );
      return { user: user({ roles: [], roles_revision: 2 }) };
    });
    reloadIdentity.mockImplementation(async () => {
      sessionUser.permissions = [];
    });
    await renderUser();
    await screen.findByText("Analyst");
    fireEvent.click(roleControl().querySelector(".mantine-Pill-remove") as HTMLElement);
    await waitFor(() => {
      expect(rolePills()).toEqual([]);
    });

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    await waitFor(() => {
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "success",
          description: copy["users.role.saved"],
        }),
      );
    });
    expect(notify).not.toHaveBeenCalledWith(expect.objectContaining({ type: "error" }));
    expect(await screen.findByText(copy["forbidden.description"])).toBeTruthy();
    expect(screen.queryByRole("button", { name: copy["users.role.save"] })).toBeNull();
    expect(directory.getUserSourceAccess).toHaveBeenCalledTimes(1);
    expect(getUserEffectivePermissions).toHaveBeenCalledTimes(1);
  });

  it("shows the missing users:read permission after a successful self role save", async () => {
    sessionUser.id = USER_ID;
    heldPermissions.value = [
      "console:access",
      "users:read",
      "users:write",
      "roles:read",
    ];
    sessionUser.permissions = heldPermissions.value;
    const directory = await import("@/features/identity/subjects/api");
    vi.mocked(directory.getUserSourceAccess).mockClear();
    replaceUserRoles.mockImplementation(async () => {
      vi.mocked(directory.getUserSourceAccess).mockRejectedValue(
        new ApiError(403, "AUTH_FORBIDDEN", "Access denied", "req-read"),
      );
      return {
        user: user({
          roles: [{ id: "role_2", key: "operator", name: "Operator" }],
          roles_revision: 2,
        }),
      };
    });
    reloadIdentity.mockImplementation(async () => {
      sessionUser.permissions = ["console:access"];
    });
    await renderUser();
    await waitFor(() => {
      expect(rolePills().some((label) => label.includes("Analyst"))).toBe(true);
    });
    await chooseOperator();
    fireEvent.click(roleControl().querySelector(".mantine-Pill-remove") as HTMLElement);
    await waitFor(() => {
      expect(rolePills().some((label) => label.includes("Analyst"))).toBe(false);
    });

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    await waitFor(() => {
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "success",
          description: copy["users.role.saved"],
        }),
      );
    });
    expect(notify).not.toHaveBeenCalledWith(expect.objectContaining({ type: "error" }));
    expect(await screen.findByText(copy["forbidden.description"])).toBeTruthy();
    expect(
      screen.getByText(
        copy["forbidden.requiredPermission"].replace("{{permission}}", "users:read"),
      ),
    ).toBeTruthy();
    expect(directory.getUserSourceAccess).toHaveBeenCalledTimes(1);
  });

  it("keeps the saved roles after losing roles:read and resubmits that set", async () => {
    sessionUser.id = USER_ID;
    heldPermissions.value = [
      "console:access",
      "users:read",
      "users:write",
      "roles:read",
    ];
    sessionUser.permissions = heldPermissions.value;
    getUserEffectivePermissions.mockResolvedValue({
      items: [{ permission: "roles:read", role_ids: ["role_1"] }],
    });
    replaceUserRoles.mockImplementation(async () => {
      getUserEffectivePermissions.mockRejectedValue(
        new ApiError(403, "AUTH_FORBIDDEN", "Access denied", "req-roles"),
      );
      return {
        user: user({
          roles: [{ id: "role_2", key: "operator", name: "Operator" }],
          roles_revision: 2,
        }),
      };
    });
    reloadIdentity.mockImplementation(async () => {
      sessionUser.permissions = ["console:access", "users:read", "users:write"];
    });
    await renderUser();
    await waitFor(() => {
      expect(rolePills().some((label) => label.includes("Analyst"))).toBe(true);
    });
    await chooseOperator();
    fireEvent.click(roleControl().querySelector(".mantine-Pill-remove") as HTMLElement);
    await waitFor(() => {
      expect(rolePills().some((label) => label.includes("Analyst"))).toBe(false);
      expect(rolePills().some((label) => label.includes("Operator"))).toBe(true);
    });

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    await waitFor(() => {
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "success",
          description: copy["users.role.saved"],
        }),
      );
    });
    expect(rolePills().some((label) => label.includes("Operator"))).toBe(true);
    expect(rolePills().some((label) => label.includes("Analyst"))).toBe(false);
    expect(screen.queryByText("roles:read")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));
    await waitFor(() => {
      expect(replaceUserRoles).toHaveBeenLastCalledWith(USER_ID, ["role_2"], 2);
    });
  });

  it("keeps a successful role save when the follow-up read fails", async () => {
    const directory = await import("@/features/identity/subjects/api");
    const saved = user({
      roles: [{ id: "role_2", key: "operator", name: "Operator" }],
      roles_revision: 2,
    });
    replaceUserRoles.mockResolvedValue({ user: saved });
    vi.mocked(directory.getUserSourceAccess).mockResolvedValueOnce({ items: [] });
    vi.mocked(directory.getUserSourceAccess).mockRejectedValueOnce(
      new ApiError(500, "INTERNAL", "Source access unavailable", "req-read"),
    );
    await renderUser();
    await chooseOperator();

    fireEvent.click(screen.getByRole("button", { name: copy["users.role.save"] }));

    await waitFor(() => {
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "success",
          description: copy["users.role.saved"],
        }),
      );
    });
    expect(notify).not.toHaveBeenCalledWith(expect.objectContaining({ type: "error" }));
    expect(rolePills().some((label) => label.includes("Operator"))).toBe(true);
    expect(await screen.findByText(copy["problems.unknown"])).toBeTruthy();
    expect(screen.queryByText("Ledger")).toBeNull();

    vi.mocked(directory.getUserSourceAccess).mockResolvedValue({
      items: [
        {
          source_id: "src_ledger",
          key: "ledger",
          name: "Ledger",
          level: "viewer",
          contributions: [{ kind: "direct", subject_name: "Ada" }],
        },
      ],
    });
    fireEvent.click(screen.getByRole("button", { name: copy["common.retry"] }));
    expect(await screen.findByText("Ledger")).toBeTruthy();
    expect(replaceUserRoles).toHaveBeenCalledTimes(1);
  });

  it("does not report a group save as failed when the follow-up read fails", async () => {
    const directory = await import("@/features/identity/subjects/api");
    vi.mocked(directory.putUserGroups).mockResolvedValue({ groups: [] });
    vi.mocked(directory.getUserSubjectValues).mockResolvedValue({
      values: {},
      effective: {},
    });
    vi.mocked(directory.getUserSourceAccess).mockResolvedValueOnce({ items: [] });
    await renderUser();
    await screen.findByText("Analyst");
    vi.mocked(directory.getUserSubjectValues).mockRejectedValueOnce(
      new ApiError(500, "INTERNAL", "Subject values unavailable", "req-groups"),
    );

    fireEvent.click(screen.getByRole("button", { name: copy["users.groups.save"] }));

    await waitFor(() => {
      expect(directory.putUserGroups).toHaveBeenCalledWith(USER_ID, []);
    });
    expect(notify).not.toHaveBeenCalledWith(expect.objectContaining({ type: "error" }));
    expect(await screen.findByText(copy["problems.unknown"])).toBeTruthy();
  });
});
