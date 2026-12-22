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
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import {
  DomainAddAssetModal,
  orderAssetCandidates,
} from "@/features/domains/DomainAddAssetModal";
import { AssetTabs } from "@/features/domains/DomainAssetTabs";
import { TransferDomainDialog } from "@/features/domains/DomainDialogs";
import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import type { DomainTreeNode } from "@/features/domains/types";
import type { BusinessEntity } from "@/features/entities/definitions/types";
import type { Channel } from "@/features/channels/definitions/types";
import { ApiError } from "@/lib/api";
import en from "@/locales/en-US/common.json";

const notificationOpenMock = vi.fn();

const domainApiMocks = vi.hoisted(() => ({
  fetchDomainTree: vi.fn(),
  getDomain: vi.fn(),
  createDomain: vi.fn(),
  patchDomain: vi.fn(),
  deleteDomain: vi.fn(),
  reorderDomains: vi.fn(),
  transferDomain: vi.fn(),
}));

const entityApiMocks = vi.hoisted(() => ({
  listEntities: vi.fn(),
  bulkSetEntityDomain: vi.fn(),
}));

const channelApiMocks = vi.hoisted(() => ({
  listChannels: vi.fn(),
  bulkSetChannelDomain: vi.fn(),
}));

const translateMock = (key: string, params: Record<string, unknown> = {}) => {
  let text = (en as Record<string, string>)[key] ?? key;
  for (const [name, value] of Object.entries(params)) {
    text = text.replaceAll(`{{${name}}}`, String(value));
  }
  return text;
};

vi.mock("@refinedev/core", () => ({
  useTranslate: () => translateMock,
  useNotification: () => ({ open: notificationOpenMock }),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/console/domains/dom-commerce",
}));

vi.mock("@/components/navigation/ConsoleLink", () => ({
  ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>(
    (props, ref) => createElement("a", { ...props, ref }),
  ),
}));

vi.mock("@/features/domains/api", () => domainApiMocks);
vi.mock("@/features/entities/definitions/api", () => entityApiMocks);
vi.mock("@/features/channels/definitions/api", () => channelApiMocks);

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
  globalThis.requestAnimationFrame = (cb: FrameRequestCallback) =>
    window.setTimeout(() => cb(0), 0);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const wrap = ({ children }: { children: ReactNode }) => (
  <MantineProvider env="test">{children}</MantineProvider>
);

const sampleTree: DomainTreeNode[] = [
  {
    id: "dom-commerce",
    name: "Commerce",
    description: "Customer-facing orders",
    parent_id: null,
    sort_order: 0,
    depth: 1,
    path: [{ id: "dom-commerce", name: "Commerce" }],
    direct_entity_count: 2,
    direct_channel_count: 1,
    entity_count: 4,
    channel_count: 2,
    children: [
      {
        id: "dom-orders",
        name: "Orders",
        description: null,
        parent_id: "dom-commerce",
        sort_order: 0,
        depth: 2,
        path: [
          { id: "dom-commerce", name: "Commerce" },
          { id: "dom-orders", name: "Orders" },
        ],
        direct_entity_count: 2,
        direct_channel_count: 1,
        entity_count: 2,
        channel_count: 1,
        children: [],
      },
    ],
  },
  {
    id: "dom-finance",
    name: "Finance",
    description: "Ledger",
    parent_id: null,
    sort_order: 1,
    depth: 1,
    path: [{ id: "dom-finance", name: "Finance" }],
    direct_entity_count: 1,
    direct_channel_count: 1,
    entity_count: 1,
    channel_count: 1,
    children: [],
  },
];

function makeEntity(
  id: string,
  name: string,
  domain: BusinessEntity["domain"] = null,
): BusinessEntity {
  return {
    id,
    table_name: name.toLowerCase().replace(/\s+/g, "_"),
    name,
    description: null,
    title_attribute: null,
    deprecated_at: null,
    ever_published: true,
    current_version: {
      id: "0123456789abcdef",
      version: 1,
      publish_status: "published",
      table_name: name.toLowerCase().replace(/\s+/g, "_"),
      alignment: {
        table_present: true,
        latest_job_id: null,
        latest_job_status: null,
      },
    },
    tags: [],
    tag_revision: 1,
    domain,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-15T12:00:00Z",
    management_capabilities: {
      definition: true,
      access_policy: false,
      view_memberships: true,
      manage_memberships: false,
    },
  };
}

