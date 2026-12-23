/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  enqueueDropTable,
  getEntity,
  getVersion,
  listVersions,
  publishVersion,
} from "@/features/entities/definitions/api";
import { ChangeLogDraftProvider } from "@/features/entities/definitions/changeLogDraft";
import type { BusinessEntity, EntityVersion } from "@/features/entities/definitions/types";
import { getJob, getJobLogs } from "@/features/operations/jobs/api";
import type { Job } from "@/features/operations/jobs/types";

const permissions = vi.hoisted(() => ({ data: [] as string[] }));

const LABELS: Record<string, string> = {
  "entities.title": "Business Entities",
  "entities.description": "Definitions",
  "entities.backToList": "Back",
  "entities.actions.navigation": "Navigation",
  "entities.actions.lifecycle": "Lifecycle",
  "entities.actions.standard": "Standard",
  "entities.publish": "Publish",
  "entities.publish.confirmTitle": "Publish this Business Entity?",
  "entities.publish.confirmBody":
    "Publish “{{name}}”. Creates this version's Entity Table and freezes the definition.",
  "entities.publish.queued": "Publish job queued",
  "entities.drop": "Drop table",
  "entities.drop.confirmTitle": "Drop this table?",
  "entities.drop.confirmBody": "Drop {{table}}.",
  "entities.drop.queued": "Drop job queued",
  "entities.tabs.overview": "Overview",
  "entities.tabs.attributes": "Attributes",
  "entities.tabs.versions": "Versions",
  "entities.versions.view": "View",
  "entities.status.notServing": "Not in service",
  "entities.status.serving": "In service",
  "entities.status.deprecated": "Deprecated",
  "jobs.detail.title": "Job detail",
  "jobs.refresh": "Refresh",
  "common.cancel": "Cancel",
  "status.job.queued": "Queued",
  "status.job.succeeded": "Succeeded",
};

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => (key: string, values?: Record<string, unknown>) => {
    const template = LABELS[key] ?? key;
    if (!values) return template;
    return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
      String(values[name] ?? ""),
    );
  },
  useNotification: () => ({ open: vi.fn() }),
  useCan: () => ({ data: { can: true } }),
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
  previewEntityPublish: vi.fn(async () => ({
    incompatible_write_nodes: [],
    change_log_effect: "none",
    preserve_rows: {
      eligible: false,
      blockers: ["no_successor"],
      removed_attributes: [],
      affected_channels: [],
      affected_policies: {},
    },
  })),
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

vi.mock("@/features/operations/jobs/api", () => ({
  getJob: vi.fn(),
  getJobLogs: vi.fn(),
  cancelJob: vi.fn(),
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
      definition: true,
      access_policy: true,
      view_memberships: true,
      manage_memberships: false,
    },
  };
}

function publishingEntity(): BusinessEntity {
  return {
    ...unpublishedEntity(),
    current_version: {
      id: "encv_1",
      version: 1,
      publish_status: "publishing",
      table_name: null,
      alignment: {
        table_present: false,
        latest_job_id: "job_pub",
        latest_job_status: "queued",
      },
    },
  };
}

function servedAfterPublish(): BusinessEntity {
  return {
    ...unpublishedEntity(),
    ever_published: true,
    current_version: {
      id: "encv_1",
      version: 1,
      publish_status: "published",
      table_name: "material",
      alignment: {
        table_present: true,
        latest_job_id: "job_pub",
        latest_job_status: "succeeded",
      },
    },
  };
}

