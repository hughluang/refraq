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
import {
  createElement,
  forwardRef,
  type ComponentProps,
  type ReactNode,
} from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import { DomainLandscape, mapLandscape } from "@/features/domains/DomainLandscape";
import { DomainWorkbench } from "@/features/domains/DomainWorkbench";
import type { LandscapeMap } from "@/features/domains/landscape/LandscapeMap";
import {
  TREE_INDENT_MAX_LEVEL,
  TREE_INDENT_STEP_PX,
  filterDomainTree,
  reorderSiblingIds,
} from "@/features/domains/treeUtils";
import type {
  DomainBreadcrumb,
  DomainLandscapeResponse,
  DomainTreeNode,
  DomainTreeResponse,
} from "@/features/domains/types";
import { ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import en from "@/locales/en-US/common.json";

const setEntityDomain = vi.hoisted(() => vi.fn());
vi.mock("@/features/entities/definitions/api", () => ({ setEntityDomain }));

const pushMock = vi.fn();
const replaceMock = vi.fn();
let routeQuery = "";
let routePath = "/console/domains";
let translate: typeof translateMock;
let permissions = ["entity:read"];
let canWriteMock = true;
const notificationOpenMock = vi.fn();

const apiMocks = vi.hoisted(() => ({
  fetchDomainTree: vi.fn(),
  getDomain: vi.fn(),
  createDomain: vi.fn(),
  patchDomain: vi.fn(),
  deleteDomain: vi.fn(),
  reorderDomains: vi.fn(),
  fetchDomainLandscape: vi.fn(),
  fetchDomainLandscapeActivity: vi.fn(),
}));

const translateMock = (key: string, params: Record<string, unknown> = {}) => {
  let text = (en as Record<string, string>)[key] ?? key;
  for (const [name, value] of Object.entries(params)) {
    text = text.replaceAll(`{{${name}}}`, String(value));
  }
  return text;
};

vi.mock("@refinedev/core", () => ({
  useTranslate: () => translate ?? translateMock,
  usePermissions: () => ({ data: permissions }),
  useGetLocale: () => () => "en-US",
  useCan: ({ resource, action }: { resource: string; action: string }) => {
    if (resource === "domains" && action !== "list" && action !== "show") {
      return { data: { can: canWriteMock } };
    }
    return { data: { can: true } };
  },
  useNotification: () => ({ open: notificationOpenMock }),
  CanAccess: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/console/domains",
}));

vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleNavigation: () => ({ push: pushMock, replace: replaceMock }),
  useConsoleLocation: () => ({
    pathname: routePath,
    search: new URLSearchParams(routeQuery),
    href: "/console/domains",
  }),
}));

vi.mock("@/components/navigation/ConsoleLink", () => ({
  ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>(
    (props, ref) => createElement("a", { ...props, ref }),
  ),
}));

vi.mock("@/components/layout/PageChrome", () => ({
  PageChrome: ({
    title,
    recordTitle,
    status,
    description,
    actions,
    children,
  }: {
    title?: ReactNode;
    recordTitle?: ReactNode;
    status?: string;
    description?: ReactNode;
    actions?: ReactNode;
    children: ReactNode;
  }) => (
    <div>
      <header>
        <h1>{recordTitle || title}</h1>
        {description ? <p>{description}</p> : null}
        {actions}
      </header>
      <main>{status === "ready" ? children : null}</main>
    </div>
  ),
}));

vi.mock("@/features/domains/api", () => apiMocks);
vi.mock("@/features/domains/landscape/LandscapeMap", () => ({
  LandscapeMap: ({ assets, selection, lens, relationFilter, onOpenUncategorized, renderAction }: ComponentProps<typeof LandscapeMap>) => (
    <div data-lens={lens} data-filter={relationFilter}>
      <output aria-label="Focused asset">{selection?.kind === "asset" ? assets.find(({ id }) => id === selection.id)?.name : ""}</output>
      {selection && renderAction(assets.find(asset => asset.id === selection.id)!)}
      <button onClick={onOpenUncategorized}>Open uncategorized from map</button>
    </div>
  ),
}));

