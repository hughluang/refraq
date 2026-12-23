/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { IdentityProvider } from "@/features/identity/identity-providers/types";
import type {
  OAuthClient,
  OAuthDelegationCatalog,
} from "@/features/identity/oauth-clients/types";
import { ApiError } from "@/lib/api";

const getOAuthClient = vi.hoisted(() => vi.fn());
const createOAuthClient = vi.hoisted(() => vi.fn());
const patchOAuthClient = vi.hoisted(() => vi.fn());
const deleteOAuthClient = vi.hoisted(() => vi.fn());
const rotateOAuthClientSecret = vi.hoisted(() => vi.fn());
const getOAuthDelegationCatalog = vi.hoisted(() => vi.fn());
const listIdentityProviders = vi.hoisted(() => vi.fn());
const copyText = vi.hoisted(() => vi.fn());
const push = vi.hoisted(() => vi.fn());
const replace = vi.hoisted(() => vi.fn());
const notify = vi.hoisted(() => vi.fn());
const access = vi.hoisted(() => ({ can: true as boolean | undefined }));

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => (key: string) => key,
  useCan: () => ({
    data: access.can === undefined ? undefined : { can: access.can },
  }),
  useNotification: () => ({ open: notify }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
}));

vi.mock("@/features/identity/oauth-clients/api", () => ({
  getOAuthClient,
  createOAuthClient,
  patchOAuthClient,
  deleteOAuthClient,
  rotateOAuthClientSecret,
  getOAuthDelegationCatalog,
}));

