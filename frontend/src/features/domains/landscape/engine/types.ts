import type { RootAtlasPalette } from "../domainColors";
import type { AtlasLayoutResult, Point } from "../atlasLayout";
import type { Asset, Edge } from "../types";

export type Box = { left: number; right: number; top: number; bottom: number };

export type EdgeCurveData = {
  edge: Edge;
  p0: Point;
  c1: Point;
  c2: Point;
  p3: Point;
  bounds: Box;
  dashed: boolean;
  stroke: string;
  baseAlpha: number;
};

export type LensGlyph = {
  metric: number;
  cold: boolean;
};

export type AtlasSceneInput = {
  layout: AtlasLayoutResult;
  assets: Asset[];
  edges: EdgeCurveData[];
  palettes: Map<string | null, RootAtlasPalette>;
  themeTokens: AtlasThemeTokens;
  reducedMotion: boolean;
  lensMetrics: Map<string, LensGlyph>;
};

export type AtlasThemeTokens = {
  ground: string;
  active: string;
  rootWash: number;
  domainWash: number;
};

export type AtlasHighlightInput = {
  visibleAssetIds: Set<string> | null;
  litAssetIds: Set<string> | null;
  hoveredAssetId: string | null;
  spotlightAssetId: string | null;
  hoveredDomainKey: string | null;
  currentDomainId: string | null;
  ancestorDomainIds: Set<string>;
  visibleEdgeIds: Set<string> | null;
  primaryEdgeIds: Set<string> | null;
  hasActiveNeighborhood: boolean;
};

export type AtlasHitResult =
  | { kind: "asset"; id: string }
  | { kind: "edge"; id: string }
  | { kind: "domain"; key: string }
  | null;

export type AtlasCameraSnapshot = {
  zoom: number;
  cx: number;
  cy: number;
};

export type ViewportTransform = {
  zoom: number;
  scale: number;
  panX: number;
  panY: number;
  viewportW: number;
  viewportH: number;
};

export interface GpuSurface {
  readonly isGpu: boolean;
  setScene(scene: AtlasSceneInput): void;
  setHighlight(highlight: AtlasHighlightInput, scene: AtlasSceneInput): void;
  resize(width: number, height: number, dpr: number): void;
  draw(transform: ViewportTransform, timeSec: number, hasActiveFlow: boolean): void;
  dispose(): void;
}