beforeAll(() => {
  HTMLElement.prototype.scrollIntoView = vi.fn();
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
  if (!("fonts" in document) || !document.fonts) {
    Object.defineProperty(document, "fonts", {
      writable: true,
      value: {
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      },
    });
  }
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/console/domains");
  routeQuery = "";
  routePath = "/console/domains";
  translate = translateMock;
  permissions = ["entity:read"];
  vi.clearAllMocks();
  apiMocks.fetchDomainLandscape.mockReset();
  apiMocks.fetchDomainLandscapeActivity.mockReset();
  apiMocks.fetchDomainLandscapeActivity.mockResolvedValue({ assets: [] });
  canWriteMock = true;
});

const wrap = ({ children }: { children: ReactNode }) => (
  <MantineProvider env="test">{children}</MantineProvider>
);

function makeDeepChain(depth: number): DomainTreeNode[] {
  const path: DomainBreadcrumb[] = [];
  let root: DomainTreeNode | null = null;
  let current: DomainTreeNode | null = null;
  for (let level = 1; level <= depth; level += 1) {
    const id = `dom-level-${level}`;
    const name = `Level ${level} Domain`;
    path.push({ id, name });
    const node: DomainTreeNode = {
      id,
      name,
      description: null,
      parent_id: current ? current.id : null,
      sort_order: 0,
      depth: level,
      path: [...path],
      direct_entity_count: level === depth ? 2 : 0,
      direct_channel_count: level === depth ? 1 : 0,
      entity_count: 2,
      channel_count: 1,
      children: [],
    };
    if (!root) {
      root = node;
    } else if (current) {
      current.children.push(node);
    }
    current = node;
  }
  return root ? [root] : [];
}

const sampleTree: DomainTreeResponse = {
  domains: [
    {
      id: "dom-commerce",
      name: "Commerce",
      description: "Customer-facing orders",
      parent_id: null,
      sort_order: 0,
      depth: 1,
      path: [{ id: "dom-commerce", name: "Commerce" }],
      direct_entity_count: 1,
      direct_channel_count: 0,
      entity_count: 4,
      channel_count: 2,
      children: [
        {
          id: "dom-orders",
          name: "Orders",
          description: "Order lifecycle",
          parent_id: "dom-commerce",
          sort_order: 0,
          depth: 2,
          path: [
            { id: "dom-commerce", name: "Commerce" },
            { id: "dom-orders", name: "Orders" },
          ],
          direct_entity_count: 3,
          direct_channel_count: 2,
          entity_count: 3,
          channel_count: 2,
          children: [],
        },
        {
          id: "dom-returns",
          name: "Returns",
          description: null,
          parent_id: "dom-commerce",
          sort_order: 1,
          depth: 2,
          path: [
            { id: "dom-commerce", name: "Commerce" },
            { id: "dom-returns", name: "Returns" },
          ],
          direct_entity_count: 0,
          direct_channel_count: 0,
          entity_count: 0,
          channel_count: 0,
          children: [],
        },
      ],
    },
    {
      id: "dom-finance",
      name: "Finance",
      description: "Ledger and billing",
      parent_id: null,
      sort_order: 1,
      depth: 1,
      path: [{ id: "dom-finance", name: "Finance" }],
      direct_entity_count: 2,
      direct_channel_count: 1,
      entity_count: 2,
      channel_count: 1,
      children: [],
    },
  ],
  uncategorized_entity_count: 3,
  uncategorized_channel_count: 1,
};

