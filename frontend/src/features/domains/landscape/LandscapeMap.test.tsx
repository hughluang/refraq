// @vitest-environment jsdom

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ATLAS_HEIGHT, ATLAS_WIDTH, layoutAtlas } from "./atlasLayout";
import { buildEdgeCurveData, LandscapeMap } from "./LandscapeMap";
import { relationLanes } from "./relationLanes";
import type { LandscapeCopy, LandscapeData, LandscapeSelection } from "./types";

vi.mock("./useLandscapeLayout", () => ({
  useLandscapeLayout: (data: LandscapeData) => ({
    layout: layoutAtlas(data.domains, data.assets, data.edges),
    retry: vi.fn(),
  }),
}));

vi.mock("@/components/navigation/ConsoleLink", () => ({
  ConsoleLink: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>{children}</a>
  ),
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

  // Provide deterministic 1:1 atlas stage bounds in jsdom for spatial picking
  Element.prototype.getBoundingClientRect = function () {
    return {
      left: 0,
      top: 0,
      width: ATLAS_WIDTH,
      height: ATLAS_HEIGHT,
      right: ATLAS_WIDTH,
      bottom: ATLAS_HEIGHT,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    } as DOMRect;
  };
});

const copy: LandscapeCopy = {
  graphTitle: "Domain landscape",
  zoomIn: "Zoom in",
  zoomOut: "Zoom out",
  fitView: "Fit view",
  controls: "Graph controls",
  kind: { entity: "Business Entity", channel: "Data Channel" },
  status: {
    serving: "Serving",
    not_serving: "Not serving",
    active: "Active",
    inactive: "Inactive",
    draft: "Draft",
  },
  uncategorized: "Uncategorized",
  loading: "Arranging",
  loadError: "Failed",
  retry: "Retry",
  lensLabel: "Landscape lens",
  lens: { lineage: "Lineage", heat: "7d Heat", volume: "Volume" },
  filterLabel: "Show",
  filter: {
    all: "All relations",
    write: "Writes",
    read: "Reads",
    reference: "References",
    call: "Calls",
    hot: "Hot assets",
    cold: "Cold assets",
    isolated: "Isolated assets",
    unready: "Not ready",
  },
  legendHot: "Hot",
  legendCold: "Cold",
  legendIntra: "In domain",
  legendCross: "Cross domain",
  mapHint: "Click to inspect",
  layerLabel: "Level {{depth}} domain",
  openDomain: "Business domain",
  openAsset: "Open details",
  previousNode: "Back to previous node",
  closeInspector: "Close inspector",
  relationSummary: "{{total}} relations",
  calls7d: "Calls, 7d",
  rowEstimate: "Estimated rows",
  noRowEstimate: "No snapshot",
  runs7d: "Runs, 7d",
  rowsWritten7d: "Rows written, 7d",
};

const sampleData: LandscapeData = {
  domains: [
    { id: "dom-sales", name: "Sales", parentId: null },
    { id: "dom-ops", name: "Ops", parentId: null },
  ],
  assets: [
    { id: "ent-order", name: "Order", description: "Customer order", kind: "entity", domainId: "dom-sales", status: "serving", calls7d: 4, rowEstimate: 120, runs7d: 0, rowsWritten7d: 0 },
    { id: "ch-sync", name: "Order Sync", description: null, kind: "channel", domainId: "dom-ops", status: "active", calls7d: 0, rowEstimate: null, runs7d: 3, rowsWritten7d: 40 },
    { id: "ent-invoice", name: "Invoice", description: null, kind: "entity", domainId: "dom-sales", status: "not_serving", calls7d: 0, rowEstimate: null, runs7d: 0, rowsWritten7d: 0 },
  ],
  edges: [
    { id: '["ent-order","reference","ent-invoice"]', source: "ent-order", target: "ent-invoice", kind: "reference", attributes: ["InvoiceId"] },
    { id: '["ch-sync","write","ent-order"]', source: "ch-sync", target: "ent-order", kind: "write", attributes: [] },
  ],
};

const mapProps = {
  ...sampleData,
  layoutAssets: sampleData.assets,
  activityPending: false,
  gpuMessage: "GPU unavailable",
  renderAction: () => null,
};

