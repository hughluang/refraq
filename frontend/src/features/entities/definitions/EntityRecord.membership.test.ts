/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { cleanup, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  getEntity,
  getEntitySummary,
  getVersion,
  listVersions,
} from "@/features/entities/definitions/api";
import { ChangeLogDraftProvider } from "@/features/entities/definitions/changeLogDraft";
import type { BusinessEntity, EntityVersion } from "@/features/entities/definitions/types";
import { ApiError } from "@/lib/api";

const permissions = vi.hoisted(() => ({ data: [] as string[] }));

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => (key: string) => key,
  useNotification: () => ({ open: vi.fn() }),
  useCan: () => ({ data: { can: false } }),
  usePermissions: () => ({ data: permissions.data }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
  CanAccess: ({ children }: { children: ReactNode }) => children,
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
  usePathname: () => "/console/entities/ent_1",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/features/entities/definitions/api", () => ({
  getEntity: vi.fn(),
  getEntitySummary: vi.fn(),
  listVersions: vi.fn(),
  getVersion: vi.fn(),
  publishVersion: vi.fn(),
  previewEntityPublish: vi.fn(),
  deprecateEntity: vi.fn(),
  createEntity: vi.fn(),
  deleteEntity: vi.fn(),
  enqueueDropTable: vi.fn(),
  openVersion: vi.fn(),
  patchEntity: vi.fn(),
  replaceEntityTags: vi.fn(),
}));

vi.mock("@/features/entities/definitions/EntityIdentityFields", () => ({
  EntityIdentityFields: () => createElement("div", null, "identity"),
}));

vi.mock("@/features/entities/definitions/EntityAttributesTab", () => ({
  EntityAttributesTab: () => createElement("div", null, "attributes"),
}));

vi.mock("@/features/entities/definitions/EntityVersionsTab", () => ({
  EntityVersionsTab: () => createElement("div", null, "versions"),
}));

vi.mock("@/features/entities/definitions/EntityMembershipTab", () => ({
  EntityMembershipTab: () => createElement("div", null, "memberships-panel"),
}));

vi.mock("@/features/operations/jobs/JobDetailModal", () => ({
  JobDetailModal: () => null,
}));

vi.mock("@/features/operations/jobs/api", () => ({
  getJob: vi.fn(),
}));

