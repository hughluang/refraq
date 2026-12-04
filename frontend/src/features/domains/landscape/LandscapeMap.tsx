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
import { relationLanes } from "./relationLanes";
import type { Asset, Domain, Edge, LandscapeCopy, LandscapeData } from "./types";
import { useLandscapeLayout } from "./useLandscapeLayout";
import styles from "./LandscapeMap.module.css";

type MapProps = LandscapeData & {
  copy: LandscapeCopy;
  crossOnly: boolean;
  focusRevision: number;
  selectedId: string | null;
  selectedEdge: Edge | null;
  onSelect: (id: string | null) => void;
  onSelectEdge: (edge: Edge | null) => void;
  onOpenDomain: (id: string) => void;
  onOpenUncategorized: () => void;
};

type Box = { left: number; right: number; top: number; bottom: number };

const ZOOM_LEVELS = [0.5, 0.75, 1, 1.5, 2, 3, 4, 6];
const AUTO_FIT_MIN_ZOOM = ZOOM_LEVELS[0];
const AUTO_FIT_MAX_ZOOM = 3;
const AUTO_FIT_VIEWPORT_FILL = 0.8;

function variation(id: string, channel: string): number {
  let value = 2166136261;
  const str = `${id}/${channel}`;
  for (let i = 0; i < str.length; i++) {
    value = Math.imul(value ^ str.charCodeAt(i), 16777619);
  }
  value = Math.imul(value ^ (value >>> 16), 0x45d9f3b);
  return ((value ^ (value >>> 16)) >>> 0) / 4294967296;
}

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

