/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  createElement,
  forwardRef,
  type ComponentProps,
  type ReactNode,
} from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ChannelList } from "@/features/channels/definitions/ChannelList";
import type { Channel, ChannelFacets } from "@/features/channels/definitions/types";
import { DomainAssignModal } from "@/features/domains/DomainAssignModal";
import { RecordDomainControl } from "@/features/domains/RecordDomainControl";
import type { DomainTreeNode } from "@/features/domains/types";
import { EntityList } from "@/features/entities/definitions/EntityList";
import type { BusinessEntity, EntityFacets } from "@/features/entities/definitions/types";
import en from "@/locales/en-US/common.json";

const permissionState = vi.hoisted(() => ({
  canReadDomains: true,
  canEditEntities: true,
  canEditChannels: true,
}));

const searchParamsState = vi.hoisted(() => ({
  value: "",
}));

const domainApiMocks = vi.hoisted(() => ({
  fetchDomainTree: vi.fn(),
}));

const entityApiMocks = vi.hoisted(() => ({
  listEntities: vi.fn(),
  fetchEntityFacets: vi.fn(),
  setEntityDomain: vi.fn(),
  bulkSetEntityDomain: vi.fn(),
  addEntityTags: vi.fn(),
  removeEntityTags: vi.fn(),
}));

const entityFilterMocks = vi.hoisted(() => ({
  loadEntitySavedFilters: vi.fn(),
  createEntitySavedFilter: vi.fn(),
  patchEntitySavedFilter: vi.fn(),
  rememberEntitySavedFilter: vi.fn(),
  deleteEntitySavedFilter: vi.fn(),
}));

const channelApiMocks = vi.hoisted(() => ({
  listChannels: vi.fn(),
  fetchChannelFacets: vi.fn(),
  setChannelDomain: vi.fn(),
  bulkSetChannelDomain: vi.fn(),
  addChannelTags: vi.fn(),
  removeChannelTags: vi.fn(),
}));

const channelFilterMocks = vi.hoisted(() => ({
  loadChannelSavedFilters: vi.fn(),
  createChannelSavedFilter: vi.fn(),
  patchChannelSavedFilter: vi.fn(),
  rememberChannelSavedFilter: vi.fn(),
  deleteChannelSavedFilter: vi.fn(),
}));

const tagApiMocks = vi.hoisted(() => ({
  listTags: vi.fn(),
}));

const translateMock = (key: string, params: Record<string, unknown> = {}) => {
  let text = (en as Record<string, string>)[key] ?? key;
  for (const [name, value] of Object.entries(params)) {
    text = text.replaceAll(`{{${name}}}`, String(value));
  }
  return text;
};

vi.mock("@refinedev/core", () => ({
  CanAccess: ({ children }: { children?: ReactNode }) => children ?? null,
  useTranslate: () => translateMock,
  usePermissions: () => ({ data: ["entity:read"], isLoading: false }),
  useNotification: () => ({ open: vi.fn() }),
  useCan: ({ resource, action }: { resource: string; action: string }) => {
    if (resource === "domains") {
      return { data: { can: permissionState.canReadDomains }, isLoading: false };
    }
    if (resource === "entities" && action === "edit") {
      return { data: { can: permissionState.canEditEntities }, isLoading: false };
    }
    if (resource === "channels" && action === "edit") {
      return { data: { can: permissionState.canEditChannels }, isLoading: false };
    }
    return { data: { can: true }, isLoading: false };
  },
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(searchParamsState.value),
  usePathname: () => "/console/entities",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/components/navigation/ConsoleLink", () => ({
  ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>(
    (props, ref) => createElement("a", { ...props, ref }),
  ),
}));

vi.mock("@/components/layout/PageChrome", () => ({
  PageChrome: ({
    title,
    actions,
    toolbar,
    children,
  }: {
    title: string;
    actions?: ReactNode;
    toolbar?: ReactNode;
    children?: ReactNode;
  }) =>
    createElement(
      "div",
      { "data-testid": "page-chrome" },
      createElement("h1", null, title),
      actions,
      toolbar,
      children,
    ),
}));