vi.mock("@/providers/session-store", () => ({
  useSessionStore: () => null,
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

function unpublishedEntity(): BusinessEntity {
  return {
    id: "ent_1",
    table_name: "material",
    name: "Material",
    description: "x",
    deprecated_at: null,
    ever_published: false,
    current_version: {
      id: "encv_1",
      version: 1,
      publish_status: "unpublished",
      table_name: null,
      alignment: {
        table_present: false,
        latest_job_id: null,
        latest_job_status: null,
      },
    },
    created_at: "2026-09-10T04:00:00Z",
    updated_at: "2026-09-10T04:00:00Z",
    tags: [],
    tag_revision: 1,
    management_capabilities: {
      definition: false,
      access_policy: false,
      view_memberships: true,
      manage_memberships: true,
    },
  };
}

function versionFor(entity: BusinessEntity): EntityVersion {
  const current = entity.current_version!;
  return {
    id: current.id,
    entity_id: entity.id,
    version: current.version,
    publish_status: current.publish_status,
    attributes: [],
    attribute_count: 0,
    table_name: current.table_name,
    alignment: current.alignment,
    change_log_enabled: false,
    change_log_retention_days: null,
    created_at: "2026-09-10T04:00:00Z",
    updated_at: "2026-09-10T04:00:00Z",
  };
}

const membershipSummary = {
  id: "ent_1",
  name: "Material",
  table_name: "material",
  status: "not_serving" as const,
  change_log_enabled: false,
  management_capabilities: {
    definition: false,
    access_policy: false,
    view_memberships: true,
    manage_memberships: true,
  },
};

async function renderRecord() {
  const { EntityRecord } = await import("@/features/entities/definitions/EntityRecord");
  render(
    createElement(
      MantineProvider,
      null,
      createElement(
        ChangeLogDraftProvider,
        null,
        createElement(EntityRecord, { mode: "show", entityId: "ent_1" }),
      ),
    ),
  );
}

describe("EntityRecord membership representation", () => {
  beforeEach(() => {
    stubDomApis();
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("opens the membership summary when definition browse is not visible", async () => {
    permissions.data = ["entity:read", "entity:membership_manage"];
    vi.mocked(getEntitySummary).mockImplementation(async (_id, init) => {
      if (init?.purpose === "membership") return membershipSummary;
      throw new ApiError(404, "ENTITY_NOT_FOUND", "missing");
    });

    await renderRecord();

    expect(await screen.findByText("Material · material")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "entities.tabs.memberships" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "entities.tabs.attributes" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "entities.tabs.versions" })).toBeNull();
    expect(getEntity).not.toHaveBeenCalled();
    expect(getEntitySummary).toHaveBeenNthCalledWith(1, "ent_1", { purpose: "browse" });
    expect(getEntitySummary).toHaveBeenNthCalledWith(2, "ent_1", {
      purpose: "membership",
    });
  });

  it("loads the full definition after browse says the entity is visible", async () => {
    permissions.data = ["entity:read", "entity:membership_manage"];
    const entity = unpublishedEntity();
    vi.mocked(getEntitySummary).mockResolvedValue(membershipSummary);
    vi.mocked(getEntity).mockResolvedValue({ entity });
    vi.mocked(listVersions).mockResolvedValue({
      items: [versionFor(entity)],
      total: 1,
      limit: 200,
      offset: 0,
    });
    vi.mocked(getVersion).mockResolvedValue({ version: versionFor(entity) });

    await renderRecord();

    expect(await screen.findByText("Material · material")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "entities.tabs.attributes" })).toBeTruthy();
    expect(getEntity).toHaveBeenCalledWith("ent_1");
    expect(getEntitySummary).toHaveBeenCalledWith("ent_1", { purpose: "browse" });
    expect(getEntitySummary).not.toHaveBeenCalledWith("ent_1", {
      purpose: "membership",
    });
  });

  it("still fails a definition-only reader when the entity is not visible", async () => {
    permissions.data = ["entity:read"];
    vi.mocked(getEntitySummary).mockRejectedValue(
      new ApiError(404, "ENTITY_NOT_FOUND", "missing"),
    );

    await renderRecord();

    expect(await screen.findByRole("button", { name: "status.unloaded" })).toBeTruthy();
    expect(getEntitySummary).toHaveBeenCalledWith("ent_1", { purpose: "browse" });
    expect(getEntity).not.toHaveBeenCalled();
  });

  it("opens the membership summary without entity:read", async () => {
    permissions.data = ["entity:membership_manage"];
    vi.mocked(getEntitySummary).mockResolvedValue(membershipSummary);

    await renderRecord();

    expect(await screen.findByText("Material · material")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "entities.tabs.memberships" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "entities.tabs.attributes" })).toBeNull();
    expect(getEntity).not.toHaveBeenCalled();
    expect(getEntitySummary).toHaveBeenCalledWith("ent_1", { purpose: "membership" });
    expect(getEntitySummary).not.toHaveBeenCalledWith("ent_1", { purpose: "browse" });
  });

  it("opens the access-policy summary when definition browse is not visible", async () => {
    permissions.data = ["entity:read", "entity:access_manage"];
    vi.mocked(getEntitySummary).mockImplementation(async (_id, init) => {
      if (init?.purpose === "access_policy") {
        return {
          ...membershipSummary,
          management_capabilities: {
            definition: false,
            access_policy: true,
            view_memberships: false,
            manage_memberships: false,
          },
        };
      }
      throw new ApiError(404, "ENTITY_NOT_FOUND", "missing");
    });

    await renderRecord();

    expect(await screen.findByText("Material · material")).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "entities.tabs.attributes" })).toBeNull();
    expect(getEntity).not.toHaveBeenCalled();
    expect(getEntitySummary).toHaveBeenNthCalledWith(1, "ent_1", { purpose: "browse" });
    expect(getEntitySummary).toHaveBeenNthCalledWith(2, "ent_1", {
      purpose: "access_policy",
    });
  });
});
