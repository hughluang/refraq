// @vitest-environment jsdom

import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { layoutAtlas } from "./atlasLayout";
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

describe("LandscapeMap SVG Atlas", () => {
  it("renders domain contours, asset glyphs, bridge callout, and supports in-place perspective + trail navigation", () => {
    const onSelect = vi.fn();
    const onOpenDomain = vi.fn();
    const onOpenUncategorized = vi.fn();

    const { rerender } = render(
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

    const svg = screen.getByRole("img", { name: "Domain landscape" });
    expect(svg.querySelectorAll(".atlas-domains path").length).toBe(2);
    expect(svg.querySelectorAll("[data-asset-id='ent-order']").length).toBeGreaterThanOrEqual(1);
    expect(svg.querySelectorAll(".atlas-curves polygon").length).toBe(0);
    expect(svg.querySelector("text[data-asset-id='ent-invoice']")).toBeNull();

    fireEvent.pointerEnter(svg.querySelector("g[data-asset-id='ent-invoice']")!);
    expect(svg.querySelector("text[data-asset-id='ent-invoice']")?.textContent).toBe("Invoice");

    fireEvent.pointerLeave(svg.querySelector("g[data-asset-id='ent-invoice']")!);
    expect(svg.querySelector("text[data-asset-id='ent-invoice']")).toBeNull();

    // Click root domain title to open domain
    fireEvent.click(svg.querySelector("[data-domain-label='dom-sales']")!);
    expect(onOpenDomain).toHaveBeenCalledWith("dom-sales");

    // Click an asset node
    fireEvent.click(svg.querySelector("g[data-asset-id='ent-order']")!);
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
    expect(within(inspector).queryByRole("button", { name: "All" })).toBeNull();

    // Highlighted neighborhood names are shown directly on the map and clickable
    const syncLabel = svg.querySelector("text[data-asset-id='ch-sync']");
    expect(syncLabel?.textContent).toBe("Order Sync");
    expect(svg.querySelector("text[data-asset-id='ent-invoice']")?.textContent).toBe("Invoice");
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

  it("renders relation curves without click targets and hides assets outside the cross-domain filter", () => {
    render(
      wrap(
        <LandscapeMap
          {...sampleData}
          copy={copy}
          crossOnly={true}
          focusRevision={0}
          selectedId={null}
          onSelect={vi.fn()}
          onOpenDomain={vi.fn()}
          onOpenUncategorized={vi.fn()}
        />,
      ),
    );

    const svg = screen.getByRole("img", { name: "Domain landscape" });
    const invoiceNode = svg.querySelector("g[data-asset-id='ent-invoice']");
    expect(invoiceNode?.className.baseVal).toContain("outOfView");
    expect(svg.querySelectorAll(".atlas-curves path").length).toBeGreaterThan(0);
    expect(svg.querySelector("[class*='edgeHit']")).toBeNull();
    expect(svg.querySelector(".atlas-curves [role='button']")).toBeNull();
  });
});
