import { Button, Center, Loader, Stack, Text, useComputedColorScheme } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type TouchEvent as ReactTouchEvent,
} from "react";

import {
  ArrowRightIcon,
  CloseIcon,
  FitViewIcon,
  NavCollapseIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ATLAS_HEIGHT, ATLAS_WIDTH, type AtlasLayoutResult, type AtlasRegion } from "./atlasLayout";
import { buildRootAtlasPalettes } from "./domainColors";
import { AtlasEngine } from "./engine/AtlasEngine";
import { readAtlasThemeTokens } from "./engine/color";
import type { AtlasCameraSnapshot, Box, EdgeCurveData } from "./engine/types";
import { edgeKindColor, edgeKindDashed } from "./engine/color";
import { normalizeLensMetrics, visibleLandscape } from "./lens";
import { relationLanes } from "./relationLanes";
import type {
  Asset,
  Domain,
  Edge,
  LandscapeCopy,
  LandscapeData,
  LandscapeFilter,
  LandscapeLens,
  LandscapeSelection,
} from "./types";
import { useLandscapeLayout } from "./useLandscapeLayout";
import { variation } from "./variation";
import styles from "./LandscapeMap.module.css";

type MapProps = LandscapeData & {
  copy: LandscapeCopy;
  lens: LandscapeLens;
  relationFilter: LandscapeFilter;
  focusRevision: number;
  selection: LandscapeSelection;
  onSelect: (selection: LandscapeSelection) => void;
  onOpenDomain: (id: string) => void;
  onOpenUncategorized: () => void;
};

const ZOOM_LEVELS = [0.5, 0.75, 1, 1.5, 2, 3, 4, 6];
const AUTO_FIT_MIN_ZOOM = ZOOM_LEVELS[0];
const AUTO_FIT_MAX_ZOOM = 3;
const AUTO_FIT_VIEWPORT_FILL = 0.8;

function overlapArea(a: Box, b: Box): number {
  const w = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
  const h = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
  return w * h;
}

const ASSET_LABEL_FONT = 13.5;

function placeAssetName(
  name: string,
  point: { x: number; y: number },
  radius: number,
  occupied: Box[],
  obstacles: Box[],
): { x: number; y: number; box: Box } {
  const w = Math.min(180, name.length * (ASSET_LABEL_FONT * 0.92) + 8);
  const h = ASSET_LABEL_FONT * 1.15;
  const gap = radius + 8;
  const defaultCy = point.y - (h / 2 + gap);
  let best = {
    cx: point.x,
    cy: defaultCy,
    box: {
      left: point.x - w / 2 - 2,
      right: point.x + w / 2 + 2,
      top: defaultCy - h / 2 - 2,
      bottom: defaultCy + h / 2 + 2,
    },
  };
  let lowest = Infinity;

  for (let i = 0; i < 8; i++) {
    const angle = ((i - 2) * Math.PI) / 4;
    const cx = point.x + Math.cos(angle) * (w / 2 + gap);
    const cy = point.y + Math.sin(angle) * (h / 2 + gap);
    const box: Box = {
      left: cx - w / 2 - 2,
      right: cx + w / 2 + 2,
      top: cy - h / 2 - 2,
      bottom: cy + h / 2 + 2,
    };
    let score = i * 0.4;
    if (box.left < 10 || box.right > ATLAS_WIDTH - 10 || box.top < 10 || box.bottom > ATLAS_HEIGHT - 10) {
      score += 1e5;
    }
    for (const region of occupied) score += overlapArea(region, box) * 2;
    for (const obstacle of obstacles) score += overlapArea(obstacle, box) * 4;
    if (score < lowest) {
      lowest = score;
      best = { cx, cy, box };
    }
  }

  return { x: best.cx, y: best.cy + ASSET_LABEL_FONT * 0.36, box: best.box };
}

function cubicBounds1D(p0: number, p1: number, p2: number, p3: number): [number, number] {
  let min = Math.min(p0, p3);
  let max = Math.max(p0, p3);
  const a = -p0 + 3 * p1 - 3 * p2 + p3;
  const b = 2 * (p0 - 2 * p1 + p2);
  const c = p1 - p0;
  const evalAt = (t: number) => {
    if (t <= 0 || t >= 1) return;
    const u = 1 - t;
    const v = u * u * u * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t * p3;
    if (v < min) min = v;
    if (v > max) max = v;
  };
  if (Math.abs(a) < 1e-9) {
    if (Math.abs(b) > 1e-9) evalAt(-c / b);
  } else {
    const disc = b * b - 4 * a * c;
    if (disc >= 0) {
      const root = Math.sqrt(disc);
      evalAt((-b + root) / (2 * a));
      evalAt((-b - root) / (2 * a));
    }
  }
  return [min, max];
}

function activityFact(asset: Asset, copy: LandscapeCopy, lens: LandscapeLens, degree: number): string {
  if (lens === "heat") {
    const label = asset.kind === "entity" ? copy.calls7d : copy.runs7d;
    const value = asset.kind === "entity" ? asset.calls7d : asset.runs7d;
    return `${degree} · ${label} ${value.toLocaleString()}`;
  }
  if (lens === "volume") {
    if (asset.kind === "entity") {
      const value = asset.rowEstimate == null ? copy.noRowEstimate : asset.rowEstimate.toLocaleString();
      return `${degree} · ${copy.rowEstimate} ${value}`;
    }
    return `${degree} · ${copy.rowsWritten7d} ${asset.rowsWritten7d.toLocaleString()}`;
  }
  return String(degree);
}

function assetRelationGroups(
  asset: Asset,
  adjacency: { outboundOf: Map<string, Edge[]>; inboundOf: Map<string, Edge[]> },
): Array<{
  title: "writers" | "readers" | "outboundReferences" | "channelInputs" | "channelOutputs";
  edges: Edge[];
  otherId: (edge: Edge) => string;
}> {
  const outbound = adjacency.outboundOf.get(asset.id) ?? [];
  const inbound = adjacency.inboundOf.get(asset.id) ?? [];
  if (asset.kind === "entity") {
    return [
      {
        title: "writers",
        edges: inbound.filter(edge => edge.kind === "write"),
        otherId: edge => edge.source,
      },
      {
        title: "readers",
        edges: inbound.filter(edge => edge.kind === "read" || edge.kind === "reference"),
        otherId: edge => edge.source,
      },
      {
        title: "outboundReferences",
        edges: outbound.filter(edge => edge.kind === "reference"),
        otherId: edge => edge.target,
      },
    ];
  }
  return [
    {
      title: "channelInputs",
      edges: outbound.filter(edge => edge.kind === "read" || edge.kind === "call"),
      otherId: edge => edge.target,
    },
    {
      title: "channelOutputs",
      edges: [
        ...outbound.filter(edge => edge.kind === "write"),
        ...inbound.filter(edge => edge.kind === "call"),
      ],
      otherId: edge => (edge.kind === "call" ? edge.source : edge.target),
    },
  ];
}

