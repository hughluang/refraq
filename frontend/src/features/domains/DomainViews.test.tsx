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

import { DomainList } from "@/features/domains/DomainList";
import { DomainPanoramaWorkbench } from "@/features/domains/DomainPanoramaWorkbench";
import { DomainRecord } from "@/features/domains/DomainRecord";
import type {
  DomainPanorama,
  DomainTreeNode,
  DomainTreeResponse,
} from "@/features/domains/types";
import en from "@/locales/en-US/common.json";

const pushMock = vi.fn();

const apiMocks = vi.hoisted(() => ({
  fetchDomainTree: vi.fn(),
  fetchDomainPanorama: vi.fn(),
  getDomain: vi.fn(),
  createDomain: vi.fn(),
  patchDomain: vi.fn(),
  deleteDomain: vi.fn(),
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
  useCan: () => ({ data: { can: true } }),
  useNotification: () => ({ open: vi.fn() }),
  CanAccess: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleNavigation: () => ({ push: pushMock, replace: vi.fn() }),
  useConsoleLocation: () => ({
    pathname: "/console/domains",
    search: new URLSearchParams(),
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
    description,
    titleExtra,
    actions,
    children,
  }: {
    title?: ReactNode;
    description?: ReactNode;
    titleExtra?: ReactNode;
    actions?: ReactNode;
    children: ReactNode;
  }) => (
    <div>
      <header>
        <h1>{title}</h1>
        {description ? <p>{description}</p> : null}
        {titleExtra}
        {actions}
      </header>
      <main>{children}</main>
    </div>
  ),
}));

vi.mock("@/features/domains/api", () => apiMocks);

vi.mock("@xyflow/react", () => ({
  ReactFlow: ({
    nodes = [],
    edges = [],
    children,
    nodeTypes,
    onNodeClick,
    onNodeDoubleClick,
    onEdgeClick,
    onPaneClick,
  }: {
    nodes?: Array<{
      id: string;
      type?: string;
      data?: {
        label?: string;
        name?: string;
        dimmedView?: boolean;
        matched?: boolean;
      };
    }>;
    edges?: Array<{ id: string; type?: string; data?: { label?: string | null } }>;
    children?: ReactNode;
    nodeTypes?: Record<string, (props: { id: string; data: never; type?: string }) => ReactNode>;
    onNodeClick?: (event: unknown, node: { id: string; type?: string }) => void;
    onNodeDoubleClick?: (event: unknown, node: { id: string; type?: string }) => void;
    onEdgeClick?: (event: unknown, edge: { id: string }) => void;
    onPaneClick?: () => void;
  }) => (
    <div data-testid="react-flow" onClick={() => onPaneClick?.()}>
      {nodes.map((node) => {
        const NodeView =
          node.type === "region" || node.type === "entity" || node.type === "channel"
            ? nodeTypes?.[node.type]
            : undefined;
        return (
          <div
            key={node.id}
            className="react-flow__node"
            data-id={node.id}
            data-testid={`flow-node-${node.id}`}
            data-node-type={node.type}
            data-dimmed={node.data?.dimmedView ? "true" : undefined}
            data-match={node.data?.matched ? "true" : undefined}
            onClick={(event) => {
              event.stopPropagation();
              onNodeClick?.(event, node);
            }}
            onDoubleClick={(event) => {
              event.stopPropagation();
              onNodeDoubleClick?.(event, node);
            }}
          >
            {NodeView ? <NodeView id={node.id} data={node.data as never} type={node.type} /> : (node.data?.label ?? node.data?.name)}
          </div>
        );
      })}
      {edges
        .filter((edge) => edge.type === "relation")
        .map((edge) => (
          <button
            key={edge.id}
            type="button"
            className="react-flow__edge"
            data-id={edge.id}
            data-testid={`flow-edge-${edge.id}`}
            onClick={(event) => {
              event.stopPropagation();
              onEdgeClick?.(event, edge);
            }}
          >
            {edge.data?.label ?? edge.id}
          </button>
        ))}
      {children}
    </div>
  ),
  Background: () => null,
  BaseEdge: () => null,
  Handle: () => null,
  Controls: () => null,
  MiniMap: () => null,
  NodeToolbar: ({ children, isVisible }: { children?: ReactNode; isVisible?: boolean }) =>
    isVisible ? <div data-testid="node-toolbar">{children}</div> : null,
  EdgeLabelRenderer: ({ children }: { children?: ReactNode }) => <>{children}</>,
  useViewport: () => ({ x: 0, y: 0, zoom: 1 }),
  useStore: (selector: (state: { width: number; height: number; transform: [number, number, number] }) => unknown) =>
    selector({ width: 1200, height: 800, transform: [0, 0, 1] }),
  getBezierPath: () => ["M 0 0 L 10 10", 5, 5],
  MarkerType: { ArrowClosed: "arrowclosed" },
  Position: { Left: "left", Right: "right", Top: "top", Bottom: "bottom" },
  useInternalNode: () => undefined,
}));