describe("treeUtils", () => {
  it("filterDomainTree keeps matching descendants and all ancestors", () => {
    const { filtered, matchedAncestorIds } = filterDomainTree(
      sampleTree.domains,
      "Orders",
    );
    expect(filtered).toHaveLength(1);
    expect(filtered[0].id).toBe("dom-commerce");
    expect(filtered[0].children).toHaveLength(1);
    expect(filtered[0].children[0].id).toBe("dom-orders");
    expect(matchedAncestorIds).toContain("dom-commerce");
  });

  it("reorderSiblingIds swaps adjacent siblings and returns null at boundaries", () => {
    const siblings = sampleTree.domains;
    expect(reorderSiblingIds(siblings, "dom-commerce", "up")).toBeNull();
    expect(reorderSiblingIds(siblings, "dom-finance", "down")).toBeNull();
    expect(reorderSiblingIds(siblings, "dom-commerce", "down")).toEqual([
      "dom-finance",
      "dom-commerce",
    ]);
    expect(reorderSiblingIds(siblings, "dom-finance", "up")).toEqual([
      "dom-finance",
      "dom-commerce",
    ]);
  });
});

describe("DomainWorkbench", () => {
  it("reclaims the rail column without remounting the map", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    apiMocks.fetchDomainLandscapeActivity.mockResolvedValue({ assets: [] });
    render(<DomainWorkbench />, { wrapper: wrap });
    const map = await screen.findByTestId("domain-landscape");
    fireEvent.click(screen.getByLabelText("Collapse domain tree"));
    expect(document.querySelector(".domain-workbench__rail")).toBeNull();
    fireEvent.click(within(map).getByLabelText("Expand domain tree"));
    expect(screen.getByTestId("domain-tree-rail")).toBeTruthy();
    expect(screen.getByTestId("domain-landscape")).toBe(map);
    expect(apiMocks.fetchDomainLandscape).toHaveBeenCalledOnce();
  });

  it("keeps tree, map and activity loaded across tree clicks and provider rerenders", async () => {
    apiMocks.fetchDomainLandscapeActivity.mockResolvedValue({ assets: [] });
    apiMocks.fetchDomainTree.mockResolvedValue({ ...sampleTree });
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    const { rerender } = render(<DomainWorkbench />, { wrapper: wrap });
    const map = await screen.findByTestId("domain-landscape");
    fireEvent.click(screen.getByRole("button", { name: "Commerce" }));
    routePath = "/console/domains/dom-commerce";
    translate = (...args) => translateMock(...args);
    rerender(<DomainWorkbench />);
    await screen.findByRole("heading", { name: "Commerce" });
    expect(apiMocks.fetchDomainTree).toHaveBeenCalledOnce();
    expect(apiMocks.fetchDomainLandscape).toHaveBeenCalledOnce();
    expect(apiMocks.fetchDomainLandscapeActivity).toHaveBeenCalledOnce();
    expect(screen.getByTestId("domain-landscape")).toBe(map);
    expect(pushMock).not.toHaveBeenCalled();
    expect(location.pathname).toBe(routePath);
  });


  it("follows an asset across scopes and restores a deep link on the same landscape", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    routeQuery = "tab=relations";
    routePath = "/console/domains/dom-orders";
    const { rerender } = render(<DomainWorkbench />, { wrapper: wrap });
    const search = await screen.findByRole("combobox", { name: "Find an entity or channel" });
    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "Order" } });
    fireEvent.click(await screen.findByRole("option", { name: /Order/ }));
    expect(pushMock).not.toHaveBeenCalled();
    expect(location.pathname + location.search).toBe("/console/domains?view=uncategorized&asset=ent-order");
    routePath = "/console/domains";
    routeQuery = "view=uncategorized&asset=ent-order";
    rerender(<DomainWorkbench />);
    expect(screen.getByLabelText("Focused asset").textContent).toBe("Order");
    fireEvent.click(screen.getByRole("button", { name: "Assign assets" }));
    expect(location.pathname + location.search).toBe("/console/domains?view=uncategorized&tab=entities");
    routeQuery = "";
    routePath = "/console/domains/dom-orders";
    rerender(<DomainWorkbench />);
    expect(screen.getByLabelText("Focused asset").textContent).toBe("");
    expect(apiMocks.fetchDomainLandscape).toHaveBeenCalledOnce();
  });

  it("assigns the inspected asset and follows its new owner after success", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    routePath = "/console/domains";
    routeQuery = "view=uncategorized&asset=ent-order";
    render(<DomainWorkbench />, { wrapper: wrap });
    fireEvent.click(await screen.findByRole("button", { name: "Assign domain" }));
    fireEvent.click(screen.getByRole("button", { name: "Choose a domain" }));
    fireEvent.click((await screen.findAllByText("Commerce")).at(-1)!);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(setEntityDomain).toHaveBeenCalledWith("ent-order", "dom-commerce");
      expect(location.pathname + location.search).toBe("/console/domains/dom-commerce?asset=ent-order");
    });
  });

  it("opens the allowed channel tab for readers without entity definition access", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    permissions = ["entity:data_read"];
    routePath = "/console/domains/dom-orders";
    render(<DomainWorkbench />, { wrapper: wrap });
    fireEvent.click(await screen.findByRole("button", { name: "Manage assets" }));
    expect(location.pathname + location.search).toBe("/console/domains/dom-orders?tab=channels");
  });

  it("shows empty overview with create action when tree is empty and hides triage", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue({
      domains: [],
      uncategorized_entity_count: 0,
      uncategorized_channel_count: 0,
    });
    apiMocks.fetchDomainLandscape.mockResolvedValue({ domains: [], assets: [], edges: [] });

    render(<DomainWorkbench />, { wrapper: wrap });

    expect(
      (await screen.findAllByText("No business domains yet")).length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole("button", { name: "New top-level domain" }).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/Triage/i)).toBeNull();
  });

  it("hides write actions for a reader without domain:write", async () => {
    apiMocks.fetchDomainLandscape.mockResolvedValue({ domains: [], assets: [], edges: [] });
    canWriteMock = false;
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);

    routePath = "/console/domains/dom-orders";
    render(<DomainWorkbench />, { wrapper: wrap });

    expect(await screen.findByRole("heading", { name: "Orders" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New top-level domain" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add subdomain" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByLabelText(/More actions for/i)).toBeNull();
  });

  it("filters tree in rail keeping ancestors and sends reorder payload on move down", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue({ domains: [], assets: [], edges: [] });
    apiMocks.reorderDomains.mockResolvedValue({ domains: [] });

    render(<DomainWorkbench />, { wrapper: wrap });

    const rail = within(await screen.findByTestId("domain-tree-rail"));
    expect(await rail.findByText("Commerce")).toBeTruthy();
    expect(rail.getByText("Uncategorized")).toBeTruthy();
    expect(rail.getByText("4")).toBeTruthy();

    const search = screen.getByPlaceholderText("Filter domains...");
    fireEvent.change(search, { target: { value: "Orders" } });

    expect(rail.getByText("Commerce")).toBeTruthy();
    expect(rail.getByText("Orders")).toBeTruthy();
    expect(rail.queryByText("Finance")).toBeNull();

    fireEvent.change(search, { target: { value: "" } });
    expect(rail.getByText("Finance")).toBeTruthy();

    const moreBtn = screen.getByLabelText("More actions for Commerce");
    fireEvent.click(moreBtn);
    const moveDownItem = await screen.findByText("Move down");
    fireEvent.click(moveDownItem);

    await waitFor(() => {
      expect(apiMocks.reorderDomains).toHaveBeenCalledWith({
        parent_id: null,
        ordered_ids: ["dom-finance", "dom-commerce"],
      });
    });
  });

  it("maps 422 field validation and domain problem codes on create dialog", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTree);
    apiMocks.fetchDomainLandscape.mockResolvedValue({ domains: [], assets: [], edges: [] });
    apiMocks.createDomain.mockRejectedValue(
      new ApiError(
        422,
        "DOMAIN_NAME_CONFLICT",
        "Another Business Domain at this level already uses that name.",
        "req-1",
        {},
        [{ field: "name", message: "Duplicate name" }],
      ),
    );

    render(<DomainWorkbench />, { wrapper: wrap });

    const createBtn = await screen.findByRole("button", { name: "New top-level domain" });
    fireEvent.click(createBtn);

    const nameInput = await screen.findByLabelText(/Name/i);
    fireEvent.change(nameInput, { target: { value: "Commerce" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    expect(await screen.findByText("Duplicate name")).toBeTruthy();
  });

  it("resolves localized messages for every domain problem code", () => {
    const codes = [
      "DOMAIN_NOT_FOUND",
      "DOMAIN_PARENT_NOT_FOUND",
      "DOMAIN_NAME_INVALID",
      "DOMAIN_DESCRIPTION_INVALID",
      "DOMAIN_NAME_CONFLICT",
      "DOMAIN_CYCLE_INVALID",
      "DOMAIN_DEPTH_EXCEEDED",
      "DOMAIN_ORDER_INVALID",
      "DOMAIN_TRANSFER_INVALID",
      "DOMAIN_IN_USE_BARE",
    ];
    for (const code of codes) {
      const msg = problemMessage(
        translateMock,
        new ApiError(422, code, "server detail"),
        "fallback",
      );
      expect(msg).not.toBe("fallback");
      expect(msg).not.toBe("server detail");
      expect(msg.length).toBeGreaterThan(0);
    }
    const inUseMsg = problemMessage(
      translateMock,
      new ApiError(409, "DOMAIN_IN_USE", "server", "req-1", {
        child_count: 1,
        entity_count: 2,
        channel_count: 3,
      }),
      "fallback",
    );
    expect(inUseMsg).toContain("Subdomains 1, Entities 2, Channels 3");
  });
});

