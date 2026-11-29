import { describe, expect, it } from "vitest";

import { flattenDomainTree, type DomainTreeNode } from "./types";

const SAMPLE_TREE: DomainTreeNode[] = [
  {
    id: "dom_root",
    name: "Commerce",
    description: null,
    parent_id: null,
    sort_order: 1,
    depth: 1,
    path: [{ id: "dom_root", name: "Commerce" }],
    direct_entity_count: 1,
    direct_channel_count: 0,
    entity_count: 3,
    channel_count: 2,
    children: [
      {
        id: "dom_child",
        name: "Orders",
        description: null,
        parent_id: "dom_root",
        sort_order: 1,
        depth: 2,
        path: [
          { id: "dom_root", name: "Commerce" },
          { id: "dom_child", name: "Orders" },
        ],
        direct_entity_count: 2,
        direct_channel_count: 2,
        entity_count: 2,
        channel_count: 2,
        children: [],
      },
    ],
  },
];

describe("flattenDomainTree", () => {
  it("flattens tree in depth-first order with breadcrumb labels", () => {
    const flat = flattenDomainTree(SAMPLE_TREE);
    expect(flat).toEqual([
      {
        id: "dom_root",
        name: "Commerce",
        depth: 1,
        pathLabel: "Commerce",
        entity_count: 3,
        channel_count: 2,
      },
      {
        id: "dom_child",
        name: "Orders",
        depth: 2,
        pathLabel: "Commerce / Orders",
        entity_count: 2,
        channel_count: 2,
      },
    ]);
  });

  it("excludes target subtree when editing parent", () => {
    expect(flattenDomainTree(SAMPLE_TREE, "dom_root")).toEqual([]);
    expect(flattenDomainTree(SAMPLE_TREE, "dom_child")).toHaveLength(1);
  });
});
