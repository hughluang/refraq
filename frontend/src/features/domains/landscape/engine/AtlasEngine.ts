import { ATLAS_HEIGHT, ATLAS_WIDTH, type AtlasRegion, type Point } from "../atlasLayout";
import type {
  AtlasCameraSnapshot,
  AtlasHighlightInput,
  AtlasHitResult,
  AtlasSceneInput,
  Box,
  EdgeCurveData,
  GpuSurface,
  ViewportTransform,
} from "./types";
import { createWebGL2Surface } from "./webgl2/WebGL2Surface";

export const MIN_ATLAS_ZOOM = 0.5;
export const MAX_ATLAS_ZOOM = 6;
const GRID_CELL_SIZE = 48;

type GridEntry = {
  id: string;
  x: number;
  y: number;
  hitRadius: number;
};

type RegionPickEntry = {
  key: string;
  contour: Point[];
  bounds: Box;
};

type CameraAnim = {
  startTime: number;
  duration: number;
  fromZoom: number;
  fromCx: number;
  fromCy: number;
  toZoom: number;
  toCx: number;
  toCy: number;
};

class NullSurface implements GpuSurface {
  readonly isGpu = false;
  setScene(): void {}
  setHighlight(): void {}
  resize(): void {}
  draw(): void {}
  dispose(): void {}
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

function pointInPolygon(x: number, y: number, poly: Point[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i].x;
    const yi = poly[i].y;
    const xj = poly[j].x;
    const yj = poly[j].y;
    const intersect =
      yi > y !== yj > y &&
      x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

function cubicPoint(edge: EdgeCurveData, t: number): Point {
  const u = 1 - t;
  const uu = u * u;
  const tt = t * t;
  return {
    x: uu * u * edge.p0.x + 3 * uu * t * edge.c1.x + 3 * u * tt * edge.c2.x + tt * t * edge.p3.x,
    y: uu * u * edge.p0.y + 3 * uu * t * edge.c1.y + 3 * u * tt * edge.c2.y + tt * t * edge.p3.y,
  };
}

function distanceToSegment(x: number, y: number, a: Point, b: Point): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  const t = len2 < 1e-8 ? 0 : clamp(((x - a.x) * dx + (y - a.y) * dy) / len2, 0, 1);
  return Math.hypot(a.x + dx * t - x, a.y + dy * t - y);
}

function distanceToCurve(edge: EdgeCurveData, x: number, y: number): number {
  let best = Infinity;
  let prev = edge.p0;
  const steps = 18;
  for (let i = 1; i <= steps; i++) {
    const next = cubicPoint(edge, i / steps);
    best = Math.min(best, distanceToSegment(x, y, prev, next));
    prev = next;
  }
  return best;
}

function computePolyBounds(poly: Point[]): Box {
  let left = Infinity;
  let right = -Infinity;
  let top = Infinity;
  let bottom = -Infinity;
  for (const p of poly) {
    if (p.x < left) left = p.x;
    if (p.x > right) right = p.x;
    if (p.y < top) top = p.y;
    if (p.y > bottom) bottom = p.y;
  }
  return { left, right, top, bottom };
}

export type AtlasEngineOptions = {
  canvas: HTMLCanvasElement;
  overlayEl?: HTMLElement | null;
  onZoomChange?: (zoom: number) => void;
  onGpuChange?: (available: boolean) => void;
  surfaceFactory?: (canvas: HTMLCanvasElement) => GpuSurface | null;
};

export class AtlasEngine {
  private readonly canvas: HTMLCanvasElement;
  private overlayEl: HTMLElement | null;
  private readonly onZoomChange?: (zoom: number) => void;
  private readonly surface: GpuSurface;
  private gpuAvailable: boolean;

  private scene: AtlasSceneInput | null = null;
  private highlight: AtlasHighlightInput | null = null;

  private viewportW = 0;
  private viewportH = 0;
  private dpr = 1;

  // Camera state: atlas center (cx, cy) is centered at viewport center
  private zoom = 1;
  private cx = ATLAS_WIDTH / 2;
  private cy = ATLAS_HEIGHT / 2;
  private lastReportedZoom = 1;

  private cameraAnim: CameraAnim | null = null;
  private rafId = 0;
  private startTimeMs = typeof performance !== "undefined" ? performance.now() : 0;
  private disposed = false;

