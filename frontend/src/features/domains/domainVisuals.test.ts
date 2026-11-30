import { describe, expect, it } from "vitest";

import {
  ArchiveIcon,
  BriefcaseIcon,
  BuildingIcon,
  CompassIcon,
  FactoryIcon,
  LayersLinkedIcon,
  PackageIcon,
  ShieldCheckIcon,
  ShoppingCartIcon,
  SitemapIcon,
  TopologyIcon,
  TrendingUpIcon,
  UsersGroupIcon,
  WarehouseIcon,
} from "@/components/icons";

import {
  DOMAIN_STARTER_PRESETS,
  filterDomainTree,
  humanizeTechnicalText,
  resolveDomainVisual,
  summarizeEcosystemStats,
} from "./domainVisuals";
import type { DomainTreeNode, DomainTreeResponse } from "./types";

function makeNode(
  overrides: Partial<DomainTreeNode> & Pick<DomainTreeNode, "id" | "name">,
): DomainTreeNode {
  return {
    description: null,
    parent_id: null,
    sort_order: 0,
    depth: 0,
    path: [{ id: overrides.id, name: overrides.name }],
    direct_entity_count: 0,
    direct_channel_count: 0,
    entity_count: 0,
    channel_count: 0,
    children: [],
    ...overrides,
  };
}

describe("resolveDomainVisual", () => {
  it("maps English domain names to distinct archetypes, colors, and icons", () => {
    const archived = resolveDomainVisual({ name: "Legacy Archive" });
    expect(archived.color).toBe("gray");
    expect(archived.Icon).toBe(ArchiveIcon);
    expect(archived.isArchived).toBe(true);

    const people = resolveDomainVisual({ name: "People & HR" });
    expect(people.color).toBe("indigo");
    expect(people.Icon).toBe(UsersGroupIcon);
    expect(people.isArchived).toBe(false);

    const product = resolveDomainVisual({ name: "Product BOM" });
    expect(product.color).toBe("violet");
    expect(product.Icon).toBe(PackageIcon);

    const procurement = resolveDomainVisual({ name: "Supplier Procurement" });
    expect(procurement.color).toBe("orange");
    expect(procurement.Icon).toBe(ShoppingCartIcon);

    const manufacturing = resolveDomainVisual({ name: "Factory MES" });
    expect(manufacturing.color).toBe("yellow");
    expect(manufacturing.Icon).toBe(FactoryIcon);

    const logistics = resolveDomainVisual({ name: "Warehouse WMS" });
    expect(logistics.color).toBe("teal");
    expect(logistics.Icon).toBe(WarehouseIcon);

    const sales = resolveDomainVisual({ name: "Customer Sales" });
    expect(sales.color).toBe("blue");
    expect(sales.Icon).toBe(TrendingUpIcon);

    const quality = resolveDomainVisual({ name: "Quality Assurance" });
    expect(quality.color).toBe("green");
    expect(quality.Icon).toBe(ShieldCheckIcon);

    const supplyChain = resolveDomainVisual({ name: "Supply Chain ISC" });
    expect(supplyChain.color).toBe("cyan");
    expect(supplyChain.Icon).toBe(TopologyIcon);

    const collab = resolveDomainVisual({ name: "Office Collaboration" });
    expect(collab.color).toBe("grape");
    expect(collab.Icon).toBe(BriefcaseIcon);

    const finance = resolveDomainVisual({ name: "Finance Billing" });
    expect(finance.color).toBe("indigo");
    expect(finance.Icon).toBe(BuildingIcon);

    const foundation = resolveDomainVisual({ name: "Foundation Master" });
    expect(foundation.color).toBe("blue");
    expect(foundation.Icon).toBe(LayersLinkedIcon);
  });

  it("maps Chinese domain names via Unicode escapes without literal CJK", () => {
    // "\u5f52\u6863\u57df" = Archived Domain
    expect(resolveDomainVisual({ name: "\u5f52\u6863\u57df" }).isArchived).toBe(true);
    // "\u4eba\u529b\u8d44\u6e90" = Human Resources
    expect(resolveDomainVisual({ name: "\u4eba\u529b\u8d44\u6e90" }).Icon).toBe(UsersGroupIcon);
    // "\u7269\u6599\u7814\u53d1" = Material R&D
    expect(resolveDomainVisual({ name: "\u7269\u6599\u7814\u53d1" }).Icon).toBe(PackageIcon);
    // "\u91c7\u8d2d\u4f9b\u5e94\u5546" = Procurement & Suppliers
    expect(resolveDomainVisual({ name: "\u91c7\u8d2d\u4f9b\u5e94\u5546" }).Icon).toBe(ShoppingCartIcon);
    // "\u751f\u4ea7\u8f66\u95f4" = Production Workshop
    expect(resolveDomainVisual({ name: "\u751f\u4ea7\u8f66\u95f4" }).Icon).toBe(FactoryIcon);
    // "\u4ed3\u50a8\u7269\u6d41" = Warehouse Logistics
    expect(resolveDomainVisual({ name: "\u4ed3\u50a8\u7269\u6d41" }).Icon).toBe(WarehouseIcon);
    // "\u9500\u552e\u8ba2\u5355" = Sales Orders
    expect(resolveDomainVisual({ name: "\u9500\u552e\u8ba2\u5355" }).Icon).toBe(TrendingUpIcon);
    // "\u8d28\u91cf\u68c0\u9a8c" = Quality Inspection
    expect(resolveDomainVisual({ name: "\u8d28\u91cf\u68c0\u9a8c" }).Icon).toBe(ShieldCheckIcon);
    // "\u4f9b\u5e94\u94fe\u96c6\u6210" = Supply Chain Integration
    expect(resolveDomainVisual({ name: "\u4f9b\u5e94\u94fe\u96c6\u6210" }).Icon).toBe(TopologyIcon);
    // "\u534f\u540c\u529e\u516c" = Collaborative Office
    expect(resolveDomainVisual({ name: "\u534f\u540c\u529e\u516c" }).Icon).toBe(BriefcaseIcon);
    // "\u8d22\u52a1\u7ed3\u7b97" = Finance Settlement
    expect(resolveDomainVisual({ name: "\u8d22\u52a1\u7ed3\u7b97" }).Icon).toBe(BuildingIcon);
    // "\u4e3b\u6570\u636e\u5e95\u5ea7" = Master Data Base
    expect(resolveDomainVisual({ name: "\u4e3b\u6570\u636e\u5e95\u5ea7" }).Icon).toBe(LayersLinkedIcon);
  });

  it("inherits color from ancestor pathNames with SitemapIcon and falls back deterministically", () => {
    const child = resolveDomainVisual({
      name: "Tier-2 Hub",
      pathNames: ["Warehouse Logistics", "Tier-2 Hub"],
    });
    expect(child.color).toBe("teal");
    expect(child.cssAccentVar).toBe("var(--mantine-color-teal-6)");
    expect(child.Icon).toBe(SitemapIcon);
    expect(child.isArchived).toBe(false);

    const archivedChild = resolveDomainVisual({
      name: "Old Ledger",
      pathNames: ["Deprecated Zone", "Old Ledger"],
    });
    expect(archivedChild.isArchived).toBe(true);
    expect(archivedChild.color).toBe("gray");

    const generalA = resolveDomainVisual({ name: "Alpha Zone" });
    const generalB = resolveDomainVisual({ name: "Alpha Zone" });
    expect(generalA.Icon).toBe(CompassIcon);
    expect(generalA.color).toBe(generalB.color);
  });
});

