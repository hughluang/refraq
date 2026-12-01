import { describe, expect, it } from "vitest";

import {
  buildDomainGraph,
  countEdgeKindDegrees,
  extractOneHopNeighborhood,
  FOCUS_MODE_THRESHOLD,
  HUB_LABEL_DEGREE_LIMIT,
  nodeMatchesQuery,
} from "./domainGraph";
import type { DomainRelationsResponse } from "./types";

const baseDomain = {
  id: "dom-root",
  name: "Supply Chain",
  description: "Root domain",
  parent_id: null,
  sort_order: 0,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

function makeRelations(
  overrides?: Partial<DomainRelationsResponse>,
): DomainRelationsResponse {
  return {
    domain: baseDomain,
    path: [{ id: "dom-root", name: "Supply Chain" }],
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
      {
        id: "e-iso",
        name: "IsolatedNote",
        table_name: "notes",
        description: "No relations",
        domain_id: "dom-root",
        in_domain: true,
        domain: { id: "dom-root", name: "Supply Chain" },
        status: "serving",
        publish_status: "published",
        version: 1,
        attribute_count: 1,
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
      {
        entity_id: "e-root",
        attribute_name: "customer_id",
        attribute_display_name: "Customer",
        target_entity_id: "e-out",
      },
    ],
    channel_calls: [{ channel_id: "c-in", target_channel_id: "c-out" }],
    isolated_entity_count: 1,
    isolated_channel_count: 0,
    ...overrides,
  };
}

describe("buildDomainGraph", () => {
  it("excludes isolated nodes when includeIsolated is false and keeps them when true", () => {
    const hidden = buildDomainGraph(makeRelations(), {
      includeIsolated: false,
    });
    expect(hidden.nodes.some((n) => n.id === "e-iso")).toBe(false);

    const shown = buildDomainGraph(makeRelations(), {
      includeIsolated: true,
    });
    expect(shown.nodes.some((n) => n.id === "e-iso")).toBe(true);
  });

  it("filters by relation kind and cross-domain edges", () => {
    const entityOnly = buildDomainGraph(makeRelations(), {
      filter: "entity_references",
    });
    expect(
      entityOnly.edges.every((e) => e.kind === "entity_reference"),
    ).toBe(true);
    expect(entityOnly.nodes.some((n) => n.kind === "channel")).toBe(false);

    const channelOnly = buildDomainGraph(makeRelations(), {
      filter: "channel_relations",
    });
    expect(
      channelOnly.edges.every(
        (e) => e.kind === "channel_entity" || e.kind === "channel_call",
      ),
    ).toBe(true);
    expect(channelOnly.nodes.some((n) => n.id === "e-sub")).toBe(false);

    const crossDomain = buildDomainGraph(makeRelations(), {
      filter: "cross_domain",
    });
    expect(crossDomain.edges.length).toBeGreaterThan(0);
    // Self-reference on e-root has same domainId on both ends, so it is dropped.
    expect(
      crossDomain.edges.some(
        (e) => e.source === "e-root" && e.target === "e-root",
      ),
    ).toBe(false);
  });

  it("aggregates entity references, keeps self-references, and builds one-hop neighbors", () => {
    const graph = buildDomainGraph(makeRelations());

    const refSubToRoot = graph.edges.find(
      (e) =>
        e.kind === "entity_reference" &&
        e.source === "e-sub" &&
        e.target === "e-root",
    );
    expect(refSubToRoot?.attributes).toEqual(["Order", "backup_order_id"]);

    const selfRef = graph.edges.find(
      (e) =>
        e.kind === "entity_reference" &&
        e.source === "e-root" &&
        e.target === "e-root",
    );
    expect(selfRef?.attributes).toEqual(["Parent Order"]);

    expect(Array.from(graph.neighbors.get("e-root") ?? []).sort()).toEqual([
      "c-in",
      "c-out",
      "e-out",
      "e-root",
      "e-sub",
    ]);
  });

  it("extracts one-hop neighborhood for focus mode above threshold", () => {
    expect(FOCUS_MODE_THRESHOLD).toBe(60);
    const full = buildDomainGraph(makeRelations());
    const sub = extractOneHopNeighborhood(full, "c-in");

    expect(sub.nodes.map((n) => n.id).sort()).toEqual([
      "c-in",
      "c-out",
      "e-root",
    ]);
    expect(
      sub.edges.every((e) => e.source === "c-in" || e.target === "c-in"),
    ).toBe(true);
  });

  it("matches search on entity name, table_name, description, domainName, and channel name", () => {
    const graph = buildDomainGraph(makeRelations());
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));

    expect(nodeMatchesQuery(byId.get("e-root")!, "SALES_ORDERS")).toBe(true);
    expect(nodeMatchesQuery(byId.get("e-root")!, "purchase")).toBe(true);
    expect(nodeMatchesQuery(byId.get("e-out")!, "CRM")).toBe(true);
    expect(nodeMatchesQuery(byId.get("c-in")!, "erp")).toBe(true);
    expect(nodeMatchesQuery(byId.get("c-in")!, "unrelated_term")).toBe(false);
    expect(nodeMatchesQuery(byId.get("c-in")!, "   ")).toBe(true);
  });

  it("counts incident edge degrees per kind so hubs suppress resting edge labels", () => {
    const refs = Array.from({ length: 6 }, (_, i) => ({
      entity_id: `e-src-${i}`,
      attribute_name: "hub_id",
      attribute_display_name: "Hub",
      target_entity_id: "e-hub",
    }));
    const entities = [
      {
        id: "e-hub",
        name: "Hub",
        table_name: "hub",
        description: "",
        domain_id: "dom-root",
        in_domain: true,
        domain: { id: "dom-root", name: "Supply Chain" },
        status: "serving" as const,
        publish_status: "published" as const,
        version: 1,
        attribute_count: 1,
      },
      ...refs.map((r) => ({
        id: r.entity_id,
        name: r.entity_id,
        table_name: r.entity_id,
        description: "",
        domain_id: "dom-root",
        in_domain: true,
        domain: { id: "dom-root", name: "Supply Chain" },
        status: "serving" as const,
        publish_status: "published" as const,
        version: 1,
        attribute_count: 1,
      })),
    ];
    const graph = buildDomainGraph(
      makeRelations({
        entities,
        channels: [],
        edges: [],
        channel_calls: [],
        entity_references: refs,
      }),
    );

    const degrees = countEdgeKindDegrees(graph.edges, "entity_reference");
    expect(degrees.get("e-hub")).toBe(6);
    expect(degrees.get("e-hub")!).toBeGreaterThan(HUB_LABEL_DEGREE_LIMIT);
    expect(degrees.get("e-src-0")).toBe(1);
  });
});