  // Spatial index for O(1) picking
  private grid = new Map<number, GridEntry[]>();
  private gridCols = Math.ceil(ATLAS_WIDTH / GRID_CELL_SIZE) + 2;
  private regionEntries: RegionPickEntry[] = [];

  constructor(options: AtlasEngineOptions) {
    this.canvas = options.canvas;
    this.overlayEl = options.overlayEl ?? null;
    this.onZoomChange = options.onZoomChange;

    const factory = options.surfaceFactory
      ?? ((canvas: HTMLCanvasElement) => createWebGL2Surface(canvas, (available) => {
        this.gpuAvailable = available;
        options.onGpuChange?.(available);
        if (available) this.scheduleFrame();
      }));
    this.surface = factory(this.canvas) ?? new NullSurface();
    this.gpuAvailable = this.surface.isGpu;
  }

  get hasGpu(): boolean {
    return this.gpuAvailable;
  }

  setOverlayElement(el: HTMLElement | null): void {
    this.overlayEl = el;
    this.syncOverlayTransform();
  }

  setScene(scene: AtlasSceneInput): void {
    this.scene = scene;
    this.rebuildSpatialIndex(scene);
    this.surface.setScene(scene);
    if (this.highlight) {
      this.surface.setHighlight(this.highlight, scene);
    }
    this.scheduleFrame();
  }

  setHighlight(highlight: AtlasHighlightInput): void {
    this.highlight = highlight;
    if (this.scene) {
      this.surface.setHighlight(highlight, this.scene);
    }
    this.scheduleFrame();
  }

  setViewport(width: number, height: number, dpr = 1): void {
    const w = Math.max(0, width);
    const h = Math.max(0, height);
    const nextDpr = Math.max(1, dpr);
    if (w === this.viewportW && h === this.viewportH && nextDpr === this.dpr) return;
    this.viewportW = w;
    this.viewportH = h;
    this.dpr = nextDpr;
    this.surface.resize(w, h, nextDpr);
    this.syncOverlayTransform();
    this.scheduleFrame();
  }

  getTransform(): ViewportTransform {
    const vw = this.viewportW > 0 ? this.viewportW : ATLAS_WIDTH;
    const vh = this.viewportH > 0 ? this.viewportH : ATLAS_HEIGHT;
    const baseScale = Math.min(vw / ATLAS_WIDTH, vh / ATLAS_HEIGHT);
    const scale = baseScale * this.zoom;
    const panX = vw / 2 - this.cx * scale;
    const panY = vh / 2 - this.cy * scale;
    return {
      zoom: this.zoom,
      scale,
      panX,
      panY,
      viewportW: vw,
      viewportH: vh,
    };
  }

  getCameraSnapshot(): AtlasCameraSnapshot {
    return { zoom: this.zoom, cx: this.cx, cy: this.cy };
  }

  restoreCamera(snapshot: AtlasCameraSnapshot, animated = true): void {
    this.animateTo(snapshot.zoom, snapshot.cx, snapshot.cy, animated);
  }

  setZoom(nextZoom: number, clientPoint?: { x: number; y: number }): void {
    this.cameraAnim = null;
    const clamped = clamp(nextZoom, MIN_ATLAS_ZOOM, MAX_ATLAS_ZOOM);
    if (Math.abs(clamped - this.zoom) < 1e-5) return;

    if (clientPoint) {
      const before = this.screenToAtlas(clientPoint.x, clientPoint.y);
      this.zoom = clamped;
      const after = this.screenToAtlas(clientPoint.x, clientPoint.y);
      this.cx += before.x - after.x;
      this.cy += before.y - after.y;
      this.clampCenter();
    } else {
      this.zoom = clamped;
      this.clampCenter();
    }
    this.notifyZoomIfChanged();
    this.syncOverlayTransform();
    this.scheduleFrame();
  }

  zoomBy(factor: number, clientPoint?: { x: number; y: number }): void {
    this.setZoom(this.zoom * factor, clientPoint);
  }

  panBy(dxScreen: number, dyScreen: number): void {
    this.cameraAnim = null;
    const { scale } = this.getTransform();
    if (scale <= 1e-6) return;
    this.cx -= dxScreen / scale;
    this.cy -= dyScreen / scale;
    this.clampCenter();
    this.syncOverlayTransform();
    this.scheduleFrame();
  }

  fitView(animated = true): void {
    this.animateTo(1, ATLAS_WIDTH / 2, ATLAS_HEIGHT / 2, animated);
  }

