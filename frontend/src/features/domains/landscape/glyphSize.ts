import type { Asset, Edge } from "./types";

export type Glyph = { degree: number; radius: number; kind: Asset["kind"] };
export const focusScale = 1.6;

export function sizeGlyphs(assets: Asset[], edges: Edge[]) {
  const degrees = new Map<string, number>();
  for (const { source, target } of edges) {
    degrees.set(source, (degrees.get(source) ?? 0) + 1);
    if (source !== target) degrees.set(target, (degrees.get(target) ?? 0) + 1);
  }
  return new Map(assets.map(({ id, kind }) => {
    const degree = degrees.get(id) ?? 0;
    // Increase area with relationship count while keeping heavily connected
    // objects manageable in the focused neighborhood.
    const radius = 6 + 6 * Math.sqrt(degree);
    return [id, { degree, radius, kind }];
  }));
}

// A common scale preserves size ratios when the whole landscape is zoomed out.
// Clamping each glyph separately would make every small object the same size.
export function overviewRadius(radius: number, zoom: number) {
  const scale = Math.max(zoom, Math.pow(zoom, 0.85), 0.45 / 6);
  return radius * scale;
}

export function captionGap(glyph: Glyph, focused = false) {
  return glyph.radius * (focused ? focusScale : 1) + (focused ? 5 : 3);
}

// Edge clearance uses the intersection with a circle or a diamond along a
// unit direction, including the extra enlargement of the perspective anchor.
export function edgeInset(glyph: Glyph, ux: number, uy: number, focused: boolean) {
  const radius = glyph.radius * (focused ? focusScale : 1);
  return glyph.kind === "entity" ? radius : radius / Math.max(1, Math.abs(ux) + Math.abs(uy));
}