describe("summarizeEcosystemStats", () => {
  it("separates active vs archived roots and sums counts accurately", () => {
    const tree: DomainTreeResponse = {
      domains: [
        makeNode({
          id: "d1",
          name: "Sales & Orders",
          entity_count: 5,
          channel_count: 3,
          children: [
            makeNode({
              id: "d1-1",
              name: "Regional Quotes",
              parent_id: "d1",
              depth: 1,
              entity_count: 2,
              channel_count: 1,
            }),
          ],
        }),
        makeNode({
          id: "d2",
          name: "Legacy Archive",
          entity_count: 1,
          channel_count: 0,
        }),
      ],
      uncategorized_entity_count: 4,
      uncategorized_channel_count: 2,
    };

    const stats = summarizeEcosystemStats(tree);
    expect(stats.totalDomains).toBe(3);
    expect(stats.activeRoots.map((n) => n.id)).toEqual(["d1"]);
    expect(stats.archivedRoots.map((n) => n.id)).toEqual(["d2"]);
    expect(stats.uncategorizedEntities).toBe(4);
    expect(stats.uncategorizedChannels).toBe(2);
    expect(stats.totalEntities).toBe(10);
    expect(stats.totalChannels).toBe(5);
    expect(stats.maxRootVolume).toBe(8);
  });
});

describe("filterDomainTree", () => {
  it("keeps full subtree when parent matches and prunes non-matching siblings when leaf matches", () => {
    const tree: DomainTreeNode[] = [
      makeNode({
        id: "mfg",
        name: "Manufacturing",
        children: [
          makeNode({ id: "line-a", name: "Line A", parent_id: "mfg", depth: 1 }),
          makeNode({ id: "line-b", name: "Line B", parent_id: "mfg", depth: 1 }),
        ],
      }),
      makeNode({
        id: "sales",
        name: "Sales",
        children: [
          makeNode({ id: "crm", name: "CRM Sync", parent_id: "sales", depth: 1 }),
        ],
      }),
    ];

    const parentMatch = filterDomainTree(tree, "manufacturing");
    expect(parentMatch).toHaveLength(1);
    expect(parentMatch[0]?.children).toHaveLength(2);

    const leafMatch = filterDomainTree(tree, "line b");
    expect(leafMatch).toHaveLength(1);
    expect(leafMatch[0]?.id).toBe("mfg");
    expect(leafMatch[0]?.children.map((c) => c.id)).toEqual(["line-b"]);
  });
});

describe("humanizeTechnicalText and DOMAIN_STARTER_PRESETS", () => {
  it("extracts the first sentence as the summary", () => {
    expect(
      humanizeTechnicalText(
        "Master customer records. Synced via SELECT * FROM crm_users every 5 minutes.",
      ),
    ).toBe("Master customer records");
    expect(humanizeTechnicalText("Core order lifecycle data")).toBe(
      "Core order lifecycle data",
    );
  });

  it("provides 6 starter presets", () => {
    expect(DOMAIN_STARTER_PRESETS).toHaveLength(6);
  });
});
