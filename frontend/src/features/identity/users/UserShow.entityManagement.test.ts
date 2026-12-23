/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const USER_ID = "usr_ada";
const translate = (key: string, values?: Record<string, unknown>) => {
  if (!values) return key;
  return `${key} ${Object.values(values).join(" ")}`;
};
const permissions = ["users:read", "entity:membership_manage"];

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => translate,
  useNotification: () => ({ open: vi.fn() }),
  useCan: () => ({ data: { can: false } }),
  usePermissions: () => ({ data: permissions }),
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
  useSessionStore: (selector?: (state: { user: null }) => unknown) =>
    selector ? selector({ user: null }) : { user: null },
  getCurrentUser: () => null,
}));

vi.mock("@/providers/auth-provider", () => ({
  reloadIdentity: vi.fn(),
}));

vi.mock("@/features/identity/subjects/api", () => ({
  getUser: vi.fn(async () => ({
    user: {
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
    },
  })),
  getUserGroups: vi.fn(async () => ({ groups: [] })),
  getUserSubjectValues: vi.fn(async () => ({ values: {}, effective: {} })),
  listAllSubjectAttributes: vi.fn(async () => []),
  putUserGroups: vi.fn(),
  putUserSubjectValues: vi.fn(),
  getUserSourceAccess: vi.fn(async () => ({ items: [] })),
}));

vi.mock("@/features/identity/users/api", () => ({
  replaceUserRoles: vi.fn(),
  getUserEffectivePermissions: vi.fn(async () => ({ items: [] })),
  loadUserLabels: vi.fn(async () => ({ found: new Map(), errors: new Map() })),
  getUserEntityManagement: vi.fn(async () => ({
    global_capabilities: [],
    items: [
      {
        entity_id: "ent_1",
        name: "Material",
        table_name: "dim_material",
        effective_capabilities: ["definition"],
        suspended_capabilities: ["access_policy"],
        contributions: [
          {
            kind: "direct",
            capabilities: ["definition"],
            effective: true,
          },
          {
            kind: "group",
            subject_name: "ERP Team",
            capabilities: ["access_policy"],
            effective: false,
            missing_permissions: ["entity:access_manage_assigned"],
          },
        ],
      },
    ],
  })),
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

describe("user entity management reverse lookup", () => {
  beforeEach(() => {
    stubDomApis();
  });

  afterEach(() => {
    cleanup();
  });

  it("shows effective and suspended capabilities with sources", async () => {
    const { UserShow } = await import("@/features/identity/users/UserShow");
    render(
      createElement(
        MantineProvider,
        { env: "test" },
        createElement(UserShow, { userId: USER_ID }),
      ),
    );
    expect(await screen.findByText("users.entityManagement.title")).toBeTruthy();
    expect(screen.getByText("Material")).toBeTruthy();
    expect(screen.getByText("users.entityManagement.effective")).toBeTruthy();
    expect(screen.getByText("users.entityManagement.suspended")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Material" }));
    expect(await screen.findByText(/ERP Team/)).toBeTruthy();
    expect(screen.getByText(/entity:access_manage_assigned/)).toBeTruthy();
  });
});