vi.mock("@/features/domains/api", () => domainApiMocks);
vi.mock("@/features/entities/definitions/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/entities/definitions/api")>();
  return { ...actual, ...entityApiMocks };
});
vi.mock("@/features/entities/definitions/entityListFilter", async (importOriginal) => {
  const actual = await importOriginal<
    typeof import("@/features/entities/definitions/entityListFilter")
  >();
  return { ...actual, ...entityFilterMocks };
});
vi.mock("@/features/channels/definitions/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/channels/definitions/api")>();
  return { ...actual, ...channelApiMocks };
});
vi.mock("@/features/channels/definitions/channelListFilter", async (importOriginal) => {
  const actual = await importOriginal<
    typeof import("@/features/channels/definitions/channelListFilter")
  >();
  return { ...actual, ...channelFilterMocks };
});
vi.mock("@/features/tags/api", () => tagApiMocks);

beforeAll(() => {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    })),
  });
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function wrap(node: ReactNode) {
  return createElement(MantineProvider, null, node);
}

const TREE: DomainTreeNode[] = [
  {
    id: "dom-commerce",
    name: "Commerce",
    description: null,
    parent_id: null,
    sort_order: 0,
    path: [{ id: "dom-commerce", name: "Commerce" }],
    direct_entity_count: 2,
    entity_count: 2,
    direct_channel_count: 1,
    channel_count: 1,
    children: [],
  },
];

const LONG_DOMAIN_REF = {
  id: "dom-deep",
  name: "Checkout",
  path: [
    { id: "dom-1", name: "Enterprise" },
    { id: "dom-2", name: "Digital Commerce" },
    { id: "dom-3", name: "Order Management" },
    { id: "dom-deep", name: "Checkout" },
  ],
};