vi.mock("elkjs/lib/elk.bundled.js", () => ({
  default: class MockELK {
    async layout(graph: {
      id?: string;
      width?: number;
      height?: number;
      x?: number;
      y?: number;
      children?: Array<{ id: string; width?: number; height?: number; children?: unknown[] }>;
      edges?: Array<{ id: string }>;
    }) {
      const place = (
        node: {
          id?: string;
          width?: number;
          height?: number;
          children?: Array<{ id: string; width?: number; height?: number; children?: unknown[] }>;
          edges?: Array<{ id: string }>;
        },
        index: number,
      ): unknown => ({
        id: node.id,
        x: index * 280,
        y: 0,
        width: node.width ?? 240,
        height: node.height ?? 140,
        children: (node.children ?? []).map((child, childIndex) => place(child, childIndex)),
        edges: (node.edges ?? []).map((edge) => ({
          ...edge,
          container: node.id,
          sections: [
            {
              id: `${edge.id}_s0`,
              startPoint: { x: 10, y: 20 },
              endPoint: { x: 90, y: 20 },
            },
          ],
        })),
      });
      return place(graph, 0);
    }
  },
}));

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
  globalThis.requestAnimationFrame = (cb: FrameRequestCallback) => {
    cb(0);
    return 0;
  };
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
  vi.clearAllMocks();
});

const wrap = ({ children }: { children: ReactNode }) => (
  <MantineProvider env="test">{children}</MantineProvider>
);

const foundationTree: DomainTreeNode = {
  id: "dom-foundation",
  name: "Foundation Data",
  description: "Core enterprise master entities",
  parent_id: null,
  sort_order: 0,
  depth: 1,
  path: [{ id: "dom-foundation", name: "Foundation Data" }],
  direct_entity_count: 1,
  direct_channel_count: 1,
  entity_count: 3,
  channel_count: 2,
  children: [
    {
      id: "dom-org",
      name: "Organization & People",
      description: "Org structure and workforce directory",
      parent_id: "dom-foundation",
      sort_order: 10,
      depth: 2,
      path: [
        { id: "dom-foundation", name: "Foundation Data" },
        { id: "dom-org", name: "Organization & People" },
      ],
      direct_entity_count: 2,
      direct_channel_count: 1,
      entity_count: 2,
      channel_count: 1,
      children: [],
    },
  ],
};

const archivedTree: DomainTreeNode = {
  id: "dom-archived",
  name: "Archived / Deprecated",
  description: "Legacy retired datasets",
  parent_id: null,
  sort_order: 90,
  depth: 1,
  path: [{ id: "dom-archived", name: "Archived / Deprecated" }],
  direct_entity_count: 0,
  direct_channel_count: 0,
  entity_count: 0,
  channel_count: 0,
  children: [],
};

const sampleTreeResponse: DomainTreeResponse = {
  domains: [foundationTree, archivedTree],
  uncategorized_entity_count: 0,
  uncategorized_channel_count: 0,
};