function buildEdgeCurve(
  from: { x: number; y: number },
  to: { x: number; y: number },
  edge: Edge,
  lane: number,
  isCross: boolean,
  targetRadius: number,
) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);

  if (length < 1e-4) {
    // Self-loop
    const r = targetRadius + 14 + Math.abs(lane) * 10;
    const dir = lane < 0 ? -1 : 1;
    const p0 = { x: from.x, y: from.y - targetRadius * 0.7 };
    const c1 = { x: from.x - r * 1.4, y: from.y - r * 1.8 * dir };
    const c2 = { x: from.x + r * 1.4, y: from.y - r * 1.8 * dir };
    const p3 = { x: from.x + 2, y: from.y - targetRadius * 0.7 };
    const d = `M ${p0.x.toFixed(2)},${p0.y.toFixed(2)} C ${c1.x.toFixed(2)},${c1.y.toFixed(2)} ${c2.x.toFixed(2)},${c2.y.toFixed(2)} ${p3.x.toFixed(2)},${p3.y.toFixed(2)}`;
    return { d, bounds: cubicBox(p0, c1, c2, p3) };
  }

  const sign = isCross
    ? (from.x < ATLAS_WIDTH * 0.5 ? -1 : 1)
    : (variation(edge.id, "dir") < 0.5 ? -1 : 1);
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
  const d = `M${from.x.toFixed(2)},${from.y.toFixed(2)}C${c1.x.toFixed(2)},${c1.y.toFixed(2)} ${c2.x.toFixed(2)},${c2.y.toFixed(2)} ${to.x.toFixed(2)},${to.y.toFixed(2)}`;
  return { d, bounds: cubicBox(from, c1, c2, to) };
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
  crossOnly,
  focusRevision,
  selectedId,
  selectedEdge,
  onSelect,
  onSelectEdge,
  onOpenDomain,
  onOpenUncategorized,
}: MapProps & { layout: AtlasLayoutResult }) {
  const scheme = useComputedColorScheme("light");
  const reducedMotion = useReducedMotion(false, { getInitialValueInEffect: false });

  const stageRef = useRef<HTMLDivElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const inspectNameRef = useRef<HTMLHeadingElement>(null);

  const [zoom, setZoomState] = useState(1);
  const zoomRef = useRef(1);
  zoomRef.current = zoom;

  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [hoveredDomainId, setHoveredDomainId] = useState<string | null>(null);
  const [tipPos, setTipPos] = useState<{ x: number; y: number } | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const [inspectTrail, setInspectTrail] = useState<string[]>([]);
  const [panelAtLeft, setPanelAtLeft] = useState(false);

  const dragRef = useRef<{
    id: number;
    x: number;
    y: number;
    left: number;
    top: number;
    moved: boolean;
  } | null>(null);
  const skipClickRef = useRef(false);
  const pinchRef = useRef<{
    distance: number;
    zoom: number;
    anchor: { x: number; y: number };
  } | null>(null);
  const cameraAnimRef = useRef<number>(0);
  const preFocusCameraRef = useRef<{
    zoom: number;
    cx: number;
    cy: number;
  } | null>(null);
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

  const permittedAsset = useCallback(
    (id: string) => !crossOnly || layout.crossAssetIds.has(id),
    [crossOnly, layout.crossAssetIds],
  );
  const permittedEdge = useCallback(
    (edgeId: string) => !crossOnly || layout.crossEdgeIds.has(edgeId),
    [crossOnly, layout.crossEdgeIds],
  );

  // Active inspection target: pinned selection takes priority over hover for spotlighting
  const activeNodeId = selectedId && assetById.has(selectedId) ? selectedId : null;
  const activeEdge = !activeNodeId && selectedEdge ? selectedEdge : null;
  const spotlightNodeId = activeNodeId ?? (!activeEdge ? hoveredNodeId : null);

  const pinnedNeighborhood = useMemo(() => {
    if (activeNodeId) {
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
    if (activeEdge) {
      return {
        litNodes: new Set<string>([activeEdge.source, activeEdge.target]),
        primaryEdges: new Set<string>([activeEdge.id]),
      };
    }
    return null;
  }, [activeNodeId, activeEdge, outboundOf, inboundOf, permittedEdge]);

  const activeNeighborhood = useMemo(() => {
    if (pinnedNeighborhood) return pinnedNeighborhood;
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
  }, [pinnedNeighborhood, spotlightNodeId, outboundOf, inboundOf, permittedEdge]);

  // Precompute rendered curves and node colors
  const renderedEdges = useMemo(() => {
    return edges.map(edge => {
      const from = layout.points.get(edge.source);
      const to = layout.points.get(edge.target);
      const targetGlyph = layout.glyphs.get(edge.target);
      if (!from || !to || !targetGlyph) return null;
      const isCross = layout.crossEdgeIds.has(edge.id);
      const lane = laneByEdge.get(edge)!;
      const { d, bounds } = buildEdgeCurve(from, to, edge, lane, isCross, targetGlyph.symbolRadius);
      const rootId = layout.assetRootDomain.get(edge.source) ?? null;
      const palette = palettes.get(rootId) ?? palettes.get(null)!;
      const toneIdx = Math.floor(variation(edge.source, "tint") * 5);
      const stroke = isCross ? "var(--atlas-active)" : palette.tones[toneIdx];
      const baseAlpha = isCross ? 0.56 : 0.24 + variation(edge.id, "size") * 0.22;
      return { edge, d, bounds, isCross, stroke, baseAlpha };
    }).filter((x): x is NonNullable<typeof x> => Boolean(x));
  }, [edges, layout, laneByEdge, palettes]);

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
        return (gb?.crossCount ?? 0) - (ga?.crossCount ?? 0) || (gb?.degree ?? 0) - (ga?.degree ?? 0) || a.id.localeCompare(b.id, "en");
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

  // Domain highlight classes for currently selected asset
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

  // Apply zoom anchored at viewport coordinates
  const applyZoom = useCallback(
    (nextZoom: number, point?: { x: number; y: number }, anchor?: { x: number; y: number }) => {
      const stage = stageRef.current;
      const sheet = sheetRef.current;
      const clamped = Math.min(ZOOM_LEVELS[ZOOM_LEVELS.length - 1], Math.max(ZOOM_LEVELS[0], nextZoom));
      if (!stage || !sheet) {
        setZoomState(clamped);
        return;
      }
      const stageRect = stage.getBoundingClientRect();
      const targetPoint = point ?? {
        x: stageRect.left + stage.clientWidth / 2,
        y: stageRect.top + stage.clientHeight / 2,
      };
      const sheetRectBefore = sheet.getBoundingClientRect();
      const targetAnchor = anchor ?? {
        x: sheetRectBefore.width ? (targetPoint.x - sheetRectBefore.left) / sheetRectBefore.width : 0.5,
        y: sheetRectBefore.height ? (targetPoint.y - sheetRectBefore.top) / sheetRectBefore.height : 0.5,
      };

      sheet.style.width = `${100 * clamped}%`;
      setZoomState(clamped);
      zoomRef.current = clamped;

      const sheetRectAfter = sheet.getBoundingClientRect();
      stage.scrollLeft += sheetRectAfter.left + targetAnchor.x * sheetRectAfter.width - targetPoint.x;
      stage.scrollTop += sheetRectAfter.top + targetAnchor.y * sheetRectAfter.height - targetPoint.y;
    },
    [],
  );

  // Smooth camera transition to focus point or back to home
  const animateCameraTo = useCallback(
    (targetZoom: number, targetAnchorX: number, targetAnchorY: number) => {
      cancelAnimationFrame(cameraAnimRef.current);
      const stage = stageRef.current;
      const sheet = sheetRef.current;
      if (!stage || !sheet) return;

      if (reducedMotion) {
        sheet.style.width = `${100 * targetZoom}%`;
        setZoomState(targetZoom);
        zoomRef.current = targetZoom;
        const rect = sheet.getBoundingClientRect();
        const sRect = stage.getBoundingClientRect();
        stage.scrollLeft += rect.left + targetAnchorX * rect.width - (sRect.left + stage.clientWidth / 2);
        stage.scrollTop += rect.top + targetAnchorY * rect.height - (sRect.top + stage.clientHeight / 2);
        return;
      }

      const startZoom = zoomRef.current;
      const sRect = stage.getBoundingClientRect();
      const startSheetRect = sheet.getBoundingClientRect();
      const startCenterX = startSheetRect.width
        ? (sRect.left + stage.clientWidth / 2 - startSheetRect.left) / startSheetRect.width
        : 0.5;
      const startCenterY = startSheetRect.height
        ? (sRect.top + stage.clientHeight / 2 - startSheetRect.top) / startSheetRect.height
        : 0.5;

      const started = performance.now();
      const duration = 360;

      function step(now: number) {
        const t = Math.min(1, (now - started) / duration);
        const eased = 1 - (1 - t) ** 3;
        const z = startZoom + (targetZoom - startZoom) * eased;
        const ax = startCenterX + (targetAnchorX - startCenterX) * eased;
        const ay = startCenterY + (targetAnchorY - startCenterY) * eased;
        const st = stageRef.current;
        const sh = sheetRef.current;
        if (!st || !sh) return;
        sh.style.width = `${100 * z}%`;
        setZoomState(z);
        zoomRef.current = z;
        const shRect = sh.getBoundingClientRect();
        const stRect = st.getBoundingClientRect();
        st.scrollLeft += shRect.left + ax * shRect.width - (stRect.left + st.clientWidth / 2);
        st.scrollTop += shRect.top + ay * shRect.height - (stRect.top + st.clientHeight / 2);
        if (t < 1) {
          cameraAnimRef.current = requestAnimationFrame(step);
        } else {
          cameraAnimRef.current = 0;
        }
      }

      cameraAnimRef.current = requestAnimationFrame(step);
    },
    [reducedMotion],
  );

  // Depth-of-field camera focus: fit highlighted nodes, curves, and labels cleanly into view
  useEffect(() => {
    const selectionKey = activeNodeId ? `n:${activeNodeId}` : activeEdge ? `e:${activeEdge.id}` : null;
    if (selectionKey === prevSelectionKeyRef.current && focusRevision === prevFocusRevisionRef.current) return;
    const wasFocused = prevSelectionKeyRef.current !== null;
    prevSelectionKeyRef.current = selectionKey;
    prevFocusRevisionRef.current = focusRevision;

    const stage = stageRef.current;
    const sheet = sheetRef.current;
    if (!stage || !sheet) return;

    if (!selectionKey) {
      setInspectTrail([]);
      if (wasFocused && preFocusCameraRef.current) {
        const cam = preFocusCameraRef.current;
        preFocusCameraRef.current = null;
        animateCameraTo(cam.zoom, cam.cx, cam.cy);
      }
      return;
    }

    if (!wasFocused) {
      const sRect = stage.getBoundingClientRect();
      const shRect = sheet.getBoundingClientRect();
      preFocusCameraRef.current = {
        zoom: zoomRef.current,
        cx: shRect.width ? (sRect.left + stage.clientWidth / 2 - shRect.left) / shRect.width : 0.5,
        cy: shRect.height ? (sRect.top + stage.clientHeight / 2 - shRect.top) / shRect.height : 0.5,
      };
    }

    if (selectionBounds) {
      const boxW = Math.max(1, selectionBounds.right - selectionBounds.left);
      const boxH = Math.max(1, selectionBounds.bottom - selectionBounds.top);
      const anchorX = (selectionBounds.left + selectionBounds.right) / 2 / ATLAS_WIDTH;
      const anchorY = (selectionBounds.top + selectionBounds.bottom) / 2 / ATLAS_HEIGHT;
      setPanelAtLeft(anchorX > 0.55);

      let targetZoom = 1.55;
      if (stage.clientWidth > 0 && stage.clientHeight > 0) {
        const pxPerUnit = stage.clientWidth / ATLAS_WIDTH;
        const zoomX = (stage.clientWidth * AUTO_FIT_VIEWPORT_FILL) / (boxW * pxPerUnit);
        const zoomY = (stage.clientHeight * AUTO_FIT_VIEWPORT_FILL) / (boxH * pxPerUnit);
        targetZoom = Math.min(AUTO_FIT_MAX_ZOOM, Math.max(AUTO_FIT_MIN_ZOOM, Math.min(zoomX, zoomY)));
      }
      animateCameraTo(targetZoom, anchorX, anchorY);
    }
  }, [activeNodeId, activeEdge, focusRevision, selectionBounds, animateCameraTo]);

  useEffect(() => {
    return () => cancelAnimationFrame(cameraAnimRef.current);
  }, []);

  const stepZoom = useCallback(
    (direction: 1 | -1) => {
      const current = zoomRef.current;
      const next =
        direction > 0
          ? ZOOM_LEVELS.find(level => level > current + 0.0001)
          : [...ZOOM_LEVELS].reverse().find(level => level < current - 0.0001);
      if (next !== undefined) applyZoom(next);
    },
    [applyZoom],
  );

  const resetToFit = useCallback(() => {
    preFocusCameraRef.current = null;
    if (activeNodeId || activeEdge) {
      onSelect(null);
      onSelectEdge(null);
    }
    animateCameraTo(1, 0.5, 0.5);
  }, [activeNodeId, activeEdge, onSelect, onSelectEdge, animateCameraTo]);

  // Wheel zoom anchored at pointer
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    function onWheel(event: WheelEvent) {
      if (!event.deltaY) return;
      const deltaUnit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage!.clientHeight : 1;
      const delta = Math.max(-320, Math.min(320, event.deltaY * deltaUnit));
      if (zoomRef.current <= ZOOM_LEVELS[0] + 0.001 && delta > 0 && !event.ctrlKey) return;
      event.preventDefault();
      const factor = Math.exp(-delta * (event.ctrlKey ? 0.009 : 0.0025));
      applyZoom(zoomRef.current * factor, { x: event.clientX, y: event.clientY });
    }
    stage.addEventListener("wheel", onWheel, { passive: false });
    return () => stage.removeEventListener("wheel", onWheel);
  }, [applyZoom]);

  // Global drag tracking
  useEffect(() => {
    function onPointerMove(event: PointerEvent) {
      const drag = dragRef.current;
      if (!drag) {
        setTipPos({ x: event.clientX, y: event.clientY });
        return;
      }
      if (event.pointerId !== drag.id) return;
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) <= 4) return;
      if (!drag.moved) {
        drag.moved = true;
        setIsDragging(true);
        setHoveredNodeId(null);
        setHoveredDomainId(null);
      }
      const stage = stageRef.current;
      if (stage) {
        stage.scrollLeft = drag.left - dx;
        stage.scrollTop = drag.top - dy;
      }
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
    if (zoomRef.current <= 1 || event.pointerType === "touch" || event.button !== 0) return;
    const stage = stageRef.current;
    if (!stage) return;
    dragRef.current = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      left: stage.scrollLeft,
      top: stage.scrollTop,
      moved: false,
    };
  };

  const handleTouchStartEnd = (event: ReactTouchEvent<HTMLDivElement>) => {
    if (event.touches.length < 2 || !sheetRef.current) {
      pinchRef.current = null;
      return;
    }
    const [a, b] = [event.touches[0], event.touches[1]];
    const cx = (a.clientX + b.clientX) / 2;
    const cy = (a.clientY + b.clientY) / 2;
    const dist = Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
    const rect = sheetRef.current.getBoundingClientRect();
    pinchRef.current = {
      distance: dist,
      zoom: zoomRef.current,
      anchor: {
        x: rect.width ? (cx - rect.left) / rect.width : 0.5,
        y: rect.height ? (cy - rect.top) / rect.height : 0.5,
      },
    };
  };

  const handleTouchMove = (event: ReactTouchEvent<HTMLDivElement>) => {
    const pinch = pinchRef.current;
    if (!pinch || event.touches.length < 2) return;
    const [a, b] = [event.touches[0], event.touches[1]];
    const cx = (a.clientX + b.clientX) / 2;
    const cy = (a.clientY + b.clientY) / 2;
    const dist = Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
    applyZoom((pinch.zoom * dist) / pinch.distance, { x: cx, y: cy }, pinch.anchor);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      if (activeNodeId || activeEdge) {
        event.preventDefault();
        onSelect(null);
        onSelectEdge(null);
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

  // Click delegation on SVG canvas
  const handleSvgClick = (event: ReactMouseEvent<SVGSVGElement>) => {
    if (skipClickRef.current) {
      skipClickRef.current = false;
      return;
    }
    const target = event.target as Element;
    const labelTarget = target.closest<SVGElement>("[data-domain-label]");
    if (labelTarget) {
      const domId = labelTarget.getAttribute("data-domain-label");
      if (domId === "__uncategorized__") onOpenUncategorized();
      else if (domId) onOpenDomain(domId);
      return;
    }
    const nodeTarget = target.closest<SVGElement>("[data-asset-id]");
    if (nodeTarget) {
      const id = nodeTarget.getAttribute("data-asset-id");
      if (id && permittedAsset(id)) {
        if (id === activeNodeId) {
          onSelect(null);
        } else {
          if (activeNodeId) {
            setInspectTrail(prev => [...prev, activeNodeId]);
          }
          onSelectEdge(null);
          onSelect(id);
        }
      }
      return;
    }
    const edgeTarget = target.closest<SVGElement>("[data-edge-id]");
    if (edgeTarget) {
      const id = edgeTarget.getAttribute("data-edge-id");
      const found = edges.find(e => e.id === id);
      if (found && permittedEdge(found.id)) {
        onSelect(null);
        onSelectEdge(activeEdge?.id === found.id ? null : found);
      }
      return;
    }
    // Clicking blank background or domain region clears active perspective
    if (activeNodeId || activeEdge) {
      onSelect(null);
      onSelectEdge(null);
    }
  };

  const { rootRegions, bridgeCallout } = useMemo(() => {
    const roots = layout.regions.filter(r => r.depth === 0);
    const bridgeId = layout.bridgeId;
    const bridgePos = bridgeId ? layout.points.get(bridgeId) : undefined;
    const bridgeAsset = bridgeId ? assetById.get(bridgeId) : undefined;
    const bridgeGlyph = bridgeId ? layout.glyphs.get(bridgeId) : undefined;
    let callout: {
      asset: Asset;
      x: number;
      y: number;
      crossCount: number;
      crossTotal: number;
      flipRight: boolean;
    } | null = null;

    if (bridgeId && bridgePos && bridgeAsset && bridgeGlyph && layout.crossEdgeIds.size > 0 && permittedAsset(bridgeId)) {
      callout = {
        asset: bridgeAsset,
        x: bridgePos.x,
        y: bridgePos.y,
        crossCount: bridgeGlyph.crossCount,
        crossTotal: layout.crossEdgeIds.size,
        flipRight: bridgePos.x < ATLAS_WIDTH * 0.3,
      };
    }

    return { rootRegions: roots, bridgeCallout: callout };
  }, [layout, assetById, permittedAsset]);

  const hoverLabel = useMemo(() => {
    if (!hoveredNodeId || isDragging || !permittedAsset(hoveredNodeId)) return null;
    if (selectionLabelIds.has(hoveredNodeId)) return null;
    if (!pinnedNeighborhood && bridgeCallout?.asset.id === hoveredNodeId) return null;
    const asset = assetById.get(hoveredNodeId);
    const point = layout.points.get(hoveredNodeId);
    const glyph = layout.glyphs.get(hoveredNodeId);
    if (!asset || !point || !glyph) return null;

    const occupied: Box[] = rootRegions.map(region => {
      const text = region.id === null ? copy.uncategorized : region.name;
      const w = Math.max(40, text.length * 16 + 24);
      return {
        left: region.label.x - w / 2,
        right: region.label.x + w / 2,
        top: region.label.y - 18,
        bottom: region.label.y + 8,
      };
    });
    if (bridgeCallout) {
      const span = bridgeCallout.flipRight
        ? { left: bridgeCallout.x + 28, right: bridgeCallout.x + 220 }
        : { left: bridgeCallout.x - 220, right: bridgeCallout.x - 28 };
      occupied.push({ ...span, top: bridgeCallout.y - 84, bottom: bridgeCallout.y - 12 });
    }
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
    pinnedNeighborhood,
    bridgeCallout,
    assetById,
    layout,
    rootRegions,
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
  let assetRelationSummary: string | null = null;
  if (activeAsset) {
    const glyph = layout.glyphs.get(activeAsset.id)!;
    assetRelationSummary = glyph.crossCount > 0
      ? copy.crossRelationSummary
          .replace("{{total}}", String(glyph.degree))
          .replace("{{cross}}", String(glyph.crossCount))
      : copy.relationSummary.replace("{{total}}", String(glyph.degree));
  }

  return (
    <div className={styles.atlasRoot} data-landscape-map="">
      <div
        ref={stageRef}
        className={`${styles.stage} ${zoom > 1 ? styles.isZoomed : ""} ${isDragging ? styles.isDragging : ""}`}
        role="region"
        aria-label={copy.graphTitle}
        tabIndex={0}
        onPointerDown={handleStagePointerDown}
        onTouchStart={handleTouchStartEnd}
        onTouchEnd={handleTouchStartEnd}
        onTouchCancel={() => {
          pinchRef.current = null;
        }}
        onTouchMove={handleTouchMove}
        onKeyDown={handleKeyDown}
        onPointerLeave={() => {
          setHoveredNodeId(null);
          setHoveredDomainId(null);
        }}
      >
        <div ref={sheetRef} className={styles.sheet} style={{ width: `${100 * zoom}%` }}>
          <svg
            xmlns="http://www.w3.org/2000/svg"
            className={styles.atlas}
            viewBox={`0 0 ${ATLAS_WIDTH} ${ATLAS_HEIGHT}`}
            role="img"
            aria-label={copy.graphTitle}
            onClick={handleSvgClick}
          >
            <g
              className={styles.network}
              data-active={activeNeighborhood ? "yes" : "no"}
            >
              {/* Layer 1: Nested smooth B-spline domain territories */}
              <g className="atlas-domains">
                {layout.regions.map(region => {
                  const key = region.id ?? "__uncategorized__";
                  const palette = palettes.get(region.rootId) ?? palettes.get(null)!;
                  const isCurrent = region.id !== null && region.id === currentDomainId;
                  const isAncestor = region.id !== null && ancestorDomainIds.has(region.id);
                  const domLabel = region.id === null ? copy.uncategorized : region.name;
                  return (
                    <path
                      key={key}
                      className={`${styles.businessDomain} ${isCurrent ? styles.isCurrentDomain : ""} ${isAncestor ? styles.isAncestorDomain : ""}`}
                      data-domain-id={key}
                      aria-label={domLabel}
                      d={region.path}
                      fill={palette.field}
                      stroke={palette.field}
                      fillOpacity={region.depth === 0 ? "var(--atlas-root-wash)" : "var(--atlas-domain-wash)"}
                      strokeOpacity={region.depth === 0 ? 0.38 : 0.48}
                      strokeWidth={region.depth === 0 ? 1.25 : 1}
                      strokeLinejoin="round"
                      onPointerEnter={() => {
                        if (!isDragging) setHoveredDomainId(key);
                      }}
                      onPointerLeave={() => {
                        setHoveredDomainId(prev => (prev === key ? null : prev));
                      }}
                    />
                  );
                })}
              </g>

              {/* Layer 2: Organic Bezier relation curves + active flow pulses */}
              <g className="atlas-curves">
                {renderedEdges.map(({ edge, d, isCross, stroke, baseAlpha }) => {
                  const visible = permittedEdge(edge.id);
                  const isPrimary = activeNeighborhood?.primaryEdges.has(edge.id) ?? false;
                  const isDimmed = Boolean(activeNeighborhood) && visible && !isPrimary;
                  const cls = [
                    styles.edgeGroup,
                    !visible ? styles.outOfView : "",
                    isDimmed ? styles.dimmed : "",
                    isPrimary ? styles.primary : "",
                  ]
                    .filter(Boolean)
                    .join(" ");
                  return (
                    <g
                      key={edge.id}
                      className={cls}
                      data-edge-id={edge.id}
                      role="button"
                      tabIndex={visible ? 0 : -1}
                      aria-label={`${assetById.get(edge.source)?.name ?? ""} ${copy.verb[edge.kind]} ${assetById.get(edge.target)?.name ?? ""}`}
                    >
                      <path className={styles.edgeHit} d={d} />
                      <path
                        className={styles.edgePath}
                        d={d}
                        stroke={stroke}
                        strokeWidth={isCross ? 1.45 : 1.05}
                        strokeOpacity={baseAlpha}
                      />
                    </g>
                  );
                })}
                {!reducedMotion && activeNeighborhood && (
                  <g className={styles.flow} aria-hidden="true">
                    {renderedEdges
                      .filter(({ edge }) => activeNeighborhood.primaryEdges.has(edge.id))
                      .map(({ edge, d }, index) => (
                        <path
                          key={edge.id}
                          d={d}
                          pathLength={1}
                          style={{ animationDelay: `${(-index * 0.33).toFixed(2)}s` }}
                        />
                      ))}
                  </g>
                )}
              </g>

              {/* Layer 3: Entity (double-ring circle) & Channel (diamond) glyphs */}
              <g className="atlas-nodes">
                {assets.map(asset => {
                  const pos = layout.points.get(asset.id);
                  const glyph = layout.glyphs.get(asset.id);
                  if (!pos || !glyph) return null;
                  const visible = permittedAsset(asset.id);
                  const lit = activeNeighborhood ? activeNeighborhood.litNodes.has(asset.id) : true;
                  const isDimmed = Boolean(activeNeighborhood) && visible && !lit;
                  const isHovered = hoveredNodeId === asset.id;
                  const rootId = layout.assetRootDomain.get(asset.id) ?? null;
                  const palette = palettes.get(rootId) ?? palettes.get(null)!;
                  const isBridge = asset.id === layout.bridgeId;
                  const tone = isBridge
                    ? "var(--atlas-active)"
                    : palette.tones[Math.floor(variation(asset.id, "tint") * 5)];
                  const r = glyph.symbolRadius;
                  const cls = [
                    styles.assetNode,
                    !visible ? styles.outOfView : "",
                    isDimmed ? styles.dimmed : "",
                    isHovered ? styles.isHovered : "",
                  ]
                    .filter(Boolean)
                    .join(" ");

                  return (
                    <g
                      key={asset.id}
                      className={cls}
                      data-asset-id={asset.id}
                      role="button"
                      tabIndex={visible ? 0 : -1}
                      aria-label={`${asset.name} · ${copy.kind[asset.kind]}`}
                      aria-pressed={activeNodeId === asset.id}
                      onPointerEnter={() => {
                        if (!isDragging && visible) {
                          setHoveredNodeId(asset.id);
                          setHoveredDomainId(null);
                        }
                      }}
                      onPointerLeave={() => {
                        setHoveredNodeId(prev => (prev === asset.id ? null : prev));
                      }}
                    >
                      <circle cx={pos.x} cy={pos.y} r={Math.max(9, r + 4)} fill="transparent" />
                      <circle className={styles.keyRing} cx={pos.x} cy={pos.y} r={r + 6.5} />
                      {glyph.crossCount > 0 && (
                        <circle
                          cx={pos.x}
                          cy={pos.y}
                          r={r + 4.2}
                          fill="none"
                          stroke="var(--atlas-active)"
                          strokeWidth={isBridge ? 1.75 : 0.95}
                          strokeOpacity={0.95}
                        />
                      )}
                      {asset.kind === "entity" ? (
                        <>
                          <circle
                            cx={pos.x}
                            cy={pos.y}
                            r={r + 1.4}
                            fill="var(--atlas-ground)"
                            stroke={tone}
                            strokeWidth={0.9}
                          />
                          <circle cx={pos.x} cy={pos.y} r={Math.max(2, r - 1)} fill={tone} />
                          <circle cx={pos.x} cy={pos.y} r={Math.max(1.2, r * 0.28)} fill="var(--atlas-ground)" />
                        </>
                      ) : (
                        <>
                          <polygon
                            points={`${pos.x},${pos.y - (r + 1.8)} ${pos.x + (r + 1.8)},${pos.y} ${pos.x},${pos.y + (r + 1.8)} ${pos.x - (r + 1.8)},${pos.y}`}
                            fill="var(--atlas-ground)"
                            stroke={tone}
                            strokeWidth={0.9}
                          />
                          <polygon
                            points={`${pos.x},${pos.y - Math.max(2, r - 0.8)} ${pos.x + Math.max(2, r - 0.8)},${pos.y} ${pos.x},${pos.y + Math.max(2, r - 0.8)} ${pos.x - Math.max(2, r - 0.8)},${pos.y}`}
                            fill={tone}
                          />
                        </>
                      )}
                    </g>
                  );
                })}
              </g>

              {/* Layer 4: Domain titles and the bridge callout. Asset names stay hidden until hover. */}
              <g className={styles.overviewDetail}>
                {rootRegions.map((region: AtlasRegion) => {
                  const key = region.id ?? "__uncategorized__";
                  const palette = palettes.get(region.rootId) ?? palettes.get(null)!;
                  const label = region.id === null ? copy.uncategorized : region.name;
                  return (
                    <g
                      key={key}
                      className={styles.domainLabelTarget}
                      data-domain-label={key}
                      role="button"
                      tabIndex={0}
                      aria-label={label}
                      transform={`translate(${region.label.x.toFixed(2)} ${region.label.y.toFixed(2)})`}
                    >
                      <text
                        x={0}
                        y={0}
                        textAnchor="middle"
                        fontFamily="var(--atlas-serif)"
                        fontSize={22}
                        fontWeight={700}
                        fill={palette.ink}
                        stroke="var(--atlas-ground)"
                        strokeWidth={4}
                        paintOrder="stroke"
                        strokeLinejoin="round"
                      >
                        {label}
                      </text>
                    </g>
                  );
                })}

                {bridgeCallout && (
                  <g
                    className={styles.domainLabelTarget}
                    data-asset-id={bridgeCallout.asset.id}
                    transform={`translate(${bridgeCallout.x.toFixed(2)} ${bridgeCallout.y.toFixed(2)})`}
                  >
                    <path
                      d={bridgeCallout.flipRight ? "M12,-20l14,-34h16" : "M-12,-20l-14,-34h-16"}
                      stroke="var(--atlas-active)"
                      fill="none"
                      strokeWidth={1.1}
                    />
                    <text
                      x={bridgeCallout.flipRight ? 46 : -46}
                      y={-52}
                      textAnchor={bridgeCallout.flipRight ? "start" : "end"}
                      fontFamily="var(--atlas-serif)"
                      fontSize={21}
                      fontWeight={700}
                      fill="var(--atlas-ink)"
                      stroke="var(--atlas-ground)"
                      strokeWidth={3.8}
                      paintOrder="stroke"
                      strokeLinejoin="round"
                    >
                      {bridgeCallout.asset.name}
                    </text>
                    <text
                      x={bridgeCallout.flipRight ? 46 : -46}
                      y={-28}
                      textAnchor={bridgeCallout.flipRight ? "start" : "end"}
                      fontFamily="var(--atlas-number)"
                      fontSize={16}
                      fill="var(--atlas-active)"
                      stroke="var(--atlas-ground)"
                      strokeWidth={3.2}
                      paintOrder="stroke"
                      strokeLinejoin="round"
                    >
                      {`${bridgeCallout.crossCount} / ${bridgeCallout.crossTotal} ${copy.crossDomainBridgeUnit}`}
                    </text>
                  </g>
                )}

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
                  fontFamily="var(--atlas-sans)"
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
                  fontFamily="var(--atlas-sans)"
                  letterSpacing={0.12}
                  paintOrder="stroke"
                  stroke="var(--atlas-ground)"
                  strokeWidth={3.8}
                  strokeLinejoin="round"
                >
                  {hoverLabel.name}
                </text>
              )}

              {/* Layer 5: Active node focus ring */}
              {spotlightNodeId && layout.points.get(spotlightNodeId) && layout.glyphs.get(spotlightNodeId) && (
                <circle
                  className={styles.nodeFocus}
                  cx={layout.points.get(spotlightNodeId)!.x}
                  cy={layout.points.get(spotlightNodeId)!.y}
                  r={layout.glyphs.get(spotlightNodeId)!.symbolRadius + 6.5}
                />
              )}
            </g>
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
                {`${copy.kind[activeAsset.kind]} · ${activeAssetChain[0]?.name ?? copy.uncategorized}`}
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
          aria-label={
            layout.crossEdgeIds.has(activeEdge.id)
              ? copy.crossDomainRelation
              : copy.verb[activeEdge.kind]
          }
        >
          <header className={styles.inspectHead}>
            <div className={styles.inspectTitleWrap}>
              <p className={styles.inspectKind}>
                {layout.crossEdgeIds.has(activeEdge.id)
                  ? copy.crossDomainRelation
                  : copy.verb[activeEdge.kind]}
              </p>
              <h2 ref={inspectNameRef} className={styles.inspectName} tabIndex={-1}>
                {copy.verb[activeEdge.kind]}
              </h2>
            </div>
            <button
              type="button"
              className={styles.inspectIconBtn}
              aria-label={copy.closeInspector}
              title={copy.closeInspector}
              onClick={() => onSelectEdge(null)}
            >
              <CloseIcon size={16} aria-hidden />
            </button>
          </header>

          <div className={styles.edgeEnds}>
            <button
              type="button"
              className={styles.edgeEndBtn}
              onClick={() => {
                onSelectEdge(null);
                onSelect(activeEdge.source);
              }}
            >
              <span>{assetById.get(activeEdge.source)?.name}</span>
              <ArrowRightIcon size={14} aria-hidden />
            </button>
            <button
              type="button"
              className={styles.edgeEndBtn}
              onClick={() => {
                onSelectEdge(null);
                onSelect(activeEdge.target);
              }}
            >
              <span>{assetById.get(activeEdge.target)?.name}</span>
              <ArrowRightIcon size={14} aria-hidden />
            </button>
          </div>

          {activeEdge.attributes.length > 0 && (
            <>
              <p className={styles.edgeAttrsTitle}>{copy.referenceFields}</p>
              <ul className={styles.edgeAttrsList}>
                {activeEdge.attributes.map((attr, idx) => (
                  <li key={idx}>{attr}</li>
                ))}
              </ul>
            </>
          )}
        </aside>
      ) : null}

      {/* Cursor Tooltip */}
      {(hoveredAsset || hoveredDomain) && tipPos && !isDragging && (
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
              : hoveredDomain?.id === null
                ? copy.uncategorized
                : hoveredDomain?.name}
          </strong>
          <span>
            {hoveredAsset
              ? `${copy.kind[hoveredAsset.kind]} · ${layout.glyphs.get(hoveredAsset.id)?.degree ?? 0}`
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
          <span className={`${styles.legendItem} ${styles.legendItemCross}`}>
            <svg className={styles.legendIcon} width="20" height="10" viewBox="0 0 20 10" aria-hidden="true">
              <path d="M1 8q9-9 18-2" fill="none" stroke="var(--atlas-active)" strokeWidth="1.5" />
            </svg>
            {copy.crossDomainRelation}
          </span>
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
            disabled={Math.abs(zoom - 1) < 0.001 && !activeNodeId && !activeEdge}
            onClick={resetToFit}
          >
            <FitViewIcon size={14} aria-hidden />
          </button>
        </div>
      </div>
    </div>
  );
}