function makeEntity(overrides: Partial<BusinessEntity> = {}): BusinessEntity {
  return {
    id: "ent-1",
    table_name: "orders",
    name: "Orders",
    description: null,
    status: "serving",
    deprecated_at: null,
    title_attribute: null,
    domain: {
      id: "dom-commerce",
      name: "Commerce",
      path: [{ id: "dom-commerce", name: "Commerce" }],
    },
    tags: [],
    tag_revision: 1,
    current_version: null,
    channel_links: { writer_count: 0, reader_count: 0 },
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function makeChannel(overrides: Partial<Channel> = {}): Channel {
  return {
    id: "ch-1",
    name: "Order Sync",
    description: null,
    active: true,
    persistently_failing: false,
    failure_streak: 0,
    effective_trigger_type: "trigger.scheduled",
    domain: {
      id: "dom-commerce",
      name: "Commerce",
      path: [{ id: "dom-commerce", name: "Commerce" }],
    },
    tags: [],
    tag_revision: 1,
    latest_version: null,
    entity_targets: { writes: [], reads: [] },
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

beforeEach(() => {
  permissionState.canReadDomains = true;
  permissionState.canEditEntities = true;
  permissionState.canEditChannels = true;
  searchParamsState.value = "";
  window.history.replaceState(null, "", "/console/entities");

  domainApiMocks.fetchDomainTree.mockResolvedValue({
    domains: TREE,
    uncategorized_entity_count: 99,
    uncategorized_channel_count: 88,
  });

  const entityFacets: EntityFacets = {
    by_status: { not_serving: 1, serving: 2, deprecated: 0 },
    by_publish_status: { unpublished: 0 },
    by_domain: {},
    uncategorized_count: 5,
    untagged_count: 0,
    top_tags: [],
  };
  entityApiMocks.fetchEntityFacets.mockResolvedValue(entityFacets);
  entityApiMocks.listEntities.mockResolvedValue({
    items: [makeEntity()],
    total: 1,
    limit: 50,
    offset: 0,
  });
  entityFilterMocks.loadEntitySavedFilters.mockResolvedValue({
    filters: [],
    rememberedId: null,
  });

  const channelFacets: ChannelFacets = {
    total: 3,
    by_state: { active: 2, inactive: 1, failing: 0, draft_ahead: 0 },
    by_trigger: {},
    by_domain: {},
    uncategorized_count: 7,
    untagged_count: 0,
    top_tags: [],
  };
  channelApiMocks.fetchChannelFacets.mockResolvedValue(channelFacets);
  channelApiMocks.listChannels.mockResolvedValue({
    items: [makeChannel()],
    total: 1,
    limit: 50,
    offset: 0,
  });
  channelFilterMocks.loadChannelSavedFilters.mockResolvedValue({
    filters: [],
    rememberedId: null,
  });

  tagApiMocks.listTags.mockResolvedValue({
    items: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
});

describe("DomainAssignModal bulk initial state", () => {
  it("starts with no choice and disables Save until the operator picks a domain or Uncategorized", async () => {
    const onConfirm = vi.fn();
    render(
      wrap(
        <DomainAssignModal
          opened
          count={3}
          tree={TREE}
          onClose={vi.fn()}
          onConfirm={onConfirm}
        />,
      ),
    );

    const saveBtn = screen.getByRole("button", { name: "Save" });
    expect((saveBtn as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Choose a domain")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Choose a domain" }));
    fireEvent.click(await screen.findByText("Commerce"));

    expect((saveBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(saveBtn);
    expect(onConfirm).toHaveBeenCalledWith("dom-commerce");
  });

  it("allows saving Uncategorized once explicitly picked", async () => {
    const onConfirm = vi.fn();
    render(
      wrap(
        <DomainAssignModal
          opened
          count={2}
          tree={TREE}
          onClose={vi.fn()}
          onConfirm={onConfirm}
        />,
      ),
    );

    const saveBtn = screen.getByRole("button", { name: "Save" });
    expect((saveBtn as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Choose a domain" }));
    fireEvent.click(await screen.findByText("Uncategorized"));

    expect((saveBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(saveBtn);
    expect(onConfirm).toHaveBeenCalledWith(null);
  });
});

describe("RecordDomainControl badge rendering", () => {
  it("renders a link with domain:read and plain text without domain:read", () => {
    permissionState.canReadDomains = true;
    const { rerender } = render(
      wrap(
        <RecordDomainControl
          inline
          mode="record"
          canWrite={false}
          countKind="channel"
          domain={LONG_DOMAIN_REF}
          onSaveDomain={vi.fn()}
        />,
      ),
    );

    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe("/console/domains/dom-deep");
    expect(screen.getByText("Enterprise / ... / Checkout")).toBeTruthy();

    permissionState.canReadDomains = false;
    rerender(
      wrap(
        <RecordDomainControl
          inline
          mode="record"
          canWrite={false}
          countKind="channel"
          domain={LONG_DOMAIN_REF}
          onSaveDomain={vi.fn()}
        />,
      ),
    );

    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("Enterprise / ... / Checkout")).toBeTruthy();
  });
});

describe("EntityList domain touchpoints", () => {
  it("uses one Uncategorized count source and synchronizes Uncategorized state across triage tab and tree select", async () => {
    render(wrap(<EntityList />));

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Uncategorized (5)" })).toBeTruthy();
    });
    expect(screen.queryByText("Group by domain")).toBeNull();

    // Open DomainTreeSelect and verify it shows the same count (5, not 99)
    fireEvent.click(screen.getByRole("button", { name: "All domains" }));
    expect(await screen.findByText("5")).toBeTruthy();

    // Select Uncategorized from DomainTreeSelect
    const popoverUncat = screen.getAllByText("Uncategorized").at(-1)!;
    fireEvent.click(popoverUncat);

    await waitFor(() => {
      const tab = screen.getByRole("tab", { name: "Uncategorized (5)" });
      expect(tab.getAttribute("aria-selected")).toBe("true");
    });

    const lastCall = entityApiMocks.listEntities.mock.calls.at(-1)?.[0];
    expect(lastCall?.uncategorized).toBe(true);
    expect(lastCall?.domain_id).toBeUndefined();
  });

  it("renders domain badge as a link only when domain:read is granted", async () => {
    permissionState.canReadDomains = false;
    render(wrap(<EntityList />));

    await waitFor(() => {
      expect(screen.getByText("Commerce")).toBeTruthy();
    });
    expect(screen.queryByRole("link", { name: "Commerce" })).toBeNull();
  });
});

describe("ChannelList domain touchpoints", () => {
  it("uses one Uncategorized count source and synchronizes Uncategorized state across triage tab and tree select", async () => {
    render(wrap(<ChannelList />));

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Uncategorized (7)" })).toBeTruthy();
    });
    expect(screen.queryByText("Group by domain")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "All domains" }));
    expect(await screen.findByText("7")).toBeTruthy();

    const popoverUncat = screen.getAllByText("Uncategorized").at(-1)!;
    fireEvent.click(popoverUncat);

    await waitFor(() => {
      const tab = screen.getByRole("tab", { name: "Uncategorized (7)" });
      expect(tab.getAttribute("aria-selected")).toBe("true");
    });

    const lastCall = channelApiMocks.listChannels.mock.calls.at(-1)?.[0];
    expect(lastCall?.uncategorized).toBe(true);
    expect(lastCall?.domain_id).toBeUndefined();
  });
});
