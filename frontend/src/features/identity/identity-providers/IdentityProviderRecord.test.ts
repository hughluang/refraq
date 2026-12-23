/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import type { IdentityProvider } from "@/features/identity/identity-providers/types";

const getIdentityProvider = vi.hoisted(() => vi.fn());
const createIdentityProvider = vi.hoisted(() => vi.fn());
const patchIdentityProvider = vi.hoisted(() => vi.fn());
const deleteIdentityProvider = vi.hoisted(() => vi.fn());
const discoverIdentityProviderPreview = vi.hoisted(() => vi.fn());
const testIdentityProvider = vi.hoisted(() => vi.fn());
const listScimTokens = vi.hoisted(() => vi.fn());
const createScimToken = vi.hoisted(() => vi.fn());
const revokeScimToken = vi.hoisted(() => vi.fn());
const listOAuthClients = vi.hoisted(() => vi.fn());
const getRole = vi.hoisted(() => vi.fn());
const listRoles = vi.hoisted(() => vi.fn());
const listUserGroups = vi.hoisted(() => vi.fn());
const copyText = vi.hoisted(() => vi.fn());
const push = vi.hoisted(() => vi.fn());
const replace = vi.hoisted(() => vi.fn());
const notify = vi.hoisted(() => vi.fn());
const access = vi.hoisted(() => ({ can: true as boolean | undefined }));
const searchParamsState = vi.hoisted(() => ({ value: "" }));

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => (key: string) => key,
  useCan: () => ({
    data: access.can === undefined ? undefined : { can: access.can },
  }),
  useNotification: () => ({ open: notify }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
}));

vi.mock("@/features/identity/identity-providers/api", () => ({
  getIdentityProvider,
  createIdentityProvider,
  patchIdentityProvider,
  deleteIdentityProvider,
  discoverIdentityProviderPreview,
  testIdentityProvider,
  listScimTokens,
  createScimToken,
  revokeScimToken,
}));

vi.mock("@/features/identity/oauth-clients/api", () => ({
  listOAuthClients,
}));

vi.mock("@/features/identity/roles/api", () => ({
  listRoles, getRole,
}));

vi.mock("@/features/identity/subjects/api", () => ({
  listUserGroups,
}));

vi.mock("@/lib/copy-text", () => ({
  copyText,
}));

vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleNavigation: () => ({
    push,
    replace,
    refresh: vi.fn(),
    pending: false,
  }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/console/identity-providers/idp_corp",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(searchParamsState.value),
}));

vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));

vi.mock("@/providers/session-store", () => ({
  useSessionStore: (selector: (state: { user: null }) => unknown) =>
    selector({ user: null }),
}));

const PROVIDER: IdentityProvider = {
  id: "idp_corp",
  protocol: "oidc",
  display_name: "Corporate Okta",
  issuer: "https://idp.example.com",
  enabled: true,
  console_sso_enabled: false,
  admission_mode: "manual",
  auto_provision: false,
  group_claim: "groups",
  group_allowlist: [],
  group_mappings: [],
  scim_subject_source: "external_id",
  default_role_id: null,
  scopes: ["openid", "profile", "email"],
  client_id: "",
  client_secret_configured: false,
  bound_user_count: 3,
  oauth_client_count: 0,
  active_scim_token_count: 1,
  callback_url: "https://console.example.com/api/auth/sso/callback",
  created_at: "2026-11-28T00:00:00Z",
  updated_at: "2026-11-28T00:00:00Z",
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
}

function shell(node: ReactNode) {
  return createElement(MantineProvider, { env: "test" }, node);
}