function wrap(ui: ReactNode) {
  return <MantineProvider>{ui}</MantineProvider>;
}

afterEach(() => {
  cleanup();
});

describe("LandscapeMap GPU Atlas", () => {
  it("renders canvas + overlay, picks nodes via spatial index, and supports trail navigation", () => {
    const onSelect = vi.fn();
    const onOpenDomain = vi.fn();
    const onOpenUncategorized = vi.fn();
    const expectedLayout = layoutAtlas(sampleData.domains, sampleData.assets, sampleData.edges);

    const { container, rerender } = render(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={0}
          selection={null}
          onSelect={onSelect}
          onOpenDomain={onOpenDomain}
          onOpenUncategorized={onOpenUncategorized}
        />,
      ),
    );

    const canvas = screen.getByRole("img", { name: "Domain landscape" });
    expect(canvas.tagName).toBe("CANVAS");
    expect(container.querySelector("[data-landscape-map]")?.getAttribute("data-gpu")).toBe("no");
    expect(container.querySelector("text[data-asset-id='ent-invoice']")).toBeNull();

    // Hover Invoice on canvas via spatial picking
    const invoicePt = expectedLayout.points.get("ent-invoice")!;
    fireEvent.pointerMove(canvas, { clientX: invoicePt.x, clientY: invoicePt.y });
    expect(container.querySelector("text[data-asset-id='ent-invoice']")?.textContent).toBe("Invoice");

    // Leave stage clears hover label
    fireEvent.pointerLeave(canvas.parentElement!);
    expect(container.querySelector("text[data-asset-id='ent-invoice']")).toBeNull();

    // Clicking root domain title in overlay opens the matching domain
    fireEvent.click(container.querySelector("[data-domain-label='dom-sales']")!);
    expect(onOpenDomain).toHaveBeenCalledWith("dom-sales");

    // Click Order asset node on canvas
    const orderPt = expectedLayout.points.get("ent-order")!;
    fireEvent.click(canvas, { clientX: orderPt.x, clientY: orderPt.y });
    expect(onSelect).toHaveBeenCalledWith({ kind: "asset", id: "ent-order" });

    const orderSelection: LandscapeSelection = { kind: "asset", id: "ent-order" };
    rerender(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={1}
          selection={orderSelection}
          onSelect={onSelect}
          onOpenDomain={onOpenDomain}
          onOpenUncategorized={onOpenUncategorized}
        />,
      ),
    );

    const inspector = screen.getByRole("complementary", { name: "Order" });
    expect(within(inspector).getByText("Customer order")).toBeTruthy();
    expect(within(inspector).getByText("Calls, 7d").parentElement?.textContent).toContain("4");
    expect(within(inspector).queryByText(/InvoiceId/)).toBeNull();
    expect(inspector.querySelectorAll("section")).toHaveLength(0);
    expect(within(inspector).getByRole("link", { name: /Open details/ }).getAttribute("href")).toBe("/console/entities/ent-order");

    // Highlighted neighborhood names are shown in the overlay and clickable
    const syncLabel = container.querySelector("text[data-asset-id='ch-sync']");
    expect(syncLabel?.textContent).toBe("Order Sync");
    expect(container.querySelector("text[data-asset-id='ent-invoice']")?.textContent).toBe("Invoice");
    fireEvent.click(syncLabel!);
    expect(onSelect).toHaveBeenCalledWith({ kind: "asset", id: "ch-sync" });

    rerender(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={2}
          selection={{ kind: "asset", id: "ch-sync" }}
          onSelect={onSelect}
          onOpenDomain={onOpenDomain}
          onOpenUncategorized={onOpenUncategorized}
        />,
      ),
    );
    const nextInspector = screen.getByRole("complementary", { name: "Order Sync" });
    fireEvent.click(within(nextInspector).getByRole("button", { name: "Back to previous node" }));
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "asset", id: "ent-order" });
  });

  it("shows heat and cold in the heat lens", () => {
    const onSelect = vi.fn();
    const { rerender } = render(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={0}
          selection={null}
          onSelect={onSelect}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );

    expect(screen.queryByText("Hot")).toBeNull();

    rerender(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="heat"
          relationFilter="all"
          focusRevision={0}
          selection={null}
          onSelect={onSelect}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );
    expect(screen.getByText("Hot")).toBeTruthy();
    expect(screen.getByText("Cold")).toBeTruthy();
  });

  it("does not inspect a relation curve on hover or click", () => {
    const onSelect = vi.fn();
    const expectedLayout = layoutAtlas(sampleData.domains, sampleData.assets, sampleData.edges);
    const { container } = render(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={0}
          selection={null}
          onSelect={onSelect}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );

    const canvas = screen.getByRole("img", { name: "Domain landscape" });
    const edge = sampleData.edges[1];
    const from = expectedLayout.points.get(edge.source)!;
    const to = expectedLayout.points.get(edge.target)!;
    const glyph = expectedLayout.glyphs.get(edge.target)!;
    const curve = buildEdgeCurveData(from, to, edge, relationLanes(sampleData.edges).get(edge)!, glyph.symbolRadius);
    const nodeHitRadius = (id: string) => Math.max(9, (expectedLayout.glyphs.get(id)?.symbolRadius ?? 6) + 4);
    let hit: { x: number; y: number } | null = null;
    for (let i = 1; i <= 16 && !hit; i++) {
      const t = i / 17;
      const u = 1 - t;
      const x = u * u * u * curve.p0.x + 3 * u * u * t * curve.c1.x + 3 * u * t * t * curve.c2.x + t * t * t * curve.p3.x;
      const y = u * u * u * curve.p0.y + 3 * u * u * t * curve.c1.y + 3 * u * t * t * curve.c2.y + t * t * t * curve.p3.y;
      const onNode = [...expectedLayout.points.entries()].some(
        ([id, point]) => Math.hypot(point.x - x, point.y - y) <= nodeHitRadius(id),
      );
      if (!onNode) hit = { x, y };
    }
    expect(hit).not.toBeNull();

    fireEvent.pointerMove(canvas, { clientX: hit!.x, clientY: hit!.y });
    expect(container.querySelector("[role='tooltip']")).toBeNull();
    fireEvent.click(canvas, { clientX: hit!.x, clientY: hit!.y });
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("draws in-domain and cross-domain relations as separate solid legend marks", () => {
    render(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="all"
          focusRevision={0}
          selection={null}
          onSelect={vi.fn()}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );

    const legend = screen.getByRole("group", { name: "Graph controls" });
    expect(within(legend).getByText("In domain")).toBeTruthy();
    expect(within(legend).getByText("Cross domain")).toBeTruthy();
    expect(within(legend).queryByText("Write")).toBeNull();
    const relationMarks = [...legend.querySelectorAll("svg")].filter(
      svg => svg.getAttribute("viewBox") === "0 0 20 10",
    );
    expect(relationMarks).toHaveLength(2);
    for (const mark of relationMarks) {
      expect(mark.querySelector("path")?.getAttribute("stroke-dasharray")).toBeNull();
    }
    expect(relationMarks[1]?.querySelector("path")?.getAttribute("stroke-width")).toBe("1.5");
    expect(relationMarks[1]?.querySelector("path")?.getAttribute("stroke")).toBe("#868e96");
  });

  it("ignores pointer picks for assets filtered out by relation kind", () => {
    const onSelect = vi.fn();
    const expectedLayout = layoutAtlas(sampleData.domains, sampleData.assets, sampleData.edges);

    const { container } = render(
      wrap(
        <LandscapeMap
          {...mapProps}
          copy={copy}
          lens="lineage"
          relationFilter="write"
          focusRevision={0}
          selection={null}
          onSelect={onSelect}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );

    const canvas = screen.getByRole("img", { name: "Domain landscape" });
    const invoicePt = expectedLayout.points.get("ent-invoice")!;
    fireEvent.pointerMove(canvas, { clientX: invoicePt.x, clientY: invoicePt.y });
    expect(container.querySelector("text[data-asset-id='ent-invoice']")).toBeNull();

    fireEvent.click(canvas, { clientX: invoicePt.x, clientY: invoicePt.y });
    expect(onSelect).not.toHaveBeenCalled();
  });
});
