// @vitest-environment jsdom

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ATLAS_HEIGHT, ATLAS_WIDTH, layoutAtlas } from "./atlasLayout";
import { LandscapeMap } from "./LandscapeMap";
import type { LandscapeCopy, LandscapeData } from "./types";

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
  uncategorized: "Uncategorized",
  loading: "Arranging",
  loadError: "Failed",
  retry: "Retry",
  crossDomainOnly: "Cross-domain only",
  crossDomainRelation: "Cross-domain relation",
  crossDomainBridgeUnit: "cross-domain",
  mapHint: "Click to inspect",
  layerLabel: "Level {{depth}} domain",
  openDomain: "Business domain",
  openAsset: "Open details",
  previousNode: "Back to previous node",
  closeInspector: "Close inspector",
  relationSummary: "{{total}} relations",
  crossRelationSummary: "{{total}} relations · {{cross}} cross-domain",
};

const sampleData: LandscapeData = {
  domains: [
    { id: "dom-sales", name: "Sales", parentId: null },
    { id: "dom-ops", name: "Ops", parentId: null },
  ],
  assets: [
    { id: "ent-order", name: "Order", description: "Customer order", kind: "entity", domainId: "dom-sales" },
    { id: "ch-sync", name: "Order Sync", description: null, kind: "channel", domainId: "dom-ops" },
    { id: "ent-invoice", name: "Invoice", description: null, kind: "entity", domainId: "dom-sales" },
  ],
  edges: [
    { id: '["ent-order","reference","ent-invoice"]', source: "ent-order", target: "ent-invoice", kind: "reference" },
    { id: '["ch-sync","write","ent-order"]', source: "ch-sync", target: "ent-order", kind: "write" },
  ],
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
          {...sampleData}
          copy={copy}
          crossOnly={false}
          focusRevision={0}
          selectedId={null}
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

    // Click root domain title in overlay to open domain
    fireEvent.click(container.querySelector("[data-domain-label='dom-sales']")!);
    expect(onOpenDomain).toHaveBeenCalledWith("dom-sales");

    // Click Order asset node on canvas
    const orderPt = expectedLayout.points.get("ent-order")!;
    fireEvent.click(canvas, { clientX: orderPt.x, clientY: orderPt.y });
    expect(onSelect).toHaveBeenCalledWith("ent-order");

    // Re-render with selectedId = "ent-order"
    rerender(
      wrap(
        <LandscapeMap
          {...sampleData}
          copy={copy}
          crossOnly={false}
          focusRevision={1}
          selectedId="ent-order"
          onSelect={onSelect}
          onOpenDomain={onOpenDomain}
          onOpenUncategorized={onOpenUncategorized}
        />,
      ),
    );

    const inspector = screen.getByRole("complementary", { name: "Order" });
    expect(within(inspector).getByText("Customer order")).toBeTruthy();
    expect(within(inspector).getByRole("link", { name: /Open details/ }).getAttribute("href")).toBe("/console/entities/ent-order");

    // Highlighted neighborhood names are shown in the overlay and clickable
    const syncLabel = container.querySelector("text[data-asset-id='ch-sync']");
    expect(syncLabel?.textContent).toBe("Order Sync");
    expect(container.querySelector("text[data-asset-id='ent-invoice']")?.textContent).toBe("Invoice");
    fireEvent.click(syncLabel!);
    expect(onSelect).toHaveBeenCalledWith("ch-sync");

    // Re-render with navigated node and verify back trail button works
    rerender(
      wrap(
        <LandscapeMap
          {...sampleData}
          copy={copy}
          crossOnly={false}
          focusRevision={2}
          selectedId="ch-sync"
          onSelect={onSelect}
          onOpenDomain={onOpenDomain}
          onOpenUncategorized={onOpenUncategorized}
        />,
      ),
    );
    const nextInspector = screen.getByRole("complementary", { name: "Order Sync" });
    fireEvent.click(within(nextInspector).getByRole("button", { name: "Back to previous node" }));
    expect(onSelect).toHaveBeenLastCalledWith("ent-order");
  });

  it("ignores pointer picks for assets filtered out by crossOnly", () => {
    const onSelect = vi.fn();
    const expectedLayout = layoutAtlas(sampleData.domains, sampleData.assets, sampleData.edges);

    const { container } = render(
      wrap(
        <LandscapeMap
          {...sampleData}
          copy={copy}
          crossOnly={true}
          focusRevision={0}
          selectedId={null}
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