const samplePanorama: DomainPanorama = {
  domain: {
    id: "dom-foundation",
    name: "Foundation Data",
    description: "Core enterprise master entities",
    parent_id: null,
    sort_order: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  path: [{ id: "dom-foundation", name: "Foundation Data" }],
  subdomains: [
    {
      id: "dom-org",
      name: "Organization & People",
      description: "Org structure",
      parent_id: "dom-foundation",
      sort_order: 10,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
    {
      id: "dom-finance",
      name: "Finance & Ledger",
      description: "Accounting entities",
      parent_id: "dom-foundation",
      sort_order: 20,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  entities: [
    {
      id: "ent-org",
      name: "Employee Directory",
      table_name: "hr_employees",
      description: "Active staff",
      domain_id: "dom-org",
      in_domain: true,
      domain: { id: "dom-org", name: "Organization & People" },
      status: "serving",
      publish_status: "published",
      version: 1,
      attribute_count: 8,
    },
    {
      id: "ent-fin",
      name: "Cost Center",
      table_name: "fin_cost_centers",
      description: "Budget units",
      domain_id: "dom-finance",
      in_domain: true,
      domain: { id: "dom-finance", name: "Finance & Ledger" },
      status: "not_serving",
      publish_status: "unpublished",
      version: null,
      attribute_count: 4,
    },
  ],
  channels: [
    {
      id: "ch-hr-sync",
      name: "HR Workday Sync",
      description: "Imports staff records",
      active: true,
      domain_id: "dom-org",
      in_domain: true,
      domain: { id: "dom-org", name: "Organization & People" },
      effective_trigger_type: "schedule",
      published_version_number: 1,
      draft_ahead: false,
      failure_streak: 0,
      persistently_failing: false,
    },
  ],
  edges: [
    {
      channel_id: "ch-hr-sync",
      entity_id: "ent-org",
      role: "write",
    },
  ],
  entity_references: [],
  channel_calls: [],
};

describe("DomainList", () => {
  it("renders ecosystem banner, active territory islands, hides archived behind switch, and filters by search", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTreeResponse);

    render(<DomainList />, { wrapper: wrap });

    expect(
      await screen.findByText("Foundation Data"),
    ).toBeTruthy();
    expect(screen.getByText("Organization & People")).toBeTruthy();

    // 3-stage Ecosystem Schematic Strip
    expect(screen.getByText("Data Channels")).toBeTruthy();
    expect(
      screen.getAllByText("Business Domains").length,
    ).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Data Entities")).toBeTruthy();

    // Archived domain is hidden by default
    expect(screen.queryByText("Archived / Deprecated")).toBeNull();

    // Toggle showArchived switch to reveal archived domain
    const archivedSwitch = screen.getByRole("switch", {
      name: /Show archived/i,
    });
    fireEvent.click(archivedSwitch);
    expect(screen.getByText("Archived / Deprecated")).toBeTruthy();

    // Toggle back off
    fireEvent.click(archivedSwitch);
    expect(screen.queryByText("Archived / Deprecated")).toBeNull();

    // Filter by search
    const searchInput = screen.getByPlaceholderText("Filter domains...");
    fireEvent.change(searchInput, { target: { value: "Organization" } });
    expect(screen.getByText("Foundation Data")).toBeTruthy();
    expect(screen.getByText("Organization & People")).toBeTruthy();

    fireEvent.change(searchInput, { target: { value: "nonexistent-xyz" } });
    expect(screen.getByText("No matching domains")).toBeTruthy();
  });

  it("renders the Uncategorized Triage Dock when uncategorized_entity_count > 0", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue({
      ...sampleTreeResponse,
      uncategorized_entity_count: 5,
      uncategorized_channel_count: 2,
    });

    render(<DomainList />, { wrapper: wrap });

    expect(await screen.findByText("Uncategorized Inbox")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Triage 5 entities" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Triage 2 channels" })).toBeTruthy();
  });
});