  focusBox(
    box: Box,
    minZoom: number,
    maxZoom: number,
    fillRatio: number,
    animated = true,
  ): void {
    const boxW = Math.max(1, box.right - box.left);
    const boxH = Math.max(1, box.bottom - box.top);
    const targetCx = (box.left + box.right) / 2;
    const targetCy = (box.top + box.bottom) / 2;

    let targetZoom = 1.55;
    if (this.viewportW > 0 && this.viewportH > 0) {
      const baseScale = Math.min(this.viewportW / ATLAS_WIDTH, this.viewportH / ATLAS_HEIGHT);
      const zoomX = (this.viewportW * fillRatio) / (boxW * baseScale);
      const zoomY = (this.viewportH * fillRatio) / (boxH * baseScale);
      targetZoom = clamp(Math.min(zoomX, zoomY), minZoom, maxZoom);
    }
    this.animateTo(targetZoom, targetCx, targetCy, animated);
  }

  screenToAtlas(clientX: number, clientY: number): Point {
    const rect = this.canvas.getBoundingClientRect();
    const localX = clientX - rect.left;
    const localY = clientY - rect.top;
    const { scale, panX, panY } = this.getTransform();
    return {
      x: (localX - panX) / scale,
      y: (localY - panY) / scale,
    };
  }

  hitTest(clientX: number, clientY: number): AtlasHitResult {
    if (!this.scene) return null;
    const pt = this.screenToAtlas(clientX, clientY);
    return this.hitTestAtlasPoint(pt.x, pt.y);
  }

  private hitTestAtlasPoint(atlasX: number, atlasY: number): AtlasHitResult {
    if (!this.scene) return null;
    const visible = this.highlight?.visibleAssetIds ?? null;

    // 1. Check asset nodes in 3x3 spatial grid cells
    const gx = Math.floor(atlasX / GRID_CELL_SIZE);
    const gy = Math.floor(atlasY / GRID_CELL_SIZE);
    let bestId: string | null = null;
    let bestDistSq = Infinity;

    for (let dy = -1; dy <= 1; dy++) {
      for (let dx = -1; dx <= 1; dx++) {
        const key = (gy + dy) * this.gridCols + (gx + dx);
        const bucket = this.grid.get(key);
        if (!bucket) continue;
        for (const entry of bucket) {
          if (visible && !visible.has(entry.id)) continue;
          const ddx = atlasX - entry.x;
          const ddy = atlasY - entry.y;
          const d2 = ddx * ddx + ddy * ddy;
          if (d2 <= entry.hitRadius * entry.hitRadius && d2 < bestDistSq) {
            bestDistSq = d2;
            bestId = entry.id;
          }
        }
      }
    }
    if (bestId) {
      return { kind: "asset", id: bestId };
    }

    const tolerance = 7 / Math.max(0.05, this.getTransform().scale);
    const visibleEdges = this.highlight?.visibleEdgeIds ?? null;
    let bestEdge: string | null = null;
    let bestEdgeDist = tolerance;
    for (const curve of this.scene.edges) {
      if (visibleEdges && !visibleEdges.has(curve.edge.id)) continue;
      const box = curve.bounds;
      if (
        atlasX < box.left - tolerance ||
        atlasX > box.right + tolerance ||
        atlasY < box.top - tolerance ||
        atlasY > box.bottom + tolerance
      ) {
        continue;
      }
      const dist = distanceToCurve(curve, atlasX, atlasY);
      if (dist <= bestEdgeDist) {
        bestEdgeDist = dist;
        bestEdge = curve.edge.id;
      }
    }
    if (bestEdge) {
      return { kind: "edge", id: bestEdge };
    }

    // 2. Check domain contours deepest-first (reverse of layout collection order)
    for (let i = this.regionEntries.length - 1; i >= 0; i--) {
      const reg = this.regionEntries[i];
      if (
        atlasX < reg.bounds.left ||
        atlasX > reg.bounds.right ||
        atlasY < reg.bounds.top ||
        atlasY > reg.bounds.bottom
      ) {
        continue;
      }
      if (pointInPolygon(atlasX, atlasY, reg.contour)) {
        return { kind: "domain", key: reg.key };
      }
    }

    return null;
  }

  dispose(): void {
    this.disposed = true;
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
    this.surface.dispose();
  }

