import type { Rect, Viewport } from "@xyflow/react";

import type { LayoutPlacement } from "./graphLayout";
import type { Magnet } from "./magneticTargets";
import { EACH_INSET } from "./portLayout";
import type { GraphEdge } from "./types";

type Layout = ReadonlyMap<string, LayoutPlacement>;

function absoluteBox(layout: Layout, id: string): Rect {
  const node = layout.get(id)!;
  let { x, y } = node.position;
  // A successful layout guarantees an acyclic hierarchy with every parent present.
  let parent = node.parentId;
  while (parent) {
    const frame = layout.get(parent)!;
    x += frame.position.x;
    y += frame.position.y;
    parent = frame.parentId;
  }
  // Include the selection outline, handles and the branch rank above the card.
  return { x: x - 5, y: y - 12, width: node.width + 10, height: node.height + 17 };
}

function union(a: Rect, b: Rect): Rect {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  return {
    x,
    y,
    width: Math.max(a.x + a.width, b.x + b.width) - x,
    height: Math.max(a.y + a.height, b.y + b.height) - y,
  };
}

function landingBounds(
  layout: Layout,
  edges: GraphEdge[],
  id: string,
  edit: Magnet["edit"],
  card: Rect,
  frames: ReadonlySet<string>,
) {
  let bounds = card;
  if (edit.kind === "order") bounds = union(bounds, absoluteBox(layout, edit.to));
  for (const { source, target } of edges) {
    if (target.node_id !== id && source.node_id !== id) continue;
    const incoming = target.node_id === id;
    const other = incoming ? source.node_id : target.node_id;
    const placement = layout.get(other);
    if (!placement || placement.parentId === id) continue;
    const box = absoluteBox(layout, other);
    // Keep the frame boundary and its port visible without fitting the whole loop body.
    if (incoming && frames.has(other)) {
      const each = source.port === "each";
      bounds = union(bounds, {
        x: each ? box.x : box.x + box.width - 10,
        y: box.y + 12 + placement.height / 2 - 5,
        width: each ? EACH_INSET + 10 : 10,
        height: 10,
      });
    } else {
      bounds = union(bounds, box);
    }
  }
  return bounds;
}

function fitLanding(base: Viewport, area: Rect, bounds: Rect, card: Rect, minZoom: number) {
  const zoom = Math.max(
    minZoom,
    Math.min(base.zoom, area.width / bounds.width, area.height / bounds.height),
  );
  const shift = (start: number, size: number, axis: "x" | "y", dimension: "width" | "height") => {
    const focus = bounds[dimension] * zoom > size + 1e-6 ? card : bounds;
    const low = start - focus[axis] * zoom;
    const high = low + size - focus[dimension] * zoom;
    // Keep the landing fixed on screen when scaling, then pan only as far as needed.
    const origin = base[axis] + (card[axis] + card[dimension] / 2) * (base.zoom - zoom);
    return high < low ? (high + low) / 2 : Math.max(low, Math.min(origin, high));
  };
  return {
    x: shift(area.x, area.width, "x", "width"),
    y: shift(area.y, area.height, "y", "height"),
    zoom,
  };
}

/** All screen rectangles are relative to the pane, never to the browser window. */
export function previewViewport(
  base: Viewport,
  pane: Rect,
  bottomPanels: Rect[],
  layout: Layout,
  edges: GraphEdge[],
  edit: Magnet["edit"],
  minZoom: number,
  frames: ReadonlySet<string>,
): Viewport {
  const id = edit.kind === "place" ? edit.node.id : edit.id;
  if (pane.width <= 0 || pane.height <= 0) return base;
  const card = absoluteBox(layout, id);
  const bounds = landingBounds(layout, edges, id, edit, card, frames);
  const view = fitLanding(base, pane, bounds, card, minZoom);
  const left = view.x + bounds.x * view.zoom;
  const top = view.y + bounds.y * view.zoom;
  const covered = bottomPanels.filter(
    (panel) =>
      left < panel.x + panel.width &&
      left + bounds.width * view.zoom > panel.x &&
      top < panel.y + panel.height &&
      top + bounds.height * view.zoom > panel.y,
  );
  if (!covered.length) return view;
  const height = Math.min(...covered.map((p) => p.y)) - pane.y;
  return height > 0 ? fitLanding(base, { ...pane, height }, bounds, card, minZoom) : view;
}
