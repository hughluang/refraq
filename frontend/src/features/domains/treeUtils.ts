import type { TreeNodeData } from "@mantine/core";

import type { DomainTreeNode } from "@/features/domains/types";

export type FilteredDomainTreeResult = {
  filtered: DomainTreeNode[];
  matchedAncestorIds: string[];
};

export function filterDomainTree(
  nodes: DomainTreeNode[],
  query: string,
): FilteredDomainTreeResult {
  const q = query.trim().toLowerCase();
  if (!q) {
    return { filtered: nodes, matchedAncestorIds: [] };
  }

  const matchedAncestorIds: string[] = [];

  function walk(list: DomainTreeNode[]): DomainTreeNode[] {
    const kept: DomainTreeNode[] = [];
    for (const node of list) {
      const selfMatches = node.name.toLowerCase().includes(q);
      const keptChildren = walk(node.children);
      if (keptChildren.length > 0) {
        matchedAncestorIds.push(node.id);
      }
      if (selfMatches || keptChildren.length > 0) {
        kept.push({
          ...node,
          children: keptChildren,
        });
      }
    }
    return kept;
  }

  return {
    filtered: walk(nodes),
    matchedAncestorIds,
  };
}

export function findDomainInTree(
  nodes: DomainTreeNode[],
  id: string,
): DomainTreeNode | null {
  const stack: DomainTreeNode[] = [...nodes];
  while (stack.length > 0) {
    const current = stack.pop()!;
    if (current.id === id) return current;
    for (let i = current.children.length - 1; i >= 0; i -= 1) {
      stack.push(current.children[i]);
    }
  }
  return null;
}

export function indexDomainTree(
  nodes: DomainTreeNode[],
): Map<string, DomainTreeNode> {
  const index = new Map<string, DomainTreeNode>();
  const stack: DomainTreeNode[] = [...nodes];
  while (stack.length > 0) {
    const current = stack.pop()!;
    index.set(current.id, current);
    for (let i = current.children.length - 1; i >= 0; i -= 1) {
      stack.push(current.children[i]);
    }
  }
  return index;
}

export function findSiblingsInTree(
  nodes: DomainTreeNode[],
  parentId: string | null,
): DomainTreeNode[] {
  if (parentId === null) return nodes;
  const parent = findDomainInTree(nodes, parentId);
  return parent ? parent.children : [];
}

export function reorderSiblingIds(
  siblings: readonly DomainTreeNode[],
  domainId: string,
  direction: "up" | "down",
): string[] | null {
  const index = siblings.findIndex((item) => item.id === domainId);
  if (index === -1) return null;
  const targetIndex = direction === "up" ? index - 1 : index + 1;
  if (targetIndex < 0 || targetIndex >= siblings.length) return null;
  const next = siblings.map((item) => item.id);
  const moved = next[index];
  next[index] = next[targetIndex];
  next[targetIndex] = moved;
  return next;
}

export function buildTreeData(
  nodes: DomainTreeNode[],
  excludeSubtreeId?: string,
): TreeNodeData[] {
  const result: TreeNodeData[] = [];
  for (const node of nodes) {
    if (excludeSubtreeId && node.id === excludeSubtreeId) continue;
    result.push({
      value: node.id,
      label: node.name,
      children:
        node.children.length > 0
          ? buildTreeData(node.children, excludeSubtreeId)
          : undefined,
    });
  }
  return result;
}

export function truncateMiddlePath(path: string, maxLength = 34): string {
  if (path.length <= maxLength) return path;
  const segments = path.split(" / ");
  if (segments.length >= 3) {
    const first = segments[0];
    const last = segments[segments.length - 1];
    const compact = `${first} / ... / ${last}`;
    if (compact.length <= maxLength) return compact;
  }
  const head = Math.max(8, Math.floor((maxLength - 3) / 2));
  const tail = Math.max(8, maxLength - 3 - head);
  return `${path.slice(0, head)}...${path.slice(path.length - tail)}`;
}

export const TREE_INDENT_MAX_LEVEL = 6;
export const TREE_INDENT_STEP_PX = 14;

export function cappedTreeIndentPx(level: number): number {
  const clamped = Math.min(Math.max(level - 1, 0), TREE_INDENT_MAX_LEVEL);
  return clamped * TREE_INDENT_STEP_PX;
}