function makeChannel(
  id: string,
  name: string,
  domain: Channel["domain"] = null,
): Channel {
  return {
    id,
    name,
    description: null,
    active: true,
    draft_revision: 1,
    draft_updated_at: "2026-11-15T12:00:00Z",
    latest_version: {
      number: 1,
      published_at: "2026-11-10T00:00:00Z",
      trigger_type: "trigger.scheduled",
    },
    failure_streak: 0,
    persistently_failing: false,
    tags: [],
    tag_revision: 1,
    domain,
    effective_trigger_type: "trigger.scheduled",
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-15T12:00:00Z",
  };
}

describe("orderAssetCandidates", () => {
  it("puts Uncategorized first, then other domains, then already-in-target", () => {
    const ordered = orderAssetCandidates(
      [
        {
          id: "ent-uncat",
          name: "Uncat",
          secondary: "uncat",
          domain: null,
        },
        {
          id: "ent-same",
          name: "Same",
          secondary: "same",
          domain: {
            id: "dom-commerce",
            name: "Commerce",
            path: [{ id: "dom-commerce", name: "Commerce" }],
          },
        },
        {
          id: "ent-other",
          name: "Other",
          secondary: "other",
          domain: {
            id: "dom-finance",
            name: "Finance",
            path: [{ id: "dom-finance", name: "Finance" }],
          },
        },
        {
          id: "ent-uncat",
          name: "Uncat",
          secondary: "uncat",
          domain: null,
        },
      ],
      "dom-commerce",
    );

    expect(ordered.map((item) => item.id)).toEqual([
      "ent-uncat",
      "ent-other",
      "ent-same",
    ]);
  });
});

