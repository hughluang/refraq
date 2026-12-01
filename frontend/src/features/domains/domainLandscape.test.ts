import { describe, expect, it } from "vitest";

import {
  computeLandscapeLayout,
  computeStarScale,
  rollUpCouplings,
  STAR_SCALE_THRESHOLD,
} from "./domainLandscape";
import type { DomainCoupling, DomainTreeNode } from "./types";

function makeNode(
  id: string,
  name: string,
  directEntities: number,
  directChannels: number,
  children: DomainTreeNode[] = [],
  depth = 1,
): DomainTreeNode {
  const entity_count =
    directEntities + children.reduce((acc, c) => acc + c.entity_count, 0);
  const channel_count =
    directChannels + children.reduce((acc, c) => acc + c.channel_count, 0);
  return {
    id,
    name,
    description: null,
    parent_id: null,
    sort_order: 0,
    depth,
    path: [{ id, name }],
    direct_entity_count: directEntities,
    direct_channel_count: directChannels,
    entity_count,
    channel_count,
    children,
  };
}

describe("domainLandscape", () => {
  it("produces deterministic packing, stars, and arcs for the same input", () => {
    const tree: DomainTreeNode[] = [
      makeNode("dom-a", "Commerce", 10, 4, [
        makeNode("dom-a-1", "Orders", 12, 6, [], 2),
      ]),
      makeNode("dom-b", "Finance", 18, 8),
      makeNode("dom-c", "Logistics", 6, 3),
    ];
    const couplings: DomainCoupling[] = [
      {
        source_domain_id: "dom-a-1",
        target_domain_id: "dom-b",
        entity_reference_count: 3,
        channel_read_count: 2,
        channel_write_count: 1,
        channel_call_count: 0,
      },
    ];

    const first = computeLandscapeLayout({
      tree,
      couplings,
      uncategorizedEntityCount: 5,
      uncategorizedChannelCount: 2,
      width: 1000,
      height: 600,
    });
    const second = computeLandscapeLayout({
      tree,
      couplings,
      uncategorizedEntityCount: 5,
      uncategorizedChannelCount: 2,
      width: 1000,
      height: 600,
    });

    expect(first).toEqual(second);
    expect(first.nebulae).toHaveLength(3);
    expect(first.allClusters).toHaveLength(4);
    expect(first.uncategorized).not.toBeNull();
    expect(first.arcs).toHaveLength(1);
  });

  it("scales stars above 3000 assets", () => {
    expect(computeStarScale(3000)).toBe(1);
    expect(computeStarScale(STAR_SCALE_THRESHOLD + 1)).toBe(2);
    expect(computeStarScale(5000)).toBe(2);

    const tree: DomainTreeNode[] = [
      makeNode("dom-big-1", "Core", 2200, 800),
      makeNode("dom-big-2", "Analytics", 1500, 500),
    ];

    const layout = computeLandscapeLayout({
      tree,
      couplings: [],
      uncategorizedEntityCount: 0,
      uncategorizedChannelCount: 0,
      width: 1200,
      height: 700,
    });

    expect(layout.totalAssets).toBe(5000);
    expect(layout.assetsPerStar).toBe(2);
    expect(layout.stars.length).toBeLessThanOrEqual(3000);
    expect(layout.stars.length).toBe(2500);
  });

  it("rolls couplings up to top-level domains and drops pairs inside the same top-level domain", () => {
    const tree: DomainTreeNode[] = [
      makeNode("dom-a", "Commerce", 5, 2, [
        makeNode("dom-a-1", "Orders", 4, 1, [], 2),
        makeNode("dom-a-2", "Cart", 3, 1, [], 2),
      ]),
      makeNode("dom-b", "Finance", 6, 3, [
        makeNode("dom-b-1", "Ledger", 4, 2, [], 2),
      ]),
    ];

    const couplings: DomainCoupling[] = [
      // Inside Commerce: must be dropped
      {
        source_domain_id: "dom-a-1",
        target_domain_id: "dom-a-2",
        entity_reference_count: 5,
        channel_read_count: 2,
        channel_write_count: 1,
        channel_call_count: 1,
      },
      // Commerce -> Finance (via subdomains): must roll up
      {
        source_domain_id: "dom-a-1",
        target_domain_id: "dom-b-1",
        entity_reference_count: 2,
        channel_read_count: 1,
        channel_write_count: 3,
        channel_call_count: 0,
      },
      {
        source_domain_id: "dom-a-2",
        target_domain_id: "dom-b",
        entity_reference_count: 1,
        channel_read_count: 0,
        channel_write_count: 2,
        channel_call_count: 1,
      },
    ];

    const rolled = rollUpCouplings(couplings, tree);
    expect(rolled).toEqual([
      {
        sourceDomainId: "dom-a",
        targetDomainId: "dom-b",
        entityReferenceCount: 3,
        channelReadCount: 1,
        channelWriteCount: 5,
        channelCallCount: 1,
        totalCount: 10,
      },
    ]);
  });

  it("renders uncategorized cloud when tree is empty", () => {
    const layout = computeLandscapeLayout({
      tree: [],
      couplings: [],
      uncategorizedEntityCount: 12,
      uncategorizedChannelCount: 6,
      width: 900,
      height: 500,
    });

    expect(layout.nebulae).toHaveLength(0);
    expect(layout.uncategorized).not.toBeNull();
    expect(layout.stars).toHaveLength(18);
    expect(layout.stars.every((s) => s.uncategorized)).toBe(true);
  });

  it("spreads high-volume domains substantially wider than low-volume domains", () => {
    const tree: DomainTreeNode[] = [
      makeNode("dom-large", "Core Platform", 200, 100),
      makeNode("dom-small", "Sandbox", 8, 4),
    ];

    const layout = computeLandscapeLayout({
      tree,
      couplings: [],
      uncategorizedEntityCount: 0,
      uncategorizedChannelCount: 0,
      width: 1200,
      height: 700,
    });

    const large = layout.nebulae.find((n) => n.id === "dom-large")!;
    const small = layout.nebulae.find((n) => n.id === "dom-small")!;
    expect(large.r).toBeGreaterThan(small.r * 2.5);
  });
});