  private animateTo(targetZoom: number, targetCx: number, targetCy: number, animated: boolean): void {
    const clampedZoom = clamp(targetZoom, MIN_ATLAS_ZOOM, MAX_ATLAS_ZOOM);
    if (!animated || this.scene?.reducedMotion) {
      this.cameraAnim = null;
      this.zoom = clampedZoom;
      this.cx = targetCx;
      this.cy = targetCy;
      this.clampCenter();
      this.notifyZoomIfChanged();
      this.syncOverlayTransform();
      this.scheduleFrame();
      return;
    }

    this.cameraAnim = {
      startTime: performance.now(),
      duration: 360,
      fromZoom: this.zoom,
      fromCx: this.cx,
      fromCy: this.cy,
      toZoom: clampedZoom,
      toCx: targetCx,
      toCy: targetCy,
    };
    this.scheduleFrame();
  }

  private clampCenter(): void {
    const marginX = ATLAS_WIDTH * 0.45;
    const marginY = ATLAS_HEIGHT * 0.45;
    this.cx = clamp(this.cx, -marginX, ATLAS_WIDTH + marginX);
    this.cy = clamp(this.cy, -marginY, ATLAS_HEIGHT + marginY);
  }

  private notifyZoomIfChanged(): void {
    if (this.onZoomChange && Math.abs(this.zoom - this.lastReportedZoom) > 1e-4) {
      this.lastReportedZoom = this.zoom;
      this.onZoomChange(this.zoom);
    }
  }

  private syncOverlayTransform(): void {
    if (!this.overlayEl) return;
    const { scale, panX, panY } = this.getTransform();
    this.overlayEl.style.transform = `translate3d(${panX.toFixed(2)}px, ${panY.toFixed(2)}px, 0) scale(${scale.toFixed(5)})`;
  }

  private rebuildSpatialIndex(scene: AtlasSceneInput): void {
    this.grid.clear();
    for (const asset of scene.assets) {
      const pos = scene.layout.points.get(asset.id);
      const glyph = scene.layout.glyphs.get(asset.id);
      if (!pos || !glyph) continue;
      const gx = Math.floor(pos.x / GRID_CELL_SIZE);
      const gy = Math.floor(pos.y / GRID_CELL_SIZE);
      const key = gy * this.gridCols + gx;
      let bucket = this.grid.get(key);
      if (!bucket) {
        bucket = [];
        this.grid.set(key, bucket);
      }
      bucket.push({
        id: asset.id,
        x: pos.x,
        y: pos.y,
        hitRadius: Math.max(9, glyph.symbolRadius + 4),
      });
    }

    this.regionEntries = scene.layout.regions
      .filter((r: AtlasRegion) => r.contour.length >= 3)
      .map((r: AtlasRegion) => ({
        key: r.id ?? "__uncategorized__",
        contour: r.contour,
        bounds: computePolyBounds(r.contour),
      }));
  }

  private hasActiveFlow(): boolean {
    if (!this.scene || this.scene.reducedMotion || !this.highlight) return false;
    return Boolean(this.highlight.primaryEdgeIds && this.highlight.primaryEdgeIds.size > 0);
  }

  private scheduleFrame(): void {
    if (this.disposed || this.rafId) return;
    if (typeof requestAnimationFrame === "undefined") return;
    this.rafId = requestAnimationFrame(this.tick);
  }

  private tick = (now: number): void => {
    this.rafId = 0;
    if (this.disposed) return;

    if (this.cameraAnim) {
      const t = clamp((now - this.cameraAnim.startTime) / this.cameraAnim.duration, 0, 1);
      const eased = 1 - Math.pow(1 - t, 3);
      this.zoom = this.cameraAnim.fromZoom + (this.cameraAnim.toZoom - this.cameraAnim.fromZoom) * eased;
      this.cx = this.cameraAnim.fromCx + (this.cameraAnim.toCx - this.cameraAnim.fromCx) * eased;
      this.cy = this.cameraAnim.fromCy + (this.cameraAnim.toCy - this.cameraAnim.fromCy) * eased;
      this.clampCenter();
      this.notifyZoomIfChanged();
      this.syncOverlayTransform();
      if (t >= 1) {
        this.cameraAnim = null;
      }
    }

    const activeFlow = this.hasActiveFlow();
    const timeSec = (now - this.startTimeMs) * 0.001;
    this.surface.draw(this.getTransform(), timeSec, activeFlow);

    if (this.cameraAnim || activeFlow) {
      this.scheduleFrame();
    }
  };
}