describe("DomainPanoramaWorkbench", () => {
  it("shows domain name, entities, channels, subdomain regions, manage menu, and search dimming", async () => {
    apiMocks.fetchDomainPanorama.mockResolvedValue(samplePanorama);

    render(<DomainPanoramaWorkbench domainId="dom-foundation" />, {
      wrapper: wrap,
    });

    expect(
      await screen.findByRole("heading", { name: "Foundation Data" }),
    ).toBeTruthy();
    expect(screen.getByText("Core enterprise master entities")).toBeTruthy();

    expect(await screen.findByText("Employee Directory")).toBeTruthy();
    expect(screen.getByText("Cost Center")).toBeTruthy();
    expect(screen.getByText("HR Workday Sync")).toBeTruthy();
    expect(screen.getByText("Organization & People")).toBeTruthy();
    expect(screen.getByText("Finance & Ledger")).toBeTruthy();

    expect(screen.getByRole("button", { name: "Manage" })).toBeTruthy();
    expect(screen.queryByText("Flow Canvas")).toBeNull();
    expect(screen.queryByRole("switch", { name: "Include subdomains" })).toBeNull();

    const searchInput = screen.getByPlaceholderText(
      "Search entities or channels...",
    );
    fireEvent.change(searchInput, { target: { value: "Employee" } });

    expect(screen.getByTestId("flow-node-ent-org").getAttribute("data-match")).toBe("true");
    expect(screen.getByTestId("flow-node-ent-org").getAttribute("data-dimmed")).toBeNull();
    expect(screen.getByTestId("flow-node-ent-fin").getAttribute("data-dimmed")).toBe("true");
    expect(screen.getByTestId("flow-node-ch-hr-sync").getAttribute("data-dimmed")).toBe("true");
  });

  it("selects a node or edge, opens the record explicitly, and clears on Escape", async () => {
    apiMocks.fetchDomainPanorama.mockResolvedValue(samplePanorama);

    render(<DomainPanoramaWorkbench domainId="dom-foundation" />, {
      wrapper: wrap,
    });

    const entity = await screen.findByTestId("flow-node-ent-org");
    fireEvent.click(entity);

    expect(pushMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("flow-node-ent-fin").getAttribute("data-dimmed")).toBe("true");
    const summary = screen.getByTestId("graph-summary");
    expect(summary.textContent).toContain("Employee Directory");
    expect(summary.textContent).toContain("hr_employees");
    expect(summary.textContent).toContain("Entity");

    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(pushMock).toHaveBeenCalledWith("/console/entities/ent-org");

    pushMock.mockClear();
    fireEvent.keyDown(entity, { key: "Enter" });
    expect(pushMock).toHaveBeenCalledWith("/console/entities/ent-org");

    fireEvent.keyDown(entity, { key: "Escape" });
    expect(screen.queryByTestId("graph-summary")).toBeNull();
    expect(screen.getByTestId("flow-node-ent-fin").getAttribute("data-dimmed")).toBeNull();

    fireEvent.doubleClick(screen.getByTestId("flow-node-ch-hr-sync"));
    expect(pushMock).toHaveBeenCalledWith("/console/channels/ch-hr-sync");

    fireEvent.click(screen.getByTestId("flow-edge-flow:write:ch-hr-sync->ent-org"));
    const edgeSummary = screen.getByTestId("graph-summary");
    expect(edgeSummary.textContent).toContain("Read / Write");
    expect(edgeSummary.textContent).toContain("HR Workday Sync");
    expect(edgeSummary.textContent).toContain("Employee Directory");

    fireEvent.click(screen.getByTestId("react-flow"));
    expect(screen.queryByTestId("graph-summary")).toBeNull();
  });
});

describe("DomainRecord", () => {
  it("renders 2-column Blueprint Studio with live preview updating on name/priority changes and pre-selects child mode", async () => {
    apiMocks.fetchDomainTree.mockResolvedValue(sampleTreeResponse);

    render(
      <DomainRecord mode="create" initialParentId="dom-foundation" />,
      { wrapper: wrap },
    );

    await waitFor(() => {
      expect(apiMocks.fetchDomainTree).toHaveBeenCalled();
    });

    // Live Blueprint Preview header
    expect(screen.getByText("Live Blueprint Preview")).toBeTruthy();

    // Child mode is pre-selected when initialParentId is provided -> depth indicator shows depth 2
    expect(screen.getByText("Hierarchy depth: 2")).toBeTruthy();

    // Change name and verify live preview card & hierarchy tree update
    const nameInput = screen.getByLabelText(/Name/i);
    fireEvent.change(nameInput, { target: { value: "Supply Chain" } });
    expect(screen.getAllByText("Supply Chain").length).toBeGreaterThanOrEqual(2);

    // Change priority to Secondary and verify badge updates in hierarchy preview
    fireEvent.click(screen.getByText("Secondary"));
    expect(screen.getAllByText("Secondary").length).toBeGreaterThanOrEqual(2);
  });
});