function regionExtent(region: AtlasRegion): { width: number; height: number } {
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const point of region.contour) {
    if (point.x < minX) minX = point.x;
    if (point.x > maxX) maxX = point.x;
    if (point.y < minY) minY = point.y;
    if (point.y > maxY) maxY = point.y;
  }
  if (!Number.isFinite(minX)) return { width: 0, height: 0 };
  return { width: maxX - minX, height: maxY - minY };
}

function cubicBox(
  p0: { x: number; y: number },
  c1: { x: number; y: number },
  c2: { x: number; y: number },
  p3: { x: number; y: number },
): Box {
  const [left, right] = cubicBounds1D(p0.x, c1.x, c2.x, p3.x);
  const [top, bottom] = cubicBounds1D(p0.y, c1.y, c2.y, p3.y);
  return { left, right, top, bottom };
}

function buildEdgeCurveData(
  from: { x: number; y: number },
  to: { x: number; y: number },
  edge: Edge,
  lane: number,
  targetRadius: number,
) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);

  if (length < 1e-4) {
    const r = targetRadius + 14 + Math.abs(lane) * 10;
    const dir = lane < 0 ? -1 : 1;
    const p0 = { x: from.x, y: from.y - targetRadius * 0.7 };
    const c1 = { x: from.x - r * 1.4, y: from.y - r * 1.8 * dir };
    const c2 = { x: from.x + r * 1.4, y: from.y - r * 1.8 * dir };
    const p3 = { x: from.x + 2, y: from.y - targetRadius * 0.7 };
    return { p0, c1, c2, p3, bounds: cubicBox(p0, c1, c2, p3) };
  }

  const sign = variation(edge.id, "dir") < 0.5 ? -1 : 1;
  const k = variation(edge.id, "size");
  const baseTurn = sign * (0.10 + 0.15 * variation(edge.id, "bend")) * (0.82 + 0.28 * k);
  const laneTurn = lane * 0.16;
  const turn = baseTurn + laneTurn;

  const pt = (s: number, b: number) => ({
    x: from.x + dx * s - dy * b,
    y: from.y + dy * s + dx * b,
  });

  const c1 = pt(0.38, turn * 0.66);
  const c2 = pt(0.73, turn);
  return { p0: from, c1, c2, p3: to, bounds: cubicBox(from, c1, c2, to) };
}

export function LandscapeMap(props: MapProps) {
  const { layout, retry } = useLandscapeLayout(props);
  if (!layout) {
    const { copy } = props;
    return (
      <Center className={styles.loadingFrame} role="status">
        {layout === undefined ? (
          <Loader aria-label={copy.loading} />
        ) : (
          <Stack align="center" gap="xs">
            <Text size="sm">{copy.loadError}</Text>
            <Button size="xs" variant="default" onClick={retry}>
              {copy.retry}
            </Button>
          </Stack>
        )}
      </Center>
    );
  }
  return <AtlasScene {...props} layout={layout} />;
}

