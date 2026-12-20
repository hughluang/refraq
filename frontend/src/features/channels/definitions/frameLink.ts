import type { ContainerDeclaration } from "@/features/channels/definitions/types";

function none(parent: string | null | undefined): string | null {
  return parent ? parent : null;
}

/** True when the endpoints sit in different frames and the source is not the target's parent. */
export function crossesFrame(
  sourceParent: string | null | undefined,
  targetParent: string | null | undefined,
  sourceId: string,
): boolean {
  const source = none(sourceParent);
  const target = none(targetParent);
  if (source === target) return false;
  return target !== sourceId;
}

const FRAME_CROSS = "Edge crosses a container frame";
const FRAME_ENTRY = "A container frame is entered only from each";
const FRAME_EACH = "each connects only to a direct child of this container";

/** `null` when the link is allowed. Otherwise the same `detail` the graph check records. */
export function frameLinkAllowed(
  nodes: readonly {
    id: string;
    parentId?: string | null;
    container: ContainerDeclaration | null;
  }[],
  connection: { source?: string | null; target?: string | null; sourceHandle?: string | null },
): string | null {
  if (!connection.source || !connection.target) return "unresolved";
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const source = byId.get(connection.source);
  const target = byId.get(connection.target);
  if (!source || !target) return "unresolved";
  if (crossesFrame(source.parentId, target.parentId, source.id)) return FRAME_CROSS;
  if (source.container == null) return null;
  const targetParent = none(target.parentId);
  if (connection.sourceHandle === "each") {
    return targetParent === source.id ? null : FRAME_EACH;
  }
  return targetParent === source.id ? FRAME_ENTRY : null;
}

export function ancestorIds(
  nodeId: string,
  edges: readonly { source: string; target: string }[],
  nodes: readonly { id: string; parentId?: string | null }[],
): Set<string> {
  const parents = new Map(nodes.map((node) => [node.id, node.parentId]));
  const incoming = new Map<string, string[]>();
  for (const edge of edges) {
    if (crossesFrame(parents.get(edge.source), parents.get(edge.target), edge.source)) continue;
    const list = incoming.get(edge.target) ?? [];
    list.push(edge.source);
    incoming.set(edge.target, list);
  }
  const seen = new Set<string>();
  const stack = [...(incoming.get(nodeId) ?? [])];
  while (stack.length > 0) {
    const current = stack.pop();
    if (!current || seen.has(current)) continue;
    seen.add(current);
    stack.push(...(incoming.get(current) ?? []));
  }
  return seen;
}