describe("AssetTabs Entities", () => {
  it("builds list query from include_subdomains switch and search, and removes selected to Uncategorized", async () => {
    const onRefreshTree = vi.fn();
    entityApiMocks.listEntities.mockResolvedValue({
      items: [
        makeEntity("ent-1", "Order", {
          id: "dom-orders",
          name: "Orders",
          path: [
            { id: "dom-commerce", name: "Commerce" },
            { id: "dom-orders", name: "Orders" },
          ],
        }),
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });
    entityApiMocks.bulkSetEntityDomain.mockResolvedValue({ items: [] });

    render(
      <AssetTabs
        canReadEntities
        canReadChannels={false}
        canWriteChannels={false}
        tab="entities"
        onTabChange={vi.fn()}
        uncategorizedEntityCount={0}
        uncategorizedChannelCount={0}
        domain={sampleTree[0]}
        tree={sampleTree}
        canWriteEntities
        onRefreshTree={onRefreshTree}
      />,
      { wrapper: wrap },
    );

    await waitFor(() => {
      expect(entityApiMocks.listEntities).toHaveBeenCalledWith(
        expect.objectContaining({
          domain_id: "dom-commerce",
          include_subdomains: true,
          limit: 50,
          offset: 0,
        }),
      );
    });

    expect(await screen.findByText("Order")).toBeTruthy();

    // Toggle Include subdomains off
    const toggle = screen.getByRole("switch", { name: "Include subdomains" });
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(entityApiMocks.listEntities).toHaveBeenCalledWith(
        expect.objectContaining({
          domain_id: "dom-commerce",
          include_subdomains: false,
        }),
      );
    });

    // Search
    const searchInput = screen.getByPlaceholderText("Search");
    fireEvent.change(searchInput, { target: { value: "Order" } });
    fireEvent.keyDown(searchInput, { key: "Enter" });

    await waitFor(() => {
      expect(entityApiMocks.listEntities).toHaveBeenCalledWith(
        expect.objectContaining({
          domain_id: "dom-commerce",
          include_subdomains: false,
          q: "Order",
        }),
      );
    });

    // Select row and remove to Uncategorized
    const checkbox = screen.getByRole("checkbox", { name: "Order" });
    fireEvent.click(checkbox);

    expect(screen.queryByRole("button", { name: "Remove to Uncategorized" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Change domain" }));
    fireEvent.click(await screen.findByRole("button", { name: "Choose a domain" }));
    fireEvent.click(await screen.findByText("Uncategorized"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(entityApiMocks.bulkSetEntityDomain).toHaveBeenCalledWith(
        ["ent-1"],
        null,
      );
      expect(onRefreshTree).toHaveBeenCalled();
    });
  });

  it("hides selection and add controls when canWriteEntities is false", async () => {
    entityApiMocks.listEntities.mockResolvedValue({
      items: [makeEntity("ent-1", "Order")],
      total: 1,
      limit: 50,
      offset: 0,
    });

    render(
      <AssetTabs
        canReadEntities
        canReadChannels={false}
        canWriteChannels={false}
        tab="entities"
        onTabChange={vi.fn()}
        uncategorizedEntityCount={0}
        uncategorizedChannelCount={0}
        domain={sampleTree[0]}
        tree={sampleTree}
        canWriteEntities={false}
        onRefreshTree={vi.fn()}
      />,
      { wrapper: wrap },
    );

    expect(await screen.findByText("Order")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Move existing entities here" })).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "Order" })).toBeNull();
  });
});

describe("AssetTabs Channels", () => {
  it("assigns the selected channel page in one request", async () => {
    const channels = Array.from({ length: 5 }, (_, i) =>
      makeChannel(`chn-${i}`, `Sync ${i}`),
    );
    channelApiMocks.listChannels.mockResolvedValue({
      items: channels,
      total: 5,
      limit: 50,
      offset: 0,
    });

    render(
      <AssetTabs
        canReadChannels
        canReadEntities={false}
        canWriteEntities={false}
        tab="channels"
        onTabChange={vi.fn()}
        uncategorizedEntityCount={0}
        uncategorizedChannelCount={0}
        domain={sampleTree[0]}
        tree={sampleTree}
        canWriteChannels
        onRefreshTree={vi.fn()}
      />,
      { wrapper: wrap },
    );

    await waitFor(() => {
      expect(channelApiMocks.listChannels).toHaveBeenCalledWith(
        expect.objectContaining({
          domain_id: "dom-commerce",
          include_subdomains: true,
        }),
      );
    });

    expect(await screen.findByText("Sync 0")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    fireEvent.click(screen.getByRole("button", { name: "Change domain" }));
    fireEvent.click(await screen.findByRole("button", { name: "Choose a domain" }));
    fireEvent.click(await screen.findByText("Uncategorized"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(channelApiMocks.bulkSetChannelDomain).toHaveBeenCalledOnce());
    expect(channelApiMocks.bulkSetChannelDomain).toHaveBeenCalledWith(
      channels.map(({ id }) => id),
      null,
    );
  });
});

describe("AssetTabs", () => {
  it("falls back to the permitted tab without fetching unauthorized assets", async () => {
    channelApiMocks.listChannels.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    render(<AssetTabs canReadEntities={false} canReadChannels tab="entities" onTabChange={vi.fn()}
      tree={sampleTree} domain={sampleTree[0]} uncategorizedEntityCount={0} uncategorizedChannelCount={0}
      canWriteEntities={false} canWriteChannels={false} onRefreshTree={vi.fn()} />, { wrapper: wrap });
    await waitFor(() => expect(channelApiMocks.listChannels).toHaveBeenCalled());
    expect(screen.queryByRole("tab", { name: /Business Entities/ })).toBeNull();
    expect(entityApiMocks.listEntities).not.toHaveBeenCalled();
    expect(screen.queryByText("Move existing channels here")).toBeNull();
  });

  it("queries uncategorized=true and shows create-domain hint when tree is empty", async () => {
    const onCreateDomain = vi.fn();
    entityApiMocks.listEntities.mockResolvedValue({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });

    render(
      <AssetTabs
        canReadEntities canReadChannels tab="entities" onTabChange={vi.fn()}
        domain={null}
        tree={[]}
        uncategorizedEntityCount={0}
        uncategorizedChannelCount={0}
        canWriteEntities
        canWriteChannels
        onCreateDomain={onCreateDomain}
        onRefreshTree={vi.fn()}
      />,
      { wrapper: wrap },
    );

    await waitFor(() => {
      expect(entityApiMocks.listEntities).toHaveBeenCalledWith(
        expect.objectContaining({
          uncategorized: true,
        }),
      );
    });

    expect(
      await screen.findByText(
        "Create a Business Domain first to organize these uncategorized assets.",
      ),
    ).toBeTruthy();
    const createBtns = screen.getAllByRole("button", { name: "New top-level domain" });
    fireEvent.click(createBtns[0]);
    expect(onCreateDomain).toHaveBeenCalled();
  });
});

describe("DomainAddAssetModal", () => {
  it("retries a failed page and reaches assets beyond the first 50", async () => {
    entityApiMocks.listEntities.mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ items: [makeEntity("a", "First", null)], total: 51 })
      .mockResolvedValueOnce({ items: [makeEntity("b", "Last", null)], total: 51 });
    render(<DomainAddAssetModal opened kind="entity" domainId="target"
      domainName="Target" onClose={vi.fn()} onConfirm={vi.fn()} />, { wrapper: wrap });
    fireEvent.click(await screen.findByText("Could not load assets. Retry"));
    fireEvent.click(await screen.findByText("First"));
    fireEvent.click(screen.getByText("2"));
    expect(await screen.findByText("Last")).toBeTruthy();
    expect(entityApiMocks.listEntities).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 50 }));
    expect(screen.getByText("Move selected (0)")).toBeTruthy();
  });

  it("shows Uncategorized first and displays current domain for already-assigned records", async () => {
    const onConfirm = vi.fn();
    entityApiMocks.listEntities.mockImplementation(
      async (params?: { uncategorized?: boolean }) => {
        if (params?.uncategorized) {
          return {
            items: [makeEntity("ent-uncat", "Raw Lead", null)],
            total: 1,
            limit: 50,
            offset: 0,
          };
        }
        return {
          items: [
            makeEntity("ent-other", "Invoice", {
              id: "dom-finance",
              name: "Finance",
              path: [{ id: "dom-finance", name: "Finance" }],
            }),
            makeEntity("ent-uncat", "Raw Lead", null),
          ],
          total: 2,
          limit: 50,
          offset: 0,
        };
      },
    );

    render(
      <DomainAddAssetModal
        opened
        kind="entity"
        domainId="dom-commerce"
        domainName="Commerce"
        onClose={vi.fn()}
        onConfirm={onConfirm}
      />,
      { wrapper: wrap },
    );

    expect(await screen.findByText("Raw Lead")).toBeTruthy();
    expect(screen.getByText("Invoice")).toBeTruthy();
    expect(screen.getByText("Finance")).toBeTruthy();

    const rows = Array.from(
      document.querySelectorAll("[data-picker-item]"),
    ).map((el) => el.getAttribute("data-picker-item"));
    expect(rows).toEqual(["ent-uncat", "ent-other"]);

    fireEvent.click(screen.getByRole("checkbox", { name: "Raw Lead" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Invoice" }));
    fireEvent.click(screen.getByRole("button", { name: "Move selected (2)" }));

    expect(onConfirm).toHaveBeenCalledWith(["ent-uncat", "ent-other"]);
  });
});

describe("TransferDomainDialog", () => {
  function TransferHarness({
    onTransferred,
  }: {
    onTransferred: (result: {
      deleted: boolean;
      targetDomainId: string | null;
      sourceDomainId: string;
    }) => void;
  }) {
    const mutation = useConsoleMutation();
    return (
      <>
        <TransferDomainDialog
          domain={sampleTree[0]}
          tree={sampleTree}
          mutation={mutation}
          onClose={vi.fn()}
          onTransferred={onTransferred}
        />
        {mutation.dialog}
      </>
    );
  }

  it("submits transfer payload and navigates via onTransferred when delete_source succeeds", async () => {
    const onTransferred = vi.fn();
    domainApiMocks.transferDomain.mockResolvedValue({
      moved_subdomain_count: 1,
      moved_entity_count: 2,
      moved_channel_count: 1,
      deleted: true,
    });

    render(<TransferHarness onTransferred={onTransferred} />, {
      wrapper: wrap,
    });

    // Pick Finance as target
    const targetTrigger = screen.getByRole("button", {
      name: "Choose a domain",
    });
    fireEvent.click(targetTrigger);
    const financeOption = await screen.findByText("Finance");
    fireEvent.click(financeOption);

    for (const checkbox of screen.getAllByRole("checkbox", { name: /Move direct/ })) {
      fireEvent.click(checkbox);
    }

    // Check delete source
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: "Delete source domain after transfer",
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Transfer" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm transfer" }));

    await waitFor(() => {
      expect(domainApiMocks.transferDomain).toHaveBeenCalledWith(
        "dom-commerce",
        {
          target_domain_id: "dom-finance",
          move_subdomains: true,
          move_entities: true,
          move_channels: true,
          delete_source: true,
        },
      );
      expect(onTransferred).toHaveBeenCalledWith({
        deleted: true,
        targetDomainId: "dom-finance",
        sourceDomainId: "dom-commerce",
      });
    });
  });

  it("renders conflicting_names when transfer returns DOMAIN_NAME_CONFLICT", async () => {
    domainApiMocks.transferDomain.mockRejectedValue(
      new ApiError(
        409,
        "DOMAIN_NAME_CONFLICT",
        "Conflicting names",
        "req-conflict",
        { conflicting_names: ["Orders", "Returns"] },
      ),
    );

    render(<TransferHarness onTransferred={vi.fn()} />, { wrapper: wrap });
    expect((screen.getByRole("button", { name: "Transfer" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /Move direct subdomains/ }));
    fireEvent.click(screen.getByRole("button", { name: "Choose a domain" }));
    fireEvent.click(await screen.findByText("Finance"));

    fireEvent.click(screen.getByRole("button", { name: "Transfer" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm transfer" }));

    const conflictBlock = await screen.findByTestId("transfer-conflict-names");
    expect(conflictBlock.textContent).toContain("Orders, Returns");
  });
});