function landscapeAsset(
  asset: Pick<DomainLandscapeResponse["assets"][number], "id" | "name" | "kind" | "description" | "domain_id">,
): DomainLandscapeResponse["assets"][number] {
  return {
    status: asset.kind === "entity" ? "serving" : "draft",
    ...asset,
  };
}

const landscapeFixture: DomainLandscapeResponse = {
  domains: [],
  assets: [
    landscapeAsset({ id: "ent-order", name: "Order", kind: "entity", description: null, domain_id: null }),
    landscapeAsset({ id: "ent-customer", name: "Customer", kind: "entity", description: null, domain_id: null }),
  ],
  edges: [
    { source: "ent-order", target: "ent-customer", kind: "reference", attributes: ["Buyer", "Recipient"] },
  ],
};

describe("DomainLandscape", () => {
  const navigation = {
    assetId: null,
    scopeRevision: 0,
    onNavigate: vi.fn(),
    renderAction: () => null,
    onSelectDomain: vi.fn(),
    onSelectUncategorized: vi.fn(),
  };

  it("projects the API actor edges into data flow while retaining raw identity and reference fields", () => {
    const raw: DomainLandscapeResponse["edges"] = [
      { source: "job", target: "orders", kind: "read", attributes: [] },
      { source: "job", target: "orders", kind: "write", attributes: [] },
      { source: "orders", target: "customers", kind: "reference", attributes: ["Buyer", "Receiver"] },
      { source: "job", target: "notify", kind: "call", attributes: [] },
      { source: "people", target: "people", kind: "reference", attributes: ["Manager"] },
    ];
    const { edges } = mapLandscape({ domains: [], assets: [], edges: raw });
    expect(edges.map(edge => [edge.source, edge.target])).toEqual([
      ["orders", "job"], ["job", "orders"], ["customers", "orders"], ["job", "notify"], ["people", "people"],
    ]);
    expect(edges[2].attributes).toEqual(["Buyer", "Receiver"]);
    expect(edges[0].id).toBe(JSON.stringify(["job", "read", "orders"]));
  });

  it("searches uncategorized objects and clears stale selection", async () => {
    apiMocks.fetchDomainLandscape.mockResolvedValueOnce(landscapeFixture).mockResolvedValueOnce({
      ...landscapeFixture,
      assets: [landscapeFixture.assets[1]],
      edges: [],
    });
    const onSelectUncategorized = vi.fn();
    const onNavigate = vi.fn();
    const { rerender } = render(
      <DomainLandscape {...navigation} treeSnapshot={null} onNavigate={onNavigate} onSelectUncategorized={onSelectUncategorized} />,
      { wrapper: wrap },
    );

    const search = await screen.findByRole("combobox", { name: "Find an entity or channel" });
    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "Order" } });
    fireEvent.click(await screen.findByRole("option", { name: /Order/ }));
    expect(onNavigate).toHaveBeenCalledWith(expect.objectContaining({ id: "ent-order" }));
    rerender(<DomainLandscape {...navigation} treeSnapshot={null} scope={null} assetId="ent-order"
      onNavigate={onNavigate} onSelectUncategorized={onSelectUncategorized} />);
    expect(screen.getByLabelText("Focused asset").textContent).toBe("Order");
    fireEvent.click(screen.getByRole("button", { name: "Open uncategorized from map" }));
    expect(onSelectUncategorized).toHaveBeenCalledOnce();

    rerender(<DomainLandscape {...navigation} treeSnapshot={sampleTree} scope={null} assetId="ent-order" onNavigate={onNavigate} onSelectUncategorized={onSelectUncategorized} />);
    expect((await screen.findByLabelText("Focused asset")).textContent).toBe("");
    expect(onNavigate).toHaveBeenLastCalledWith(null, true);
  });

  it("clears a selection that falls outside the relation filter and switches lenses", async () => {
    apiMocks.fetchDomainLandscape.mockResolvedValue({
      domains: [
        { id: "dom-sales", name: "Sales", parent_id: null },
        { id: "dom-ops", name: "Ops", parent_id: null },
      ],
      assets: [
        landscapeAsset({ id: "ent-order", name: "Order", kind: "entity", description: null, domain_id: "dom-sales" }),
        landscapeAsset({ id: "ent-invoice", name: "Invoice", kind: "entity", description: null, domain_id: "dom-sales" }),
        landscapeAsset({ id: "ch-sync", name: "Order Sync", kind: "channel", description: null, domain_id: "dom-ops" }),
      ],
      edges: [
        { source: "ent-order", target: "ent-invoice", kind: "reference", attributes: ["InvoiceId"] },
        { source: "ch-sync", target: "ent-order", kind: "write", attributes: [] },
      ],
    });

    const onNavigate = vi.fn();
    const view = (assetId: string | null, scope?: string) => (
      <DomainLandscape {...navigation} treeSnapshot={sampleTree} assetId={assetId}
        scope={scope} onNavigate={onNavigate} />
    );
    const { rerender } = render(view(null), { wrapper: wrap });

    const search = await screen.findByRole("combobox", { name: "Find an entity or channel" });
    expect(screen.getByText("Objects 3 · Relations 2")).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "7d Heat" }));
    expect(screen.getByText("0 entity calls · 0 channel runs · 3 cold")).toBeTruthy();
    expect(document.querySelector("[data-lens='heat']")).toBeTruthy();

    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "Invoice" } });
    fireEvent.click(await screen.findByRole("option", { name: /Invoice/ }));
    expect(onNavigate).toHaveBeenLastCalledWith(expect.objectContaining({ id: "ent-invoice" }));
    rerender(view("ent-invoice", "dom-sales"));
    expect(screen.getByLabelText("Focused asset").textContent).toBe("Invoice");

    const filter = screen.getByRole("combobox", { name: "Show" });
    fireEvent.click(filter);
    fireEvent.click(await screen.findByRole("option", { name: "Writes" }));
    expect(onNavigate).toHaveBeenLastCalledWith(null);
    rerender(view(null, "dom-sales"));
    expect(screen.getByLabelText("Focused asset").textContent).toBe("");
    expect(document.querySelector("[data-filter='write']")).toBeTruthy();

    fireEvent.click(filter);
    fireEvent.click(await screen.findByRole("option", { name: "All relations" }));
    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "Order Sync" } });
    fireEvent.click(await screen.findByRole("option", { name: /Order Sync/ }));
    expect(onNavigate).toHaveBeenLastCalledWith(expect.objectContaining({ id: "ch-sync" }));
    rerender(view("ch-sync", "dom-ops"));
    expect(screen.getByLabelText("Focused asset").textContent).toBe("Order Sync");
    fireEvent.click(filter);
    fireEvent.click(await screen.findByRole("option", { name: "Writes" }));
    expect(screen.getByLabelText("Focused asset").textContent).toBe("Order Sync");
  });

  it("retries failed reads and displays an empty map only after a successful response", async () => {
    apiMocks.fetchDomainLandscape.mockRejectedValueOnce(new Error("Offline")).mockResolvedValueOnce({
      domains: [{ id: "dom-empty", name: "Empty Domain", parent_id: null }],
      assets: [],
      edges: [],
    });

    render(<DomainLandscape treeSnapshot={sampleTree} {...navigation} />, { wrapper: wrap });

    expect(await screen.findByText("Could not load the domain landscape.")).toBeTruthy();
    expect(screen.queryByText("No visible entities or channels to show.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No visible entities or channels to show.")).toBeTruthy();
  });

  it("renders structure while activity is pending and retries failed activity without hiding the map", async () => {
    apiMocks.fetchDomainLandscape.mockResolvedValue(landscapeFixture);
    let resolvePending!: (val: { assets: [] }) => void;
    apiMocks.fetchDomainLandscapeActivity.mockReturnValueOnce(
      new Promise((resolve) => {
        resolvePending = resolve;
      }),
    );

    const { rerender } = render(
      <DomainLandscape treeSnapshot={sampleTree} {...navigation} />,
      { wrapper: wrap },
    );

    expect(await screen.findByText("Objects 2 · Relations 1")).toBeTruthy();
    expect(screen.getByText("Loading 7d activity…")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "7d Heat" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("radio", { name: "Volume" }) as HTMLInputElement).disabled).toBe(true);

    resolvePending({ assets: [] });
    await screen.findByRole("radio", { name: "7d Heat" });
    expect((screen.getByRole("radio", { name: "7d Heat" }) as HTMLInputElement).disabled).toBe(false);

    apiMocks.fetchDomainLandscapeActivity
      .mockRejectedValueOnce(new Error("Activity timeout"))
      .mockResolvedValueOnce({
        assets: [
          { id: "ent-order", calls_7d: 5, row_estimate: 100, runs_7d: 0, rows_written_7d: 0 },
          { id: "ent-customer", calls_7d: 0, row_estimate: null, runs_7d: 0, rows_written_7d: 0 },
        ],
      });

    rerender(
      <DomainLandscape treeSnapshot={{ ...sampleTree, uncategorized_entity_count: 99 }} {...navigation} />,
    );

    expect(await screen.findByText("7d activity unavailable")).toBeTruthy();
    expect(screen.getByText("Objects 2 · Relations 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    const heatRadio = await screen.findByRole("radio", { name: "7d Heat" });
    await screen.findByText("Objects 2 · Relations 1");
    fireEvent.click(heatRadio);
    expect(await screen.findByText("5 entity calls · 0 channel runs · 1 cold")).toBeTruthy();
  });
});

describe("DomainTreeSelect at depth 12", () => {
  it("renders depth 12, caps indentation, and truncates long path in trigger", async () => {
    const deepTree = makeDeepChain(12);
    const onChange = vi.fn();

    render(
      <DomainTreeSelect
        tree={deepTree}
        value="dom-level-12"
        onChange={onChange}
      />,
      { wrapper: wrap },
    );

    const trigger = screen.getByRole("button", {
      name: /Level 1 Domain.*Level 12 Domain/,
    });
    expect(trigger.textContent).toContain("...");

    fireEvent.click(trigger);

    const deepOption = await screen.findByText("Level 12 Domain");
    expect(deepOption).toBeTruthy();

    const row = deepOption.closest("[data-domain-tree-option]");
    expect(row?.getAttribute("data-indent-px")).toBe(
      String(TREE_INDENT_MAX_LEVEL * TREE_INDENT_STEP_PX),
    );
  });
});