describe("IdentityProviderRecord", () => {
  beforeEach(() => {
    stubDomApis();
    access.can = true;
    searchParamsState.value = "";
    getIdentityProvider.mockReset();
    getRole.mockReset();
    createIdentityProvider.mockReset();
    patchIdentityProvider.mockReset();
    deleteIdentityProvider.mockReset();
    discoverIdentityProviderPreview.mockReset();
    testIdentityProvider.mockReset();
    listScimTokens.mockResolvedValue({ items: [] });
    createScimToken.mockReset();
    revokeScimToken.mockReset();
    listOAuthClients.mockResolvedValue({
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
    });
    listRoles.mockReset().mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
    listUserGroups.mockResolvedValue({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
    });
    copyText.mockResolvedValue(undefined);
    push.mockReset();
    replace.mockReset();
    notify.mockReset();
  });

  afterEach(async () => {
    cleanup();
    const guard = await import("@/components/navigation/leaveGuard");
    if (guard.leavePromptOpen()) guard.settleLeavePrompt(false);
    guard.releaseLeaveGuardSuppression();
    vi.restoreAllMocks();
  });

  it.each(["forbidden", "missing"] as const)(
    "shows the saved role outside search results when its mapped group is %s",
    async (outcome) => {
      getIdentityProvider.mockResolvedValue({ provider: {
        ...PROVIDER, default_role_id: "role_205",
        group_mappings: [{ external_group: "engineers", group_key: "team_ops" }],
      } });
      getRole.mockResolvedValue({ role: { id: "role_205", name: "Team Lead", key: "lead", permissions: [] } });
      if (outcome === "forbidden") {
        listUserGroups.mockRejectedValue(new ApiError(403, "AUTH_FORBIDDEN", "Access denied"));
      }
      const { IdentityProviderRecord } = await import("@/features/identity/identity-providers/IdentityProviderRecord");
      render(shell(createElement(IdentityProviderRecord, { mode: "show", providerId: PROVIDER.id })));
      expect(await screen.findByText("Team Lead")).toBeTruthy();
      expect(await screen.findByText(`recordPicker.${outcome} (team_ops)`)).toBeTruthy();
      expect(screen.getByText("engineers")).toBeTruthy();
    },
  );

  it("pages default role candidates independently and saves mappings by the exact group key", async () => {
    const provider = { ...PROVIDER, group_mappings: [{ external_group: "West", group_key: "ops" }] };
    getIdentityProvider.mockResolvedValue({ provider });
    patchIdentityProvider.mockResolvedValue({ provider });
    listUserGroups.mockImplementation(async ({ offset }) => ({
      items: [offset ? { id: "grp_2", name: "Operations", key: "ops" }
        : { id: "grp_1", name: "DevOps", key: "devops" }], total: 2,
    }));
    listRoles.mockImplementation(async ({ offset }) => ({
      items: [offset ? { id: "r2", name: "Analyst", key: "analyst", permissions: [] }
        : { id: "r1", name: "Reader", key: "reader" }], total: 2,
    }));
    const { IdentityProviderRecord } = await import("@/features/identity/identity-providers/IdentityProviderRecord");
    render(shell(createElement(IdentityProviderRecord, { mode: "edit", providerId: PROVIDER.id })));
    expect(await screen.findByText("Operations")).toBeTruthy();
    const role = screen.getByText("identityProviders.fields.defaultRole").closest(".field-chrome")!;
    fireEvent.click(role.querySelector("button")!);
    expect(await screen.findByText("Reader")).toBeTruthy();
    fireEvent.click(await screen.findByText("recordPicker.more"));
    fireEvent.click(await screen.findByText("Analyst"));
    for (const offset of [0, 1]) {
      expect(listRoles).toHaveBeenCalledWith(expect.objectContaining({
        purpose: "identity_provider_default", q: "", offset, limit: 20,
      }));
    }
    fireEvent.submit(document.querySelector("form")!);
    await waitFor(() => expect(patchIdentityProvider).toHaveBeenCalledWith(
      PROVIDER.id, expect.objectContaining({ default_role_id: "r2", group_mappings: provider.group_mappings }),
    ));
  });

  it("searches only eligible roles on create", async () => {
    const { IdentityProviderRecord } = await import("./IdentityProviderRecord");
    render(shell(createElement(IdentityProviderRecord, { mode: "create" })));
    const role = screen.getByText("identityProviders.fields.defaultRole").closest(".field-chrome")!;
    fireEvent.click(role.querySelector("button")!);
    fireEvent.change(await screen.findByPlaceholderText("recordPicker.placeholder"), {
      target: { value: "  analyst  " },
    });
    await waitFor(() => expect(listRoles).toHaveBeenCalledWith(expect.objectContaining({
      purpose: "identity_provider_default", q: "analyst", offset: 0,
    })));
  });

  it("clears the saved default in manual mode with an explicit null", async () => {
    getIdentityProvider.mockResolvedValue({ provider: { ...PROVIDER, default_role_id: "r1" } });
    getRole.mockResolvedValue({ role: { id: "r1", key: "reader", name: "Reader" } });
    patchIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    const { IdentityProviderRecord } = await import("./IdentityProviderRecord");
    render(shell(createElement(IdentityProviderRecord, { mode: "edit", providerId: PROVIDER.id })));
    const role = (await screen.findByText("Reader")).closest(".field-chrome")!;
    fireEvent.click(role.querySelector('button[aria-hidden="true"]')!);
    fireEvent.submit(document.querySelector("form")!);
    await waitFor(() => expect(patchIdentityProvider).toHaveBeenCalledWith(
      PROVIDER.id, expect.objectContaining({ default_role_id: null }),
    ));
    expect(screen.queryByText("Reader")).toBeNull();
  });

  it("keeps the draft after a role changes and refreshes candidates on reopen", async () => {
    getIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    listRoles.mockResolvedValueOnce({ items: [{ id: "r1", key: "reader", name: "Reader" }], total: 1 });
    patchIdentityProvider.mockRejectedValue(
      new ApiError(409, "IDENTITY_PROVIDER_DEFAULT_ROLE_FORBIDDEN", "Role changed"),
    );
    const { IdentityProviderRecord } = await import("./IdentityProviderRecord");
    const { isLeaveBlocked } = await import("@/components/navigation/leaveGuard");
    render(shell(createElement(IdentityProviderRecord, { mode: "edit", providerId: PROVIDER.id })));
    const role = (await screen.findByText("identityProviders.fields.defaultRole")).closest(".field-chrome")!;
    fireEvent.click(role.querySelector("button")!);
    fireEvent.click(await screen.findByText("Reader"));
    fireEvent.submit(document.querySelector("form")!);
    await waitFor(() => expect(patchIdentityProvider).toHaveBeenCalledTimes(1));
    expect(isLeaveBlocked()).toBe(true);
    expect(screen.getByText("Reader")).toBeTruthy();
    fireEvent.click(role.querySelector("button")!);
    await waitFor(() => expect(listRoles).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("option", { name: /Reader/ })).toBeNull();
  });

  it("renders issuer as immutable display text on edit and stays on edit after save", async () => {
    getIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    patchIdentityProvider.mockResolvedValue({
      provider: { ...PROVIDER, display_name: "Updated Okta" },
    });
    const { IdentityProviderRecord } = await import(
      "@/features/identity/identity-providers/IdentityProviderRecord"
    );
    render(
      shell(
        createElement(IdentityProviderRecord, {
          mode: "edit",
          providerId: PROVIDER.id,
        }),
      ),
    );

    expect(
      await screen.findByDisplayValue(PROVIDER.display_name),
    ).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: /issuer/i })).toBeNull();
    expect(screen.getByText(PROVIDER.issuer)).toBeTruthy();

    fireEvent.change(
      screen.getByRole("textbox", {
        name: /identityProviders\.fields\.displayName/,
      }),
      { target: { value: "Updated Okta" } },
    );
    fireEvent.submit(
      document.getElementById("identity-provider-record-form") as HTMLFormElement,
    );

    await waitFor(() => {
      expect(patchIdentityProvider).toHaveBeenCalledWith(
        PROVIDER.id,
        expect.objectContaining({ display_name: "Updated Okta" }),
      );
    });
    expect(push).not.toHaveBeenCalled();
  });

  it("redirects edit to show when write permission is denied", async () => {
    access.can = false;
    getIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    const { IdentityProviderRecord } = await import(
      "@/features/identity/identity-providers/IdentityProviderRecord"
    );
    render(
      shell(
        createElement(IdentityProviderRecord, {
          mode: "edit",
          providerId: PROVIDER.id,
        }),
      ),
    );

    await waitFor(() => {
      expect(replace).toHaveBeenCalledWith(
        `/console/identity-providers/${PROVIDER.id}`,
      );
    });
  });

  it("passes disable_bound_users cascade option on delete when checked", async () => {
    getIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    deleteIdentityProvider.mockResolvedValue({ bound_user_count: 3 });
    const { IdentityProviderRecord } = await import(
      "@/features/identity/identity-providers/IdentityProviderRecord"
    );
    render(
      shell(
        createElement(IdentityProviderRecord, {
          mode: "show",
          providerId: PROVIDER.id,
        }),
      ),
    );

    expect(
      await screen.findByRole("heading", { name: PROVIDER.display_name }),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "actions.delete" }));
    const dialog = await screen.findByRole("dialog");
    const checkbox = dialog.querySelector("input[type='checkbox']") as HTMLInputElement;
    expect(checkbox).toBeTruthy();
    fireEvent.click(checkbox);

    fireEvent.click(
      screen
        .getAllByRole("button", { name: "actions.delete" })
        .find((btn) => dialog.contains(btn))!,
    );

    await waitFor(() => {
      expect(deleteIdentityProvider).toHaveBeenCalledWith(PROVIDER.id, {
        disableBoundUsers: true,
      });
    });
  });

  it("blocks delete when oauth_client_count > 0", async () => {
    getIdentityProvider.mockResolvedValue({
      provider: { ...PROVIDER, oauth_client_count: 2 },
    });
    const { IdentityProviderRecord } = await import(
      "@/features/identity/identity-providers/IdentityProviderRecord"
    );
    render(
      shell(
        createElement(IdentityProviderRecord, {
          mode: "show",
          providerId: PROVIDER.id,
        }),
      ),
    );

    expect(
      await screen.findByRole("heading", { name: PROVIDER.display_name }),
    ).toBeTruthy();

    const deleteButton = screen.getByRole("button", {
      name: "actions.delete",
    }) as HTMLButtonElement;
    expect(deleteButton.disabled).toBe(true);
  });

  it("opens SCIM tab via URL query and reveals minted token in modal", async () => {
    searchParamsState.value = "tab=scim";
    getIdentityProvider.mockResolvedValue({ provider: PROVIDER });
    createScimToken.mockResolvedValue({
      scim_token: {
        id: "scim_1",
        provider_id: PROVIDER.id,
        name: "Okta SCIM",
        prefix: "rfq_scim_1234",
        last_used_at: null,
        created_at: "2026-11-28T00:00:00Z",
      },
      token: "rfq_scim_secret_token",
    });
    const { IdentityProviderRecord } = await import(
      "@/features/identity/identity-providers/IdentityProviderRecord"
    );
    render(
      shell(
        createElement(IdentityProviderRecord, {
          mode: "show",
          providerId: PROVIDER.id,
        }),
      ),
    );

    expect(
      await screen.findByText("identityProviders.scim.tokensHeading"),
    ).toBeTruthy();

    fireEvent.change(
      screen.getByLabelText("identityProviders.scim.tokenName"),
      { target: { value: "Okta SCIM" } },
    );
    fireEvent.click(
      screen.getByRole("button", { name: "identityProviders.scim.mint" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("rfq_scim_secret_token");
  });
});
