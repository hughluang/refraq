import { branches, type Edit } from "./graphEdit";
import type { Graph, GraphNode } from "./types";

type Point = { x: number; y: number };
export type Magnet = Point & {
  edit: Extract<Edit, { kind: "place" | "order" }>;
  label: string;
  card?: Pick<DOMRect, "left" | "right" | "top" | "bottom">;
};

// Freeze screen-space targets for a gesture. Preview changes never move the hit areas.
export function targets(root: HTMLElement, graph: Graph, node: GraphNode) {
  const points: Magnet[] = [];
  const group = branches(graph).get(node.id);
  const ordinal = group?.findIndex((n) => n.id === node.id) ?? -1;
  const names = new Map(graph.nodes.map((n) => [n.id, n.name]));
  for (const el of root.querySelectorAll<HTMLElement>(".react-flow__node-channel")) {
    const id = el.dataset.id!;
    if (id === node.id) continue;
    const index = group?.findIndex((n) => n.id === id) ?? -1;
    if (index !== -1) {
      const box = el.getBoundingClientRect();
      points.push({
        x: box.left + box.width / 2,
        y: ordinal < index ? box.bottom + 12 : box.top - 12,
        card: box,
        edit: { kind: "order", id: node.id, to: id },
        label: `${ordinal + 1} → ${index + 1}`,
      });
    }
    const ports = el.querySelectorAll<HTMLElement>(
      ".react-flow__handle.source:not([aria-description])",
    );
    // The card is a shortcut only when the destination is unambiguous.
    const card =
      index === -1 && ports.length === 1 && !el.querySelector(".channel-flow-node--frame")
        ? el.getBoundingClientRect()
        : undefined;
    for (const port of ports) {
      const box = port.getBoundingClientRect();
      const source = { node_id: id, port: port.dataset.handleid || "main" };
      points.push({
        x: box.left + box.width / 2,
        y: box.top + box.height / 2,
        card,
        edit: { kind: "place", node, at: { kind: "port", source } },
        label: `${names.get(id)} · ${source.port}`,
      });
    }
  }
  for (const edge of graph.edges) {
    if ([edge.source.node_id, edge.target.node_id].includes(node.id)) continue;
    const path = root.querySelector<SVGPathElement>(
      `.react-flow__edge[data-id="${CSS.escape(edge.id)}"] .react-flow__edge-path`,
    );
    const matrix = path?.getScreenCTM?.();
    if (!path || !matrix) continue;
    const point = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(matrix);
    points.push({
      x: point.x,
      y: point.y,
      edit: { kind: "place", node, at: { kind: "edge", id: edge.id } },
      label: `${names.get(edge.source.node_id)} → ${names.get(edge.target.node_id)}`,
    });
  }
  return points;
}
export function snap<T extends Magnet>(points: T[], at: Point): T | undefined {
  const distance = (p: Point) => Math.hypot(p.x - at.x, p.y - at.y);
  const close = points.filter((p) => distance(p) <= 24).sort((a, b) => distance(a) - distance(b));
  if (!close.length) {
    return points.find(
      ({ card }) =>
        card && at.x >= card.left && at.x <= card.right && at.y >= card.top && at.y <= card.bottom,
    );
  }
  return (
    close.find(
      (p) =>
        distance(p) === distance(close[0]) &&
        (p.edit.kind === "order" || p.edit.at.kind === "port"),
    ) ?? close[0]
  );
}