function AtlasScene({
  domains,
  assets,
  edges,
  copy,
  layout,
  lens,
  relationFilter,
  focusRevision,
  selection,
  onSelect,
  onOpenDomain,
  onOpenUncategorized,
}: MapProps & { layout: AtlasLayoutResult }) {
  const scheme = useComputedColorScheme("light");
  const reducedMotion = useReducedMotion(false, { getInitialValueInEffect: false });

  const rootRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLDivElement>(null);
  const engineRef = useRef<AtlasEngine | null>(null);
  const inspectNameRef = useRef<HTMLHeadingElement>(null);

  const [zoom, setZoomState] = useState(1);
  const [gpuAvailable, setGpuAvailable] = useState(true);
  const zoomRef = useRef(1);
  zoomRef.current = zoom;

  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);
  const [hoveredDomainId, setHoveredDomainId] = useState<string | null>(null);
  const [tipPos, setTipPos] = useState<{ x: number; y: number } | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [stageSize, setStageSize] = useState({ width: 0, height: 0 });

  const [inspectTrail, setInspectTrail] = useState<Array<Exclude<LandscapeSelection, null>>>([]);
  const [panelAtLeft, setPanelAtLeft] = useState(false);

  const dragRef = useRef<{
    id: number;
    x: number;
    y: number;
    lastX: number;
    lastY: number;
    moved: boolean;
  } | null>(null);
  const skipClickRef = useRef(false);
  const pinchRef = useRef<{
    distance: number;
    zoom: number;
  } | null>(null);
  const preFocusCameraRef = useRef<AtlasCameraSnapshot | null>(null);
  const prevSelectionKeyRef = useRef<string | null>(null);
  const prevFocusRevisionRef = useRef<number>(focusRevision);

  const assetById = useMemo(() => new Map(assets.map(a => [a.id, a])), [assets]);
  const domainById = useMemo(() => new Map(domains.map(d => [d.id, d])), [domains]);
  const palettes = useMemo(() => buildRootAtlasPalettes(domains, scheme), [domains, scheme]);
  const laneByEdge = useMemo(() => relationLanes(edges), [edges]);

  const domainPathOf = useCallback(
    (domainId: string | null): Domain[] => {
      if (!domainId) return [];
      const chain: Domain[] = [];
      let cur = domainById.get(domainId);
      while (cur) {
        chain.push(cur);
        cur = cur.parentId ? domainById.get(cur.parentId) : undefined;
      }
      return chain.reverse();
    },
    [domainById],
  );

  // Adjacency for fast 1-hop lookup
  const { outboundOf, inboundOf } = useMemo(() => {
    const out = new Map<string, Edge[]>(assets.map(a => [a.id, []]));
    const inc = new Map<string, Edge[]>(assets.map(a => [a.id, []]));
    for (const edge of edges) {
      out.get(edge.source)?.push(edge);
      if (edge.target !== edge.source) {
        inc.get(edge.target)?.push(edge);
      }
    }
    return { outboundOf: out, inboundOf: inc };
  }, [assets, edges]);

  const visibility = useMemo(
    () => visibleLandscape(assets, edges, relationFilter),
    [assets, edges, relationFilter],
  );
  const permittedAsset = useCallback(
    (id: string) => !visibility.assetIds || visibility.assetIds.has(id),
    [visibility.assetIds],
  );
  const permittedEdge = useCallback(
    (edgeId: string) => !visibility.edgeIds || visibility.edgeIds.has(edgeId),
    [visibility.edgeIds],
  );

  const activeNodeId = selection?.kind === "asset" && assetById.has(selection.id) ? selection.id : null;
  const activeEdge = selection?.kind === "edge"
    ? edges.find(edge => edge.id === selection.id) ?? null
    : null;
  const selectionKey = selection ? `${selection.kind}:${selection.id}` : null;
  const spotlightNodeId = activeNodeId ?? hoveredNodeId;

  const pinnedNeighborhood = useMemo(() => {
    if (activeNodeId && permittedAsset(activeNodeId)) {
      const litNodes = new Set<string>([activeNodeId]);
      const primaryEdges = new Set<string>();
      for (const edge of outboundOf.get(activeNodeId) ?? []) {
        if (!permittedEdge(edge.id)) continue;
        litNodes.add(edge.target);
        primaryEdges.add(edge.id);
      }
      for (const edge of inboundOf.get(activeNodeId) ?? []) {
        if (!permittedEdge(edge.id)) continue;
        litNodes.add(edge.source);
        primaryEdges.add(edge.id);
      }
      return { litNodes, primaryEdges };
    }
    if (activeEdge && permittedEdge(activeEdge.id)) {
      const litNodes = new Set<string>();
      if (permittedAsset(activeEdge.source)) litNodes.add(activeEdge.source);
      if (permittedAsset(activeEdge.target)) litNodes.add(activeEdge.target);
      return { litNodes, primaryEdges: new Set([activeEdge.id]) };
    }
    return null;
  }, [activeNodeId, activeEdge, outboundOf, inboundOf, permittedAsset, permittedEdge]);

  const activeNeighborhood = useMemo(() => {
    if (pinnedNeighborhood) return pinnedNeighborhood;
    if (hoveredEdgeId && permittedEdge(hoveredEdgeId)) {
      const edge = edges.find(item => item.id === hoveredEdgeId);
      if (edge) {
        return {
          litNodes: new Set([edge.source, edge.target]),
          primaryEdges: new Set([edge.id]),
        };
      }
    }
    if (spotlightNodeId) {
      const litNodes = new Set<string>([spotlightNodeId]);
      const primaryEdges = new Set<string>();
      for (const edge of outboundOf.get(spotlightNodeId) ?? []) {
        if (!permittedEdge(edge.id)) continue;
        litNodes.add(edge.target);
        primaryEdges.add(edge.id);
      }
      for (const edge of inboundOf.get(spotlightNodeId) ?? []) {
        if (!permittedEdge(edge.id)) continue;
        litNodes.add(edge.source);
        primaryEdges.add(edge.id);
      }
      return { litNodes, primaryEdges };
    }
    return null;
  }, [pinnedNeighborhood, hoveredEdgeId, edges, spotlightNodeId, outboundOf, inboundOf, permittedEdge]);

  // Precompute edge curves & metadata for GPU surface
  const renderedEdges = useMemo<EdgeCurveData[]>(() => {
    return edges
      .map(edge => {
        const from = layout.points.get(edge.source);
        const to = layout.points.get(edge.target);
        const targetGlyph = layout.glyphs.get(edge.target);
        if (!from || !to || !targetGlyph) return null;
        const lane = laneByEdge.get(edge)!;
        const curve = buildEdgeCurveData(from, to, edge, lane, targetGlyph.symbolRadius);
        return {
          edge,
          ...curve,
          dashed: edgeKindDashed(edge.kind),
          stroke: edgeKindColor(edge.kind, scheme),
          baseAlpha: 0.42,
        };
      })
      .filter((x): x is EdgeCurveData => Boolean(x));
  }, [edges, layout, laneByEdge, scheme]);

  const renderedEdgeById = useMemo(
    () => new Map(renderedEdges.map(item => [item.edge.id, item])),
    [renderedEdges],
  );

  // Highlighted node names shown directly on the map during depth-of-field selection
  const selectionLabels = useMemo(() => {
    if (!pinnedNeighborhood) return [];
    const litAssets = [...pinnedNeighborhood.litNodes]
      .map(id => assetById.get(id))
      .filter((a): a is Asset => a !== undefined && permittedAsset(a.id))
      .sort((a, b) => {
        if (a.id === activeNodeId) return -1;
        if (b.id === activeNodeId) return 1;
        const ga = layout.glyphs.get(a.id);
        const gb = layout.glyphs.get(b.id);
        return (gb?.degree ?? 0) - (ga?.degree ?? 0) || a.id.localeCompare(b.id, "en");
      });

    const obstacles: Box[] = [];
    for (const asset of litAssets) {
      const point = layout.points.get(asset.id);
      if (!point) continue;
      const r = (layout.glyphs.get(asset.id)?.symbolRadius ?? 6) + 6;
      obstacles.push({ left: point.x - r, right: point.x + r, top: point.y - r, bottom: point.y + r });
    }

    const occupied: Box[] = [];
    const placed: Array<{ id: string; name: string; x: number; y: number; box: Box; color: string }> = [];
    for (const asset of litAssets) {
      const point = layout.points.get(asset.id);
      const glyph = layout.glyphs.get(asset.id);
      if (!point || !glyph) continue;
      const otherObstacles = obstacles.filter((_, idx) => litAssets[idx]?.id !== asset.id);
      const pos = placeAssetName(asset.name, point, glyph.symbolRadius, occupied, otherObstacles);
      occupied.push(pos.box);
      const rootId = layout.assetRootDomain.get(asset.id) ?? null;
      const palette = palettes.get(rootId) ?? palettes.get(null)!;
      placed.push({ id: asset.id, name: asset.name, ...pos, color: palette.ink });
    }
    return placed;
  }, [pinnedNeighborhood, assetById, permittedAsset, activeNodeId, layout, palettes]);

  const selectionLabelIds = useMemo(() => new Set(selectionLabels.map(lbl => lbl.id)), [selectionLabels]);

  // Union bounding box of highlighted nodes, curved edges, and in-graph selection labels
  const selectionBounds = useMemo<Box | null>(() => {
    if (!pinnedNeighborhood) return null;
    let left = Infinity;
    let right = -Infinity;
    let top = Infinity;
    let bottom = -Infinity;
    const include = (box: Box) => {
      if (box.left < left) left = box.left;
      if (box.right > right) right = box.right;
      if (box.top < top) top = box.top;
      if (box.bottom > bottom) bottom = box.bottom;
    };

    for (const id of pinnedNeighborhood.litNodes) {
      const point = layout.points.get(id);
      const glyph = layout.glyphs.get(id);
      if (!point || !glyph) continue;
      const pad = glyph.symbolRadius + (id === activeNodeId ? 8 : 5);
      include({ left: point.x - pad, right: point.x + pad, top: point.y - pad, bottom: point.y + pad });
    }
    for (const edgeId of pinnedNeighborhood.primaryEdges) {
      const rendered = renderedEdgeById.get(edgeId);
      if (rendered) include(rendered.bounds);
    }
    for (const lbl of selectionLabels) {
      include(lbl.box);
    }
    if (!Number.isFinite(left) || !Number.isFinite(top)) return null;
    return {
      left: Math.max(0, left),
      right: Math.min(ATLAS_WIDTH, right),
      top: Math.max(0, top),
      bottom: Math.min(ATLAS_HEIGHT, bottom),
    };
  }, [pinnedNeighborhood, layout.points, layout.glyphs, activeNodeId, renderedEdgeById, selectionLabels]);

  // Domain highlight state for currently selected asset
  const { currentDomainId, ancestorDomainIds } = useMemo(() => {
    const targetId = activeNodeId;
    if (!targetId) return { currentDomainId: null as string | null, ancestorDomainIds: new Set<string>() };
    const asset = assetById.get(targetId);
    const curId = asset?.domainId ?? null;
    const chain = domainPathOf(curId);
    const ancestors = new Set<string>();
    for (let i = 0; i < chain.length - 1; i++) {
      ancestors.add(chain[i].id);
    }
    return { currentDomainId: curId, ancestorDomainIds: ancestors };
  }, [activeNodeId, assetById, domainPathOf]);

  // Initialize AtlasEngine once on mount
  useEffect(() => {
    const canvas = canvasRef.current;
    const stage = stageRef.current;
    if (!canvas || !stage) return;

    const engine = new AtlasEngine({
      canvas,
      overlayEl: overlayRef.current,
      onZoomChange: nextZoom => {
        zoomRef.current = nextZoom;
        setZoomState(nextZoom);
      },
      onGpuChange: setGpuAvailable,
    });
    engineRef.current = engine;
    setGpuAvailable(engine.hasGpu);

    const syncSize = () => {
      const rect = stage.getBoundingClientRect();
      setStageSize({ width: rect.width, height: rect.height });
      engine.setViewport(rect.width, rect.height, window.devicePixelRatio || 1);
    };
    syncSize();

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(syncSize);
      ro.observe(stage);
    }

    return () => {
      ro?.disconnect();
      engine.dispose();
      engineRef.current = null;
    };
  }, []);

  // Push scene to AtlasEngine when layout, theme, or reducedMotion changes
  useEffect(() => {
    const engine = engineRef.current;
    if (!engine) return;
    engine.setOverlayElement(overlayRef.current);
    const themeTokens = readAtlasThemeTokens(rootRef.current, scheme);
    engine.setScene({
      layout,
      assets,
      edges: renderedEdges,
      palettes,
      themeTokens,
      reducedMotion,
      lensMetrics: normalizeLensMetrics(assets, lens),
    });
  }, [layout, assets, renderedEdges, palettes, scheme, reducedMotion, lens]);

  // Push highlight flags to AtlasEngine (O(N) texture update, zero geometry rebuild)
  useEffect(() => {
    const engine = engineRef.current;
    if (!engine) return;
    engine.setHighlight({
      visibleAssetIds: visibility.assetIds,
      litAssetIds: activeNeighborhood?.litNodes ?? null,
      hoveredAssetId: hoveredNodeId,
      spotlightAssetId: spotlightNodeId,
      hoveredDomainKey: hoveredDomainId,
      currentDomainId,
      ancestorDomainIds,
      visibleEdgeIds: visibility.edgeIds,
      primaryEdgeIds: activeNeighborhood?.primaryEdges ?? null,
      hasActiveNeighborhood: Boolean(activeNeighborhood),
    });
  }, [
    visibility.assetIds,
    visibility.edgeIds,
    activeNeighborhood,
    hoveredNodeId,
    spotlightNodeId,
    hoveredDomainId,
    currentDomainId,
    ancestorDomainIds,
  ]);

  // Depth-of-field camera focus: fit highlighted nodes, curves, and labels cleanly into view
  useEffect(() => {
    if (selectionKey === prevSelectionKeyRef.current && focusRevision === prevFocusRevisionRef.current) return;
    const wasFocused = prevSelectionKeyRef.current !== null;
    prevSelectionKeyRef.current = selectionKey;
    prevFocusRevisionRef.current = focusRevision;

    const engine = engineRef.current;
    if (!engine) return;

    if (!selectionKey) {
      setInspectTrail([]);
      if (wasFocused && preFocusCameraRef.current) {
        const cam = preFocusCameraRef.current;
        preFocusCameraRef.current = null;
        engine.restoreCamera(cam, true);
      }
      return;
    }

    if (!wasFocused) {
      preFocusCameraRef.current = engine.getCameraSnapshot();
    }

    if (selectionBounds) {
      const anchorX = (selectionBounds.left + selectionBounds.right) / 2 / ATLAS_WIDTH;
      setPanelAtLeft(anchorX > 0.55);
      engine.focusBox(
        selectionBounds,
        AUTO_FIT_MIN_ZOOM,
        AUTO_FIT_MAX_ZOOM,
        AUTO_FIT_VIEWPORT_FILL,
        true,
      );
    }
  }, [selectionKey, focusRevision, selectionBounds]);

  const stepZoom = useCallback((direction: 1 | -1) => {
    const engine = engineRef.current;
    if (!engine) return;
    const current = zoomRef.current;
    const next =
      direction > 0
        ? ZOOM_LEVELS.find(level => level > current + 0.0001)
        : [...ZOOM_LEVELS].reverse().find(level => level < current - 0.0001);
    if (next !== undefined) engine.setZoom(next);
  }, []);

  const resetToFit = useCallback(() => {
    preFocusCameraRef.current = null;
    if (selection) {
      onSelect(null);
    }
    engineRef.current?.fitView(true);
  }, [selection, onSelect]);

  // Wheel zoom anchored at pointer
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    function onWheel(event: WheelEvent) {
      const engine = engineRef.current;
      if (!engine || !event.deltaY) return;
      const deltaUnit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage!.clientHeight : 1;
      const delta = Math.max(-320, Math.min(320, event.deltaY * deltaUnit));
      if (zoomRef.current <= ZOOM_LEVELS[0] + 0.001 && delta > 0 && !event.ctrlKey) return;
      event.preventDefault();
      const factor = Math.exp(-delta * (event.ctrlKey ? 0.009 : 0.0025));
      engine.zoomBy(factor, { x: event.clientX, y: event.clientY });
    }
    stage.addEventListener("wheel", onWheel, { passive: false });
    return () => stage.removeEventListener("wheel", onWheel);
  }, []);

  // Global drag tracking
  useEffect(() => {
    function onPointerMove(event: PointerEvent) {
      const drag = dragRef.current;
      if (!drag) {
        setTipPos({ x: event.clientX, y: event.clientY });
        return;
      }
      if (event.pointerId !== drag.id) return;
      const totalDx = event.clientX - drag.x;
      const totalDy = event.clientY - drag.y;
      if (!drag.moved && Math.hypot(totalDx, totalDy) <= 4) return;
      if (!drag.moved) {
        drag.moved = true;
        setIsDragging(true);
        setHoveredNodeId(null);
        setHoveredEdgeId(null);
        setHoveredDomainId(null);
      }
      const stepDx = event.clientX - drag.lastX;
      const stepDy = event.clientY - drag.lastY;
      drag.lastX = event.clientX;
      drag.lastY = event.clientY;
      engineRef.current?.panBy(stepDx, stepDy);
    }
    function finishDrag(event: PointerEvent) {
      if (dragRef.current?.id !== event.pointerId) return;
      if (dragRef.current.moved && event.type === "pointerup") {
        skipClickRef.current = true;
        setTimeout(() => {
          skipClickRef.current = false;
        }, 0);
      }
      dragRef.current = null;
      setIsDragging(false);
    }
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", finishDrag);
    window.addEventListener("pointercancel", finishDrag);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", finishDrag);
      window.removeEventListener("pointercancel", finishDrag);
    };
  }, []);

  const handleStagePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.pointerType === "touch" || event.button !== 0) return;
    dragRef.current = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      lastX: event.clientX,
      lastY: event.clientY,
      moved: false,
    };
  };

  const handleStagePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (isDragging || dragRef.current?.moved) return;
    const target = event.target as Element | null;
    if (target?.closest("[data-domain-label]")) {
      setHoveredNodeId(null);
      setHoveredEdgeId(null);
      return;
    }
    const hit = engineRef.current?.hitTest(event.clientX, event.clientY) ?? null;
    if (hit?.kind === "asset") {
      setHoveredNodeId(hit.id);
      setHoveredEdgeId(null);
      setHoveredDomainId(null);
    } else if (hit?.kind === "edge") {
      setHoveredNodeId(null);
      setHoveredEdgeId(hit.id);
      setHoveredDomainId(null);
    } else if (hit?.kind === "domain") {
      setHoveredNodeId(null);
      setHoveredEdgeId(null);
      setHoveredDomainId(hit.key);
    } else {
      setHoveredNodeId(null);
      setHoveredEdgeId(null);
      setHoveredDomainId(null);
    }
  };

  const handleTouchStartEnd = (event: ReactTouchEvent<HTMLDivElement>) => {
    if (event.touches.length < 2) {
      pinchRef.current = null;
      return;
    }
    const [a, b] = [event.touches[0], event.touches[1]];
    const dist = Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
    pinchRef.current = {
      distance: dist,
      zoom: zoomRef.current,
    };
  };

  const handleTouchMove = (event: ReactTouchEvent<HTMLDivElement>) => {
    const pinch = pinchRef.current;
    const engine = engineRef.current;
    if (!pinch || !engine || event.touches.length < 2) return;
    const [a, b] = [event.touches[0], event.touches[1]];
    const cx = (a.clientX + b.clientX) / 2;
    const cy = (a.clientY + b.clientY) / 2;
    const dist = Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
    engine.setZoom((pinch.zoom * dist) / pinch.distance, { x: cx, y: cy });
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      if (selection) {
        event.preventDefault();
        onSelect(null);
      }
      return;
    }
    if (document.activeElement !== stageRef.current) return;
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      stepZoom(1);
    } else if (event.key === "-") {
      event.preventDefault();
      stepZoom(-1);
    } else if (event.key === "0") {
      event.preventDefault();
      resetToFit();
    }
  };

  const selectTarget = useCallback(
    (next: Exclude<LandscapeSelection, null>) => {
      if (next.kind === "asset" && !permittedAsset(next.id)) return;
      if (next.kind === "edge" && !permittedEdge(next.id)) return;
      if (selection?.kind === next.kind && selection.id === next.id) {
        onSelect(null);
        return;
      }
      if (selection) setInspectTrail(prev => [...prev, selection]);
      onSelect(next);
    },
    [selection, onSelect, permittedAsset, permittedEdge],
  );

  // Unified click handler: overlay labels first, then spatial GPU/CPU hit-test on canvas
  const handleStageClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (skipClickRef.current) {
      skipClickRef.current = false;
      return;
    }
    const target = event.target as Element;
    const labelTarget = target.closest<Element>("[data-domain-label]");
    if (labelTarget) {
      const domId = labelTarget.getAttribute("data-domain-label");
      if (domId === "__uncategorized__") onOpenUncategorized();
      else if (domId) onOpenDomain(domId);
      return;
    }
    const assetLabelTarget = target.closest<Element>("[data-asset-id]");
    if (assetLabelTarget) {
      const id = assetLabelTarget.getAttribute("data-asset-id");
      if (id) selectTarget({ kind: "asset", id });
      return;
    }

    const hit = engineRef.current?.hitTest(event.clientX, event.clientY) ?? null;
    if (hit?.kind === "asset") {
      selectTarget({ kind: "asset", id: hit.id });
      return;
    }
    if (hit?.kind === "edge") {
      selectTarget({ kind: "edge", id: hit.id });
      return;
    }
    if (selection) {
      onSelect(null);
    }
  };

  const screenScale = stageSize.width > 0 && stageSize.height > 0
    ? Math.min(stageSize.width / ATLAS_WIDTH, stageSize.height / ATLAS_HEIGHT) * zoom
    : 0;
  const labeledRegions = useMemo(() => {
    return layout.regions.filter(region => {
      if (region.depth === 0) return true;
      const extent = regionExtent(region);
      return Math.min(extent.width, extent.height) * screenScale >= 88;
    });
  }, [layout.regions, screenScale]);

  const hoverLabel = useMemo(() => {
    if (!hoveredNodeId || isDragging || !permittedAsset(hoveredNodeId)) return null;
    if (selectionLabelIds.has(hoveredNodeId)) return null;
    const asset = assetById.get(hoveredNodeId);
    const point = layout.points.get(hoveredNodeId);
    const glyph = layout.glyphs.get(hoveredNodeId);
    if (!asset || !point || !glyph) return null;

    const occupied: Box[] = labeledRegions.map(region => {
      const text = region.id === null ? copy.uncategorized : region.name;
      const w = Math.max(40, text.length * 16 + 24);
      return {
        left: region.label.x - w / 2,
        right: region.label.x + w / 2,
        top: region.label.y - 18,
        bottom: region.label.y + 8,
      };
    });
    for (const lbl of selectionLabels) occupied.push(lbl.box);
    const obstacles: Box[] = [];
    for (const other of assets) {
      if (other.id === asset.id) continue;
      const otherPoint = layout.points.get(other.id);
      if (!otherPoint) continue;
      const r = (layout.glyphs.get(other.id)?.symbolRadius ?? 6) + 5;
      obstacles.push({
        left: otherPoint.x - r,
        right: otherPoint.x + r,
        top: otherPoint.y - r,
        bottom: otherPoint.y + r,
      });
    }

    const placed = placeAssetName(asset.name, point, glyph.symbolRadius, occupied, obstacles);
    const rootId = layout.assetRootDomain.get(asset.id) ?? null;
    const palette = palettes.get(rootId) ?? palettes.get(null)!;
    return { id: asset.id, name: asset.name, x: placed.x, y: placed.y, color: palette.ink };
  }, [
    hoveredNodeId,
    isDragging,
    permittedAsset,
    selectionLabelIds,
    assetById,
    layout,
    labeledRegions,
    selectionLabels,
    assets,
    palettes,
    copy.uncategorized,
  ]);

  const navigateInspectBack = () => {
    const prev = inspectTrail[inspectTrail.length - 1];
    if (!prev) return;
    setInspectTrail(trail => trail.slice(0, -1));
    onSelect(prev);
    requestAnimationFrame(() => inspectNameRef.current?.focus({ preventScroll: true }));
  };

  // Hover tooltip info
  const hoveredAsset = hoveredNodeId ? assetById.get(hoveredNodeId) : null;
  const hoveredDomain = !hoveredAsset && hoveredDomainId
    ? layout.regions.find(r => (r.id ?? "__uncategorized__") === hoveredDomainId) ?? null
    : null;
  const tipDomainChain = hoveredAsset
    ? domainPathOf(hoveredAsset.domainId)
    : hoveredDomain && hoveredDomain.id
      ? domainPathOf(hoveredDomain.id)
      : [];

  const activeAsset = activeNodeId ? assetById.get(activeNodeId) ?? null : null;
  const activeAssetChain = activeAsset ? domainPathOf(activeAsset.domainId) : [];
  const assetRelationSummary = activeAsset
    ? copy.relationSummary.replace("{{total}}", String(layout.glyphs.get(activeAsset.id)?.degree ?? 0))
    : null;
  const relationGroups = activeAsset
    ? assetRelationGroups(activeAsset, { outboundOf, inboundOf })
        .map(group => ({
          ...group,
          edges: group.edges.filter(edge => permittedEdge(edge.id) && permittedAsset(group.otherId(edge))),
        }))
        .filter(group => group.edges.length > 0)
    : [];
  const hoveredEdge = hoveredEdgeId ? edges.find(edge => edge.id === hoveredEdgeId) ?? null : null;
  const hoveredEdgeSource = hoveredEdge ? assetById.get(hoveredEdge.source) : null;
  const hoveredEdgeTarget = hoveredEdge ? assetById.get(hoveredEdge.target) : null;

  return (
    <div
      ref={rootRef}
      className={styles.atlasRoot}
      data-landscape-map=""
      data-gpu={gpuAvailable ? "yes" : "no"}
    >
      <div
        ref={stageRef}
        className={`${styles.stage} ${isDragging ? styles.isDragging : ""}`}
        role="region"
        aria-label={copy.graphTitle}
        tabIndex={0}
        onPointerDown={handleStagePointerDown}
        onPointerMove={handleStagePointerMove}
        onClick={handleStageClick}
        onTouchStart={handleTouchStartEnd}
        onTouchEnd={handleTouchStartEnd}
        onTouchCancel={() => {
          pinchRef.current = null;
        }}
        onTouchMove={handleTouchMove}
        onKeyDown={handleKeyDown}
        onPointerLeave={() => {
          setHoveredNodeId(null);
          setHoveredEdgeId(null);
          setHoveredDomainId(null);
        }}
      >
        <canvas
          ref={canvasRef}
          className={styles.canvas}
          role="img"
          aria-label={copy.graphTitle}
        />

        {/* Matrix-synchronized typography & A11y label overlay */}
        <div
          ref={overlayRef}
          className={styles.overlay}
          data-active={activeNeighborhood ? "yes" : "no"}
          style={{ width: ATLAS_WIDTH, height: ATLAS_HEIGHT }}
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            className={styles.labelSvg}
            viewBox={`0 0 ${ATLAS_WIDTH} ${ATLAS_HEIGHT}`}
            aria-hidden={false}
          >
            <g className={styles.overviewDetail}>
              {labeledRegions.map((region: AtlasRegion) => {
                const key = region.id ?? "__uncategorized__";
                const palette = palettes.get(region.rootId) ?? palettes.get(null)!;
                const label = region.id === null ? copy.uncategorized : region.name;
                const child = region.depth > 0;
                return (
                  <g
                    key={key}
                    className={styles.domainLabelTarget}
                    data-domain-label={key}
                    data-depth={region.depth}
                    role="button"
                    tabIndex={0}
                    aria-label={label}
                    transform={`translate(${region.label.x.toFixed(2)} ${region.label.y.toFixed(2)})`}
                    onKeyDown={e => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        if (key === "__uncategorized__") onOpenUncategorized();
                        else onOpenDomain(key);
                      }
                    }}
                  >
                    <text
                      x={0}
                      y={0}
                      textAnchor="middle"
                      fontFamily="var(--mantine-font-family)"
                      fontSize={child ? 15 : 22}
                      fontWeight={child ? 500 : 600}
                      fill={palette.ink}
                      stroke="var(--atlas-ground)"
                      strokeWidth={child ? 3.2 : 4}
                      paintOrder="stroke"
                      strokeLinejoin="round"
                    >
                      {label}
                    </text>
                  </g>
                );
              })}
            </g>

            {selectionLabels.map(lbl => (
              <text
                key={lbl.id}
                className={styles.selectionLabel}
                data-asset-id={lbl.id}
                x={lbl.x}
                y={lbl.y}
                textAnchor="middle"
                fill={lbl.color}
                fontSize={ASSET_LABEL_FONT}
                fontWeight={lbl.id === activeNodeId ? 600 : 400}
                fontFamily="var(--mantine-font-family)"
                letterSpacing={0.12}
                paintOrder="stroke"
                stroke="var(--atlas-ground)"
                strokeWidth={3.8}
                strokeLinejoin="round"
              >
                {lbl.name}
              </text>
            ))}

            {hoverLabel && (
              <text
                className={styles.assetHoverLabel}
                data-asset-id={hoverLabel.id}
                x={hoverLabel.x}
                y={hoverLabel.y}
                textAnchor="middle"
                fill={hoverLabel.color}
                fontSize={ASSET_LABEL_FONT}
                fontFamily="var(--mantine-font-family)"
                letterSpacing={0.12}
                paintOrder="stroke"
                stroke="var(--atlas-ground)"
                strokeWidth={3.8}
                strokeLinejoin="round"
              >
                {hoverLabel.name}
              </text>
            )}
          </svg>
        </div>
      </div>

      {activeAsset ? (
        <aside
          className={`${styles.readout} ${panelAtLeft ? styles.atLeft : ""}`}
          aria-label={activeAsset.name}
        >
          <header className={styles.inspectHead}>
            {inspectTrail.length > 0 && (
              <button
                type="button"
                className={styles.inspectIconBtn}
                aria-label={copy.previousNode}
                title={copy.previousNode}
                onClick={navigateInspectBack}
              >
                <NavCollapseIcon size={16} aria-hidden />
              </button>
            )}
            <div className={styles.inspectTitleWrap}>
              <p className={styles.inspectKind}>
                {`${copy.kind[activeAsset.kind]} · ${copy.status[activeAsset.status]} · ${activeAssetChain[0]?.name ?? copy.uncategorized}`}
              </p>
              <h2 ref={inspectNameRef} className={styles.inspectName} tabIndex={-1}>
                {activeAsset.name}
              </h2>
            </div>
            <button
              type="button"
              className={styles.inspectIconBtn}
              aria-label={copy.closeInspector}
              title={copy.closeInspector}
              onClick={() => onSelect(null)}
            >
              <CloseIcon size={16} aria-hidden />
            </button>
          </header>

          <p className={styles.inspectSummary} role="status" aria-live="polite">
            {assetRelationSummary}
          </p>

          <div className={styles.inspectDomain}>
            {activeAssetChain.length > 0 ? (
              activeAssetChain.map((dom, index) => (
                <span key={dom.id}>
                  {index > 0 && " › "}
                  <button
                    type="button"
                    className={styles.inspectDomainLink}
                    onClick={() => onOpenDomain(dom.id)}
                  >
                    {dom.name}
                  </button>
                </span>
              ))
            ) : (
              <button
                type="button"
                className={styles.inspectDomainLink}
                onClick={onOpenUncategorized}
              >
                {copy.uncategorized}
              </button>
            )}
          </div>

          {activeAsset.description && (
            <p className={styles.inspectDesc}>{activeAsset.description}</p>
          )}

          <div className={styles.metricStrip}>
            {activeAsset.kind === "entity" ? (
              <>
                <span><em>{copy.calls7d}</em><strong>{activeAsset.calls7d.toLocaleString()}</strong></span>
                <span>
                  <em>{copy.rowEstimate}</em>
                  <strong>{activeAsset.rowEstimate == null ? copy.noRowEstimate : activeAsset.rowEstimate.toLocaleString()}</strong>
                </span>
              </>
            ) : (
              <>
                <span><em>{copy.runs7d}</em><strong>{activeAsset.runs7d.toLocaleString()}</strong></span>
                <span><em>{copy.rowsWritten7d}</em><strong>{activeAsset.rowsWritten7d.toLocaleString()}</strong></span>
              </>
            )}
          </div>

          {relationGroups.length === 0 ? (
            <p className={styles.inspectSummary}>{copy.noRelations}</p>
          ) : relationGroups.map(group => (
            <section key={group.title} className={styles.relationGroup}>
              <h3>{copy[group.title]}</h3>
              <ul>
                {group.edges.map(edge => {
                  const other = assetById.get(group.otherId(edge));
                  if (!other) return null;
                  return (
                    <li key={edge.id}>
                      <button
                        type="button"
                        onClick={() => selectTarget({ kind: "asset", id: other.id })}
                      >
                        <span>{other.name}</span>
                        <em>{copy.edgeKind[edge.kind]}</em>
                      </button>
                      {edge.kind === "reference" && edge.attributes.length > 0 && (
                        <p className={styles.fieldTags}>
                          {`${copy.referenceFields}: ${edge.attributes.join(", ")}`}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}

          <ConsoleLink
            className={styles.inspectOpenAsset}
            href={
              activeAsset.kind === "entity"
                ? `/console/entities/${activeAsset.id}`
                : `/console/channels/${activeAsset.id}`
            }
          >
            <span>{copy.openAsset}</span>
            <ArrowRightIcon size={13} aria-hidden />
          </ConsoleLink>
        </aside>
      ) : activeEdge ? (
        <aside
          className={`${styles.readout} ${panelAtLeft ? styles.atLeft : ""}`}
          aria-label={`${assetById.get(activeEdge.source)?.name ?? activeEdge.source} ${copy.edgeKind[activeEdge.kind]} ${assetById.get(activeEdge.target)?.name ?? activeEdge.target}`}
        >
          <header className={styles.inspectHead}>
            {inspectTrail.length > 0 && (
              <button
                type="button"
                className={styles.inspectIconBtn}
                aria-label={copy.previousNode}
                title={copy.previousNode}
                onClick={navigateInspectBack}
              >
                <NavCollapseIcon size={16} aria-hidden />
              </button>
            )}
            <div className={styles.inspectTitleWrap}>
              <p className={styles.inspectKind}>{copy.edgeKind[activeEdge.kind]}</p>
              <h2 ref={inspectNameRef} className={styles.inspectName} tabIndex={-1}>
                {`${assetById.get(activeEdge.source)?.name ?? activeEdge.source} → ${assetById.get(activeEdge.target)?.name ?? activeEdge.target}`}
              </h2>
            </div>
            <button
              type="button"
              className={styles.inspectIconBtn}
              aria-label={copy.closeInspector}
              title={copy.closeInspector}
              onClick={() => onSelect(null)}
            >
              <CloseIcon size={16} aria-hidden />
            </button>
          </header>
          {activeEdge.kind === "reference" && activeEdge.attributes.length > 0 && (
            <p className={styles.fieldTags}>
              {`${copy.referenceFields}: ${activeEdge.attributes.join(", ")}`}
            </p>
          )}
          <div className={styles.edgeActions}>
            <button type="button" onClick={() => selectTarget({ kind: "asset", id: activeEdge.source })}>
              {`${copy.focusSource}: ${assetById.get(activeEdge.source)?.name ?? activeEdge.source}`}
            </button>
            <button type="button" onClick={() => selectTarget({ kind: "asset", id: activeEdge.target })}>
              {`${copy.focusTarget}: ${assetById.get(activeEdge.target)?.name ?? activeEdge.target}`}
            </button>
          </div>
        </aside>
      ) : null}

      {(hoveredAsset || hoveredEdge || hoveredDomain) && tipPos && !isDragging && (
        <div
          className={styles.tip}
          role="tooltip"
          style={{
            left: Math.max(8, Math.min(window.innerWidth - 330, tipPos.x + 15)),
            top: tipPos.y + 90 < window.innerHeight ? tipPos.y + 16 : Math.max(8, tipPos.y - 84),
          }}
        >
          <strong>
            {hoveredAsset
              ? hoveredAsset.name
              : hoveredEdge
                ? `${hoveredEdgeSource?.name ?? hoveredEdge.source} → ${hoveredEdgeTarget?.name ?? hoveredEdge.target}`
                : hoveredDomain?.id === null
                  ? copy.uncategorized
                  : hoveredDomain?.name}
          </strong>
          <span>
            {hoveredAsset
              ? `${copy.kind[hoveredAsset.kind]} · ${copy.status[hoveredAsset.status]} · ${activityFact(hoveredAsset, copy, lens, layout.glyphs.get(hoveredAsset.id)?.degree ?? 0)}`
              : hoveredEdge
                ? hoveredEdge.kind === "reference" && hoveredEdge.attributes.length > 0
                  ? `${copy.edgeKind[hoveredEdge.kind]} · ${hoveredEdge.attributes.join(", ")}`
                  : copy.edgeKind[hoveredEdge.kind]
                : hoveredDomain
                  ? copy.layerLabel.replace("{{depth}}", String(hoveredDomain.depth + 1))
                  : ""}
          </span>
          {(tipDomainChain.length > 0 || hoveredDomain?.id === null) && (
            <p className={styles.tipDomain}>
              {tipDomainChain.length > 0
                ? tipDomainChain.map(d => d.name).join(" › ")
                : copy.uncategorized}
            </p>
          )}
        </div>
      )}

      {/* Bottom Bar: Atlas Legend + Hint + Zoom Controls */}
      <div className={styles.bottomBar} role="group" aria-label={copy.controls}>
        <div className={styles.legendGroup}>
          <span className={styles.legendItem}>
            <svg className={styles.legendIcon} width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <circle cx="7" cy="7" r="5.5" fill="var(--atlas-ground)" stroke="var(--atlas-symbol)" strokeWidth="1.2" />
              <circle cx="7" cy="7" r="3" fill="var(--atlas-symbol)" />
            </svg>
            {copy.kind.entity}
          </span>
          <span className={styles.legendItem}>
            <svg className={styles.legendIcon} width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <polygon points="7,1.5 12.5,7 7,12.5 1.5,7" fill="var(--atlas-symbol)" />
            </svg>
            {copy.kind.channel}
          </span>
          {(["write", "read", "reference", "call"] as const).map(kind => (
            <span key={kind} className={styles.legendItem}>
              <svg className={styles.legendIcon} width="20" height="10" viewBox="0 0 20 10" aria-hidden="true">
                <path
                  d="M1 8q9-9 18-2"
                  fill="none"
                  stroke={edgeKindColor(kind, scheme)}
                  strokeWidth="1.5"
                  strokeDasharray={edgeKindDashed(kind) ? "3 2" : undefined}
                />
              </svg>
              {copy.edgeKind[kind]}
            </span>
          ))}
          {lens !== "lineage" && (
            <>
              <span className={styles.legendItem}>
                <svg className={styles.legendIcon} width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
                  <circle cx="7" cy="7" r="5.5" fill="none" stroke="var(--atlas-active)" strokeWidth="1.4" />
                </svg>
                {copy.legendHot}
              </span>
              <span className={`${styles.legendItem} ${styles.legendCold}`}>
                <svg className={styles.legendIcon} width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
                  <circle cx="7" cy="7" r="4" fill="var(--atlas-symbol)" opacity="0.35" />
                </svg>
                {copy.legendCold}
              </span>
            </>
          )}
          <span className={styles.legendItem}>
            <svg className={styles.legendIcon} width="20" height="12" viewBox="0 0 20 12" aria-hidden="true">
              <ellipse cx="10" cy="6" rx="8.5" ry="4.8" fill="var(--atlas-curve)" fillOpacity="0.1" stroke="var(--atlas-curve)" strokeWidth="0.9" />
              <ellipse cx="10" cy="6" rx="4.8" ry="2.6" fill="var(--atlas-curve)" fillOpacity="0.1" stroke="var(--atlas-curve)" strokeWidth="0.9" />
            </svg>
            {copy.openDomain}
          </span>
        </div>

        <span className={styles.mapHint}>{copy.mapHint}</span>

        <div className={styles.zoomSet}>
          <button
            type="button"
            className={styles.zoomBtn}
            aria-label={copy.zoomOut}
            title={copy.zoomOut}
            disabled={zoom <= ZOOM_LEVELS[0] + 0.001}
            onClick={() => stepZoom(-1)}
          >
            <ZoomOutIcon size={14} aria-hidden />
          </button>
          <output className={styles.zoomOutput} aria-label={copy.controls}>
            {`${Math.round(zoom * 100)}%`}
          </output>
          <button
            type="button"
            className={styles.zoomBtn}
            aria-label={copy.zoomIn}
            title={copy.zoomIn}
            disabled={zoom >= ZOOM_LEVELS[ZOOM_LEVELS.length - 1] - 0.001}
            onClick={() => stepZoom(1)}
          >
            <ZoomInIcon size={14} aria-hidden />
          </button>
          <button
            type="button"
            className={styles.zoomBtn}
            aria-label={copy.fitView}
            title={copy.fitView}
            disabled={Math.abs(zoom - 1) < 0.001 && !selection}
            onClick={resetToFit}
          >
            <FitViewIcon size={14} aria-hidden />
          </button>
        </div>
      </div>
    </div>
  );
}