vi.mock("@/features/identity/identity-providers/api", () => ({
  listIdentityProviders,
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
  usePathname: () => "/console/oauth-clients/ocl_0123456789ab",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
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
  bound_user_count: 0,
  oauth_client_count: 1,
  active_scim_token_count: 0,
  callback_url: null,
  created_at: "2026-11-28T00:00:00Z",
  updated_at: "2026-11-28T00:00:00Z",
};

const CATALOG: OAuthDelegationCatalog = {
  issuer: "https://console.example.com/api/oauth",
  token_endpoint: "https://console.example.com/api/oauth/token",
  surfaces: [
    {
      id: "entity_mcp",
      path: "/mcp/entity",
      resource_uri: "https://console.example.com/mcp/entity",
      metadata_uri:
        "https://console.example.com/.well-known/oauth-protected-resource/mcp/entity",
      scopes: [
        {
          key: "entity:data_read",
          description: "Read published entity data",
          data_access: true,
          privileged: true,
          read_preset: false,
        },
      ],
    },
    {
      id: "metadata_mcp",
      path: "/mcp/metadata",
      resource_uri: "https://console.example.com/mcp/metadata",
      metadata_uri:
        "https://console.example.com/.well-known/oauth-protected-resource/mcp/metadata",
      scopes: [
        {
          key: "metadata:read",
          description: "Read catalog metadata",
          data_access: false,
          privileged: false,
          read_preset: true,
        },
      ],
    },
    {
      id: "data_api",
      path: "/api/data",
      resource_uri: "https://console.example.com/api/data",
      metadata_uri: "https://console.example.com/.well-known/oauth-protected-resource/api/data",
      scopes: [
        {
          key: "entity:data_read",
          description: "Read published entity data",
          data_access: true,
          privileged: true,
          read_preset: false,
        },
      ],
    },
  ],
};

const CLIENT: OAuthClient = {
  id: "ocl_0123456789ab",
  client_id: "rfq_cid_0123456789abcdef",
  name: "Acme MCP Agent",
  description: "Entity reader",
  provider_id: "idp_corp",
  provider_name: "Corporate Okta",
  provider_issuer: "https://idp.example.com",
  enabled: true,
  token_endpoint_auth_method: "client_secret",
  jwks: null,
  jwks_uri: null,
  secret_prefix: "rfq_cs_123456",
  client_secret_configured: true,
  allowed_grant_types: ["urn:ietf:params:oauth:grant-type:token-exchange"],
  allowed_subject_audiences: ["0oa123"],
  allowed_surfaces: ["entity_mcp"],
  allowed_scopes: ["entity:data_read"],
  token_ttl_sec: 900,
  created_at: "2026-11-28T00:00:00Z",
  updated_at: "2026-11-28T00:00:00Z",
  last_used_at: null,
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

function shell(node: ReactNode) {
  return createElement(MantineProvider, { env: "test" }, node);
}

describe("OAuthClientRecord", () => {
  beforeEach(() => {
    stubDomApis();
    access.can = true;
    getOAuthClient.mockReset();
    createOAuthClient.mockReset();
    patchOAuthClient.mockReset();
    deleteOAuthClient.mockReset();
    rotateOAuthClientSecret.mockReset();
    getOAuthDelegationCatalog.mockResolvedValue(CATALOG);
    listIdentityProviders.mockResolvedValue({
      items: [PROVIDER],
      total: 1,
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

  it("defaults to entity_mcp + entity:data_read, reveals secret with copy toast, and navigates to edit", async () => {
    createOAuthClient.mockResolvedValue({
      oauth_client: CLIENT,
      client_secret: "rfq_cs_secret_once",
    });
    const { OAuthClientRecord } = await import(
      "@/features/identity/oauth-clients/OAuthClientRecord"
    );
    render(shell(createElement(OAuthClientRecord, { mode: "create" })));

    await waitFor(() => {
      expect(
        (screen.getByRole("checkbox", { name: /entity:data_read/i }) as HTMLInputElement)
          .checked,
      ).toBe(true);
    });

    fireEvent.change(
      screen.getByRole("textbox", { name: /oauthClients\.fields\.name/ }),
      {
        target: { value: "Acme MCP Agent" },
      },
    );
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: /oauthClients\.grantLabels\.tokenExchange/,
      }),
    );
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: /oauthClients\.grantLabels\.idJag/,
      }),
    );

    fireEvent.submit(
      document.getElementById("oauth-client-record-form") as HTMLFormElement,
    );

    await waitFor(() => {
      expect(createOAuthClient).toHaveBeenCalledWith(
        expect.objectContaining({
          name: "Acme MCP Agent",
          provider_id: "idp_corp",
          allowed_surfaces: ["entity_mcp"],
          allowed_scopes: ["entity:data_read"],
          allowed_grant_types: ["urn:ietf:params:oauth:grant-type:jwt-bearer"],
        }),
      );
    });

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("rfq_cs_secret_once");

    const copyButtons = screen.getAllByRole("button", {
      name: "common.copy.label",
    });
    fireEvent.click(copyButtons[1]!);
    await waitFor(() => {
      expect(copyText).toHaveBeenCalledWith("rfq_cs_secret_once");
      expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({
          type: "success",
          message: "common.copy.success",
        }),
      );
    });

    fireEvent.click(screen.getByRole("button", { name: "actions.done" }));
    expect(push).toHaveBeenCalledWith(`/console/oauth-clients/${CLIENT.id}/edit`);
  });

  it("validates token_ttl_sec upper bound of 3600", async () => {
    const { OAuthClientRecord } = await import(
      "@/features/identity/oauth-clients/OAuthClientRecord"
    );
    render(shell(createElement(OAuthClientRecord, { mode: "create" })));

    await waitFor(() => {
      expect(getOAuthDelegationCatalog).toHaveBeenCalled();
    });

    fireEvent.click(
      screen.getByRole("button", { name: "oauthClients.sections.advanced" }),
    );
    fireEvent.change(screen.getByLabelText("oauthClients.fields.tokenTtl"), {
      target: { value: "7200" },
    });
    fireEvent.submit(
      document.getElementById("oauth-client-record-form") as HTMLFormElement,
    );

    expect(
      await screen.findByText("oauthClients.validation.ttlRange"),
    ).toBeTruthy();
    expect(createOAuthClient).not.toHaveBeenCalled();
  });

  it("redirects edit to show when write permission is denied", async () => {
    access.can = false;
    getOAuthClient.mockResolvedValue({ oauth_client: CLIENT });
    const { OAuthClientRecord } = await import(
      "@/features/identity/oauth-clients/OAuthClientRecord"
    );
    render(
      shell(
        createElement(OAuthClientRecord, {
          mode: "edit",
          clientId: CLIENT.id,
        }),
      ),
    );

    await waitFor(() => {
      expect(replace).toHaveBeenCalledWith(`/console/oauth-clients/${CLIENT.id}`);
    });
  });

  it("renders summary strip, quick connect curl, and unloaded retry on error", async () => {
    getOAuthClient.mockRejectedValueOnce(
      new ApiError(500, "INTERNAL_ERROR", "Boom", "rid-1"),
    );
    const { OAuthClientRecord } = await import(
      "@/features/identity/oauth-clients/OAuthClientRecord"
    );
    render(
      shell(
        createElement(OAuthClientRecord, {
          mode: "show",
          clientId: CLIENT.id,
        }),
      ),
    );

    const retry = await screen.findByRole("button", { name: "status.unloaded" });
    getOAuthClient.mockResolvedValueOnce({ oauth_client: CLIENT });
    fireEvent.click(retry);

    expect(
      await screen.findByRole("heading", { name: CLIENT.name }),
    ).toBeTruthy();
    expect(screen.getByText(CLIENT.client_id)).toBeTruthy();
    expect(
      screen.getByText("oauthClients.integrationGuide.title"),
    ).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "oauthClients.backToList" }).getAttribute("href"),
    ).toBe("/console/oauth-clients");
  });
});