function deprecatedEntity(): BusinessEntity {
  return {
    ...servedAfterPublish(),
    deprecated_at: "2026-09-11T00:00:00Z",
    current_version: {
      id: "encv_1",
      version: 1,
      publish_status: "published",
      table_name: "material__v1__encv_1",
      alignment: {
        table_present: true,
        latest_job_id: "job_pub",
        latest_job_status: "succeeded",
        can_drop_table: true,
      },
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
    attributes: [
      {
        name: "sku",
        type: "string",
        required: true,
        unique: true,
        indexed: false,
        business_key: false,
        description: null,
        config: { max_length: 64 },
      },
    ],
    attribute_count: 1,
    table_name: current.table_name,
    alignment: current.alignment,
    change_log_enabled: false,
    change_log_retention_days: null,
    created_at: "2026-09-10T04:00:00Z",
    updated_at: "2026-09-10T04:00:00Z",
  };
}

function job(id: string, status: string): Job {
  return {
    id,
    kind: "entity_reconcile",
    status,
    input: {},
    result: {},
    summary: "Publish",
    trigger_kind: "user",
    trigger_ref: null,
    trigger_actor_name: "Ada",
    trigger_schedule_name: null,
    created_by_user_id: null,
    scheduled_for: null,
    is_delayed_recovery: false,
    created_at: "2026-09-10T04:00:00Z",
    started_at: "2026-09-10T04:00:00Z",
    finished_at: status === "succeeded" ? "2026-09-10T04:00:01Z" : null,
    error_code: null,
    error_message: null,
  };
}

async function renderRecord(entity: BusinessEntity) {
  vi.mocked(getEntity).mockResolvedValue({ entity });
  vi.mocked(listVersions).mockResolvedValue({
    items: [versionFor(entity)],
    total: 1,
    limit: 200,
    offset: 0,
  });
  vi.mocked(getVersion).mockResolvedValue({ version: versionFor(entity) });
  const { EntityRecord } = await import("@/features/entities/definitions/EntityRecord");
  render(
    createElement(
      MantineProvider,
      null,
      createElement(
        ChangeLogDraftProvider,
        null,
        createElement(EntityRecord, { mode: "show", entityId: entity.id }),
      ),
    ),
  );
  await screen.findByText("Material · material");
}

async function confirmPublish() {
  fireEvent.click(screen.getByRole("button", { name: "Publish" }));
  const confirmDialog = await screen.findByRole("dialog");
  await waitFor(() => {
    expect(
      (
        within(confirmDialog).getByRole("button", {
          name: "Publish",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });
  fireEvent.click(within(confirmDialog).getByRole("button", { name: "Publish" }));
}

describe("EntityRecord job observation", () => {
  beforeEach(() => {
    stubDomApis();
    vi.clearAllMocks();
    vi.mocked(getJobLogs).mockResolvedValue({
      job_id: "job_pub",
      body: "",
      updated_at: null,
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("does not open job detail after publish without jobs:read", async () => {
    permissions.data = ["entity:read"];
    let snapshot = unpublishedEntity();
    await renderRecord(snapshot);
    vi.mocked(publishVersion).mockImplementation(async () => {
      snapshot = publishingEntity();
      vi.mocked(getEntity).mockImplementation(async () => ({ entity: snapshot }));
      vi.mocked(listVersions).mockImplementation(async () => ({
        items: [versionFor(snapshot)],
        total: 1,
        limit: 200,
        offset: 0,
      }));
      vi.mocked(getVersion).mockImplementation(async () => {
        snapshot = servedAfterPublish();
        vi.mocked(getEntity).mockImplementation(async () => ({ entity: snapshot }));
        return { version: versionFor(snapshot) };
      });
      return { job: { id: "job_pub", status: "queued" } } as never;
    });

    await confirmPublish();

    expect(await screen.findByText("In service")).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Job detail" })).toBeNull();
    expect(getJob).not.toHaveBeenCalled();
    expect(getJobLogs).not.toHaveBeenCalled();
  });

  it("opens job detail after publish with jobs:read", async () => {
    permissions.data = ["entity:read", "jobs:read"];
    await renderRecord(unpublishedEntity());
    vi.mocked(publishVersion).mockResolvedValue({
      job: { id: "job_pub", status: "queued" },
    } as never);
    vi.mocked(getJob).mockResolvedValue({ job: job("job_pub", "queued") });

    await confirmPublish();

    expect(await screen.findByRole("dialog", { name: "Job detail" })).toBeTruthy();
    expect(getJob).toHaveBeenCalledWith("job_pub", expect.anything());
  });

  it("does not open job detail after drop without jobs:read", async () => {
    permissions.data = ["entity:read", "entity:drop_table"];
    const entity = deprecatedEntity();
    await renderRecord(entity);
    vi.mocked(enqueueDropTable).mockResolvedValue({
      job: { id: "job_drop", status: "queued" },
    } as never);

    fireEvent.click(screen.getByRole("tab", { name: "Versions" }));
    fireEvent.click(await screen.findByRole("button", { name: "Drop table" }));
    const confirmDialog = await screen.findByRole("dialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Drop table" }));

    await waitFor(() => {
      expect(enqueueDropTable).toHaveBeenCalledWith("ent_1", "encv_1");
    });
    expect(screen.queryByRole("dialog", { name: "Job detail" })).toBeNull();
    expect(getJob).not.toHaveBeenCalled();
    expect(getJobLogs).not.toHaveBeenCalled();
  });

  it("opens job detail after drop with jobs:read", async () => {
    permissions.data = ["entity:read", "entity:drop_table", "jobs:read"];
    await renderRecord(deprecatedEntity());
    vi.mocked(enqueueDropTable).mockResolvedValue({
      job: { id: "job_drop", status: "queued" },
    } as never);
    vi.mocked(getJob).mockResolvedValue({ job: job("job_drop", "queued") });
    vi.mocked(getJobLogs).mockResolvedValue({
      job_id: "job_drop",
      body: "",
      updated_at: null,
    });

    fireEvent.click(screen.getByRole("tab", { name: "Versions" }));
    fireEvent.click(await screen.findByRole("button", { name: "Drop table" }));
    const confirmDialog = await screen.findByRole("dialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Drop table" }));

    expect(await screen.findByRole("dialog", { name: "Job detail" })).toBeTruthy();
    expect(getJob).toHaveBeenCalledWith("job_drop", expect.anything());
  });
});
