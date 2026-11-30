import { describe, expect, it } from "vitest";

import { buildDomainGraph, nodeMatchesQuery } from "./domainGraph";
import type { DomainPanorama } from "./types";

const baseDomain = {
  id: "dom-root",
  name: "Supply Chain",
  description: "Root domain",
  parent_id: null,
  sort_order: 0,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

function makePanorama(overrides?: Partial<DomainPanorama>): DomainPanorama {
  return {
    domain: baseDomain,
    path: [{ id: "dom-root", name: "Supply Chain" }],
    subdomains: [
      { ...baseDomain, id: "dom-sub", name: "Logistics", parent_id: "dom-root", sort_order: 1 },
      { ...baseDomain, id: "dom-grand", name: "Warehousing", parent_id: "dom-sub", sort_order: 0 },
      { ...baseDomain, id: "dom-too-deep", name: "Bins", parent_id: "dom-grand", sort_order: 3 },
    ],
    entities: [
      {
        id: "e-root",
        name: "Order",
        table_name: "sales_orders",
        description: "Customer purchase orders",
        domain_id: "dom-root",
        in_domain: true,
        domain: { id: "dom-root", name: "Supply Chain" },
        status: "serving",
        publish_status: "published",
        version: 1,
        attribute_count: 5,
      },
      {
        id: "e-sub",
        name: "Shipment",
        table_name: "wms_shipments",
        description: "Outbound freight",
        domain_id: "dom-grand",
        in_domain: true,
        domain: { id: "dom-grand", name: "Warehousing" },
        status: "not_serving",
        publish_status: "unpublished",
        version: null,
        attribute_count: 3,
      },
      {
        id: "e-out",
        name: "Customer",
        table_name: "crm_customers",
        description: "External party",
        domain_id: "dom-crm",
        in_domain: false,
        domain: { id: "dom-crm", name: "CRM" },
        status: "deprecated",
        publish_status: "published",
        version: 2,
        attribute_count: 4,
      },
    ],
    channels: [
      {
        id: "c-in",
        name: "ERP Sync",
        description: "Syncs orders",
        active: true,
        domain_id: "dom-sub",
        in_domain: true,
        domain: { id: "dom-sub", name: "Logistics" },
        effective_trigger_type: "cron",
        published_version_number: 1,
        draft_ahead: false,
        failure_streak: 0,
        persistently_failing: false,
      },
      {
        id: "c-out",
        name: "Billing Webhook",
        description: "Reads orders",
        active: false,
        domain_id: null,
        in_domain: false,
        domain: null,
        effective_trigger_type: "webhook",
        published_version_number: 1,
        draft_ahead: false,
        failure_streak: 3,
        persistently_failing: true,
      },
    ],
    edges: [
      { channel_id: "c-in", entity_id: "e-root", role: "write" },
      { channel_id: "c-in", entity_id: "e-root", role: "read" },
      { channel_id: "c-out", entity_id: "e-root", role: "read" },
    ],
    entity_references: [
      {
        entity_id: "e-sub",
        attribute_name: "order_id",
        attribute_display_name: "Order",
        target_entity_id: "e-root",
      },
      {
        entity_id: "e-sub",
        attribute_name: "backup_order_id",
        attribute_display_name: null,
        target_entity_id: "e-root",
      },
      {
        entity_id: "e-root",
        attribute_name: "parent_order_id",
        attribute_display_name: "Parent Order",
        target_entity_id: "e-root",
      },
    ],
    channel_calls: [
      { channel_id: "c-in", target_channel_id: "c-out" },
    ],
    ...overrides,
  };
}

describe("buildDomainGraph", () => {
  it("nests direct subdomains and grandchildren up to two levels via parent_id", () => {
    const graph = buildDomainGraph(makePanorama());
    expect(graph.regions).toEqual([
      { id: "dom-sub", name: "Logistics", parentId: null },
      { id: "dom-grand", name: "Warehousing", parentId: "dom-sub" },
    ]);
  });

  it("places root and outside nodes at root and subdomain nodes in their region", () => {
    const graph = buildDomainGraph(makePanorama());
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));

    expect(byId.get("e-root")?.parentId).toBeNull();
    expect(byId.get("e-root")?.inDomain).toBe(true);
    expect(byId.get("e-root")?.dimmed).toBe(false);

    expect(byId.get("e-sub")?.parentId).toBe("dom-grand");
    expect(byId.get("e-sub")?.dimmed).toBe(true);

    expect(byId.get("e-out")?.parentId).toBeNull();
    expect(byId.get("e-out")?.inDomain).toBe(false);
    expect(byId.get("e-out")?.domainName).toBe("CRM");
    expect(byId.get("e-out")?.dimmed).toBe(true);

    expect(byId.get("c-in")?.parentId).toBe("dom-sub");
    expect(byId.get("c-out")?.parentId).toBeNull();
    expect(byId.get("c-out")?.inDomain).toBe(false);
    expect(byId.get("c-out")?.domainName).toBeNull();
    expect(byId.get("c-out")?.failing).toBe(true);
    expect(byId.get("c-out")?.dimmed).toBe(true);
  });

  it("aggregates entity references, keeps self-references, adds channel calls, and orients flow edges", () => {
    const graph = buildDomainGraph(makePanorama());

    const refSubToRoot = graph.edges.find(
      (e) => e.kind === "reference" && e.source === "e-sub" && e.target === "e-root",
    );
    expect(refSubToRoot?.attributes).toEqual(["Order", "backup_order_id"]);

    const selfRef = graph.edges.find(
      (e) => e.kind === "reference" && e.source === "e-root" && e.target === "e-root",
    );
    expect(selfRef?.attributes).toEqual(["Parent Order"]);

    const callEdge = graph.edges.find(
      (e) => e.kind === "reference" && e.source === "c-in" && e.target === "c-out",
    );
    expect(callEdge).toBeDefined();

    const flowEdges = graph.edges.filter((e) => e.kind === "flow");
    expect(flowEdges).toEqual([
      { id: "flow:write:c-in->e-root", kind: "flow", source: "c-in", target: "e-root", attributes: [] },
      { id: "flow:read:e-root->c-in", kind: "flow", source: "e-root", target: "c-in", attributes: [] },
      { id: "flow:read:e-root->c-out", kind: "flow", source: "e-root", target: "c-out", attributes: [] },
    ]);
  });

  it("builds undirected one-hop neighbor index across all edge kinds", () => {
    const graph = buildDomainGraph(makePanorama());
    expect(Array.from(graph.neighbors.get("e-root") ?? []).sort()).toEqual([
      "c-in",
      "c-out",
      "e-root",
      "e-sub",
    ]);
    expect(Array.from(graph.neighbors.get("c-in") ?? []).sort()).toEqual([
      "c-out",
      "e-root",
    ]);
  });

  it("matches search on entity name, table_name, description, and channel name case-insensitively", () => {
    const graph = buildDomainGraph(makePanorama());
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));

    expect(nodeMatchesQuery(byId.get("e-root")!, "SALES_ORDERS")).toBe(true);
    expect(nodeMatchesQuery(byId.get("e-root")!, "purchase")).toBe(true);
    expect(nodeMatchesQuery(byId.get("c-in")!, "erp")).toBe(true);
    expect(nodeMatchesQuery(byId.get("c-in")!, "orders")).toBe(false);
    expect(nodeMatchesQuery(byId.get("c-in")!, "   ")).toBe(true);
  });
});
