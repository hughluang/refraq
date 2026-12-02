import { Button, Center, Loader, Stack, Text, useComputedColorScheme } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import {
  Background, BaseEdge, ControlButton, Controls, getViewportForBounds,
  Handle, MarkerType, Position, ReactFlow,
  type Edge as FlowEdge, type EdgeProps, type Node, type NodeProps,
  type ReactFlowInstance, type XYPosition,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { FitViewIcon } from "@/components/icons";
import type { Asset, Edge, LandscapeCopy, LandscapeData } from "./types";
import { useLandscapeLayout } from "./useLandscapeLayout";
import { labelsAbove, type LandscapeLayout } from "./layout";
import { captionGap, edgeInset, focusScale, type Glyph } from "./glyphSize";
import { relationLanes } from "./relationLanes";
import { DenseOverview } from "./DenseOverview";
import { layoutPerspective } from "./perspectiveLayout";
import { smoothStep, useLandscapeScene } from "./useLandscapeScene";
import styles from "./LandscapeMap.module.css";

const centerOrigin: [number, number] = [0.5, 0.5];
const fixedHandles: NonNullable<ObjectNode["handles"]> = [
  { type: "source", position: Position.Right, x: 18, y: 18 },
  { type: "target", position: Position.Left, x: 18, y: 18 },
];
const minZoom = 0.005;
const noPoints = new Map<string, XYPosition>();
const noEdges: Edge[] = [];
const maxZoom = 2.5;
const sceneDuration = 740;

function graphItem(target: EventTarget | null) {
  if (!(target instanceof Element)) return null;
  return target.closest<SVGElement | HTMLElement>(".react-flow__node, .react-flow__edge");
}

type ObjectNode = Node<{
  asset: Asset; glyph: Glyph; focused: boolean; exiting: boolean; owner?: string; labelAbove: boolean;
}, "object">;
type LabelBox = { left: number; right: number; top: number; bottom: number };
type RelationEdge = FlowEdge<{
  relation: Edge; from: XYPosition; to: XYPosition; active: boolean; muted: boolean; motionKey: string;
  centerId: string | null; center?: XYPosition; chosen: boolean; names: LabelBox[]; opacity: number; exiting: boolean;
  fromLabel?: LabelBox; toLabel?: LabelBox; sourceGlyph: Glyph; targetGlyph: Glyph; lane: number; verb: string;
}, "relation">;

function ObjectGlyph({ data }: NodeProps<ObjectNode>) {
  const { asset, glyph } = data;
  const diameter = 2 * glyph.radius;
  const size = glyph.kind === "entity" ? diameter : diameter / Math.SQRT2;
  const offset = 18 + captionGap(glyph, data.focused);
  return (
    <div className={styles.asset} data-asset={asset.id} data-kind={asset.kind} data-degree={glyph.degree} data-exiting={data.exiting}
      data-selected={data.focused}>
      <span className={styles.symbol} data-glyph="" aria-hidden="true"
        style={{ width: size, height: size, scale: data.focused ? focusScale : 1 }} />
      <span className={styles.name}
        style={data.labelAbove ? { bottom: offset } : { top: offset }}>
        {asset.name}{data.owner && <small data-owner="">{data.owner}</small>}
      </span>
      {fixedHandles.map(handle => (
        <Handle key={handle.type} type={handle.type} position={handle.position} isConnectable={false}
          style={{ inset: "18px auto auto 18px", transform: "none", width: 1, height: 1, minWidth: 0, minHeight: 0, opacity: 0, pointerEvents: "none" }} />
      ))}
    </div>
  );
}

// A steep link can enter the caption directly under its object. Give that
// end a horizontal tangent so the arrow and the complete name stay visible.
function captionPort(point: XYPosition, toward: XYPosition, box: LabelBox | undefined, inset: number) {
  if (!box) return;
  const dy = toward.y - point.y;
  const near = box.top > point.y ? box.top - point.y : box.bottom - point.y;
  if (near * dy <= 0) return;
  const dx = toward.x - point.x;
  if (Math.abs(dx * near / dy) > (box.right - box.left) / 2 + 3) return;
  const side = dx > 1 ? 1 : -1;
  const reach = (box.right - box.left) / 2 + Math.min(34, Math.abs(dy) * 0.28);
  return {
    tip: { x: point.x + side * inset, y: point.y },
    control: { x: point.x + side * (inset + reach), y: point.y - Math.sign(dy) * 4 },
  };
}

function RelationPath({ id, data, markerEnd }: EdgeProps<RelationEdge>) {
  if (!data) return null;
  const { relation, from, to, active, muted } = data;
  const dx = to.x - from.x, dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  const ux = length ? dx / length : 0, uy = length ? dy / length : 0;
  const sourceFocused = data.centerId === relation.source;
  const targetFocused = data.centerId === relation.target;
  const tail = edgeInset(data.sourceGlyph, ux, uy, sourceFocused) + 2;
  const head = edgeInset(data.targetGlyph, ux, uy, targetFocused) + 3;
  const startPort = captionPort(from, to, data.fromLabel, edgeInset(data.sourceGlyph, 1, 0, sourceFocused) + 2);
  const endPort = captionPort(to, from, data.toLabel, edgeInset(data.targetGlyph, 1, 0, targetFocused) + 3);
  const start = startPort?.tip ?? { x: from.x + tail * ux, y: from.y + tail * uy };
  const end = endPort?.tip ?? { x: to.x - head * ux, y: to.y - head * uy };
  const peripheral = !!data.centerId && relation.source !== data.centerId && relation.target !== data.centerId;
  let bend = Math.min(19, length * 0.065);
  if (peripheral && data.center) {
    // Bow around the side opposite the central object, including for diametrically opposed peers.
    const centerSide = (data.center.x - from.x) * -uy + (data.center.y - from.y) * ux;
    bend = (centerSide >= 0 ? -1 : 1) * Math.min(length * 0.48, 85);
  }
  bend += data.lane * 62;
  const mid = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 };
  const control = { x: mid.x - uy * bend, y: mid.y + ux * bend };
  const c1 = startPort?.control ?? { x: (start.x + 2 * control.x) / 3, y: (start.y + 2 * control.y) / 3 };
  const c2 = endPort?.control ?? { x: (end.x + 2 * control.x) / 3, y: (end.y + 2 * control.y) / 3 };
  const path = length
    ? `M ${start.x},${start.y} C ${c1.x},${c1.y} ${c2.x},${c2.y} ${end.x},${end.y}`
    : `M ${from.x - tail * 0.71},${from.y - tail * 0.71} C ${from.x - tail - 30},${from.y - tail - 43} ${from.x + head + 30},${from.y - head - 43} ${from.x + head * 0.71},${from.y - head * 0.71}`;
  // The halfway point is also the resting position of the hover caption.
  let label = length
    ? { x: (start.x + 3 * c1.x + 3 * c2.x + end.x) / 8, y: (start.y + 3 * c1.y + 3 * c2.y + end.y) / 8 }
    : { x: from.x, y: from.y - 46 };
  let anchor: XYPosition | undefined;
  const labelWidth = Math.max(34, data.verb.length * 6 + 10);
  const showVerb = data.chosen || data.names.length < 32;
  if (length && active && showVerb) {
    let leastOverlap = Infinity;
    // Prefer a caption on the curve. On small screens both ends may have
    // labels beside it, so allow a short leader to a clear spot.
    search: for (const offset of [0, 14, -14, 24, -24, 36, -36, 48, -48]) {
      for (const t of [0.5, 0.6, 0.4, 0.68, 0.32, 0.75, 0.25]) {
        const u = 1 - t, a = u ** 3, b = 3 * u * u * t, c = 3 * u * t * t, d = t ** 3;
        const onCurve = { x: a * start.x + b * c1.x + c * c2.x + d * end.x,
          y: a * start.y + b * c1.y + c * c2.y + d * end.y };
        const x = onCurve.x - uy * offset;
        const y = onCurve.y + ux * offset;
        const overlap = data.names.reduce((area, box) => {
          const half = labelWidth / 2 + 5;
          const width = Math.max(0, Math.min(x + half, box.right) - Math.max(x - half, box.left));
          const height = Math.max(0, Math.min(y + 13, box.bottom) - Math.max(y - 13, box.top));
          return area + width * height;
        }, 0);
        if (overlap < leastOverlap) {
          label = { x, y };
          anchor = offset ? onCurve : undefined;
          leastOverlap = overlap;
        }
        if (!overlap) break search;
      }
    }
  }

  return (
    <g className={styles.relation} data-exiting={data.exiting} style={{ opacity: data.opacity < 1 ? data.opacity : undefined, pointerEvents: data.exiting ? "none" : undefined }} data-edge={id} data-active={active} data-muted={muted} data-peripheral={peripheral} data-chosen={data.chosen}>
      <BaseEdge path={path} markerEnd={markerEnd} interactionWidth={24} />
      {active && (!peripheral || data.chosen) && <path key={`trace-${data.motionKey}`} className={styles.trace} pathLength={1} d={path} />}
      {anchor && <line className={styles.leader} x1={anchor.x} y1={anchor.y} x2={label.x} y2={label.y} />}
      {showVerb && <g key={`verb-${data.motionKey}`} transform={`translate(${label.x} ${label.y})`} className={styles.verb} aria-hidden="true">
        <rect x={-labelWidth / 2} y="-9" width={labelWidth} height="18" rx="5" />
        <text dominantBaseline="central" textAnchor="middle">{data.verb}</text>
      </g>}
    </g>
  );
}

const nodeTypes = { object: ObjectGlyph };
const edgeTypes = { relation: RelationPath };
type MapProps = LandscapeData & {
  copy: LandscapeCopy;
  focusRevision: number;
  selectedId: string | null;
  selectedEdge: Edge | null;
  onSelect: (id: string | null) => void;
  onSelectEdge: (edge: Edge) => void;
  onOpenDomain: (id: string) => void;
  onOpenUncategorized: () => void;
};

export function LandscapeMap(props: MapProps) {
  const { layout, retry } = useLandscapeLayout(props);
  if (!layout) {
    const { copy } = props;
    return (
      <Center className={styles.frame} role="status">
        {layout === undefined ? <Loader aria-label={copy.loading} /> : (
          <Stack align="center" gap="xs">
            <Text size="sm">{copy.loadError}</Text>
            <Button size="xs" variant="default" onClick={retry}>{copy.retry}</Button>
          </Stack>
        )}
      </Center>
    );
  }
  return <LandscapeScene {...props} layout={layout} />;
}

function LandscapeScene({
  domains, assets, edges, copy, layout, selectedId, selectedEdge, onSelect,
  onSelectEdge, onOpenDomain, onOpenUncategorized, focusRevision,
}: MapProps & { layout: LandscapeLayout }) {
  const ariaLabels = {
    "node.a11yDescription.default": copy.nodeKeys,
    "node.a11yDescription.keyboardDisabled": copy.nodeKeys,
    "edge.a11yDescription.default": copy.edgeKeys,
    "handle.ariaLabel": copy.handle,
    "controls.ariaLabel": copy.controls,
    "controls.zoomIn.ariaLabel": copy.zoomIn,
    "controls.zoomOut.ariaLabel": copy.zoomOut,
    "controls.fitView.ariaLabel": copy.reset,
  };
  const assetById = useMemo(() => new Map(assets.map(asset => [asset.id, asset])), [assets]);
  const domainById = useMemo(() => new Map(domains.map(domain => [domain.id, domain])), [domains]);
  const edgeById = useMemo(() => new Map(edges.map(edge => [edge.id, edge])), [edges]);
  const laneByEdge = useMemo(() => relationLanes(edges), [edges]);
  const frame = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [flow, setFlow] = useState<ReactFlowInstance<ObjectNode, RelationEdge> | null>(null);
  const scheme = useComputedColorScheme("light");
  const reduced = useReducedMotion(false, { getInitialValueInEffect: false });
  const compact = size.width < 465;
  useLayoutEffect(() => {
    const element = frame.current!;
    const update = () => {
      const width = element.clientWidth, height = element.clientHeight;
      setSize(previous => previous.width === width && previous.height === height ? previous : { width, height });
    };
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const worldBounds = useMemo(() => {
    let left = 0, top = 0, right = layout.width, bottom = layout.height;
    for (const { bounds, depth } of layout.regions) {
      if (depth !== 0) continue;
      left = Math.min(left, bounds.x);
      top = Math.min(top, bounds.y);
      right = Math.max(right, bounds.x + bounds.width);
      bottom = Math.max(bottom, bounds.y + bounds.height);
    }
    return { x: left, y: top, width: right - left, height: bottom - top };
  }, [layout]);
  const home = useMemo(() => getViewportForBounds(
    worldBounds,
    size.width, Math.max(1, size.height - 42), minZoom, 1.45, "10px",
  ), [worldBounds, size]);
  const perspectiveZoom = Math.max(1, Math.min(1.55, size.width / 450));
  const perspective = useMemo(() => {
    if (!selectedId || !size.width || !assetById.has(selectedId)) return null;
    const central = layout.glyphs.get(selectedId)!;
    let x = Math.max(46, central.radius * focusScale + 12);
    let y = Math.max(52, central.radius * focusScale + 28);
    let spacing = 56;
    for (const edge of edges) {
      if (edge.source !== selectedId && edge.target !== selectedId) continue;
      const id: string = edge.source === selectedId ? edge.target : edge.source;
      const asset = assetById.get(id)!;
      const glyph = layout.glyphs.get(id)!;
      x = Math.max(x, Math.min(112, asset.name.length * 6 + 6), glyph.radius + 3);
      y = Math.max(y, captionGap(glyph) + 36);
      if (id !== selectedId) spacing = Math.max(spacing, 2 * glyph.radius + 12);
    }
    return layoutPerspective(selectedId, layout.points, edges, size, perspectiveZoom, { x, y, spacing });
  }, [selectedId, layout, size, perspectiveZoom, assetById, edges]);
  const standaloneEdge = !perspective && selectedEdge ? edgeById.get(selectedEdge.id) ?? null : null;
  const focused = !!(perspective || standaloneEdge);
  const visibleEdges = perspective?.edges ?? noEdges;
  const targetPoints = perspective?.points ?? noPoints;
  const duration = reduced || targetPoints.size > 120 ? 0 : sceneDuration;
  const scene = useLandscapeScene(targetPoints, visibleEdges, layout.points, selectedId, duration);
  const target = useMemo(() => {
    if (perspective && selectedId) {
      const center = perspective.points.get(selectedId)!;
      const zoom = Math.max(minZoom, perspective.zoom);
      return { x: size.width / 2 - center.x * zoom,
        y: size.height / 2 - center.y * zoom, zoom };
    }
    if (!standaloneEdge) return home;
    const ids = [standaloneEdge.source, standaloneEdge.target];
    const ends = ids.map(id => layout.points.get(id)!);
    const halfLabel = Math.max(32, ...ids.map(id => Math.max(
      Math.min(112, assetById.get(id)!.name.length * 7), layout.glyphs.get(id)!.radius,
    )));
    const left = Math.min(...ends.map(p => p.x)) - halfLabel;
    const upperSpace = standaloneEdge.source === standaloneEdge.target
      ? layout.glyphs.get(standaloneEdge.source)!.radius * 2 + 18
      : halfLabel;
    const top = Math.min(...ends.map(p => p.y)) - upperSpace;
    const right = Math.max(...ends.map(p => p.x)) + halfLabel;
    const bottom = Math.max(...ends.map(p => p.y)) + 37;
    return getViewportForBounds({ x: left, y: top, width: right - left, height: bottom - top },
      size.width, Math.max(1, size.height - 42), minZoom, 1.72, "14px");
  }, [perspective, selectedId, standaloneEdge, home, layout, size, assetById]);

  const lastLayout = useRef<typeof layout | null>(null);
  useEffect(() => {
    if (!flow || !size.width) return;
    const previous = lastLayout.current;
    lastLayout.current = layout;
    void flow.setViewport(target, { duration: layout === previous ? duration : 0, ease: smoothStep, interpolate: "linear" });
  }, [flow, layout, target, duration, size.width, focusRevision]);

  const focusedNodeReady = !!selectedId && !!perspective && scene.points.has(selectedId);
  useEffect(() => {
    if (!selectedId || !focusedNodeReady) return;
    const selector = `.react-flow__node[data-id="${CSS.escape(selectedId)}"]`;
    frame.current?.querySelector<HTMLElement>(selector)?.focus({ preventScroll: true });
  }, [focusRevision, focusedNodeReady, selectedId]);

  const reset = () => {
    if (focused) {
      onSelect(null);
      requestAnimationFrame(() => {
        frame.current?.querySelector<HTMLCanvasElement>("canvas")?.focus({ preventScroll: true });
      });
    }
    else if (flow) void flow.setViewport(home, { duration, ease: smoothStep, interpolate: "linear" });
  };
  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      reset();
      return;
    }
    if (event.key !== "Enter" && event.key !== " ") return;
    const wrapper = graphItem(event.target);
    if (!wrapper?.dataset.id || wrapper.getAttribute("aria-hidden") === "true") return;
    const id = wrapper.dataset.id;
    event.preventDefault();
    event.stopPropagation();
    if (wrapper.classList.contains("react-flow__node")) onSelect(id);
    else {
      const relation = edgeById.get(id);
      if (relation) onSelectEdge(relation);
    }
  }

  const labelAbove = useMemo(() => perspective ? labelsAbove(perspective.points, perspective.edges) : new Set<string>(),
    [perspective]);
  const nodes: ObjectNode[] = Array.from(scene.points, ([id, pose]) => {
    const asset = assetById.get(id)!;
    const exiting = !targetPoints.has(asset.id);
    return {
      id: asset.id, type: "object", position: pose, width: 36, height: 36, handles: fixedHandles,
      style: { opacity: pose.opacity, pointerEvents: exiting ? "none" : undefined },
      focusable: !exiting, ariaLabel: `${asset.name} · ${copy.kind[asset.kind]}`, ariaRole: "button",
      domAttributes: { "aria-pressed": selectedId === asset.id, "aria-hidden": exiting || undefined, inert: exiting || undefined }, className: "nopan",
      zIndex: selectedId === asset.id ? 2 : exiting ? 0 : 1,
      data: { asset, glyph: layout.glyphs.get(asset.id)!, exiting, labelAbove: labelAbove.has(asset.id),
        owner: !exiting ? domainById.get(asset.domainId ?? "")?.name ?? copy.uncategorized : undefined,
        focused: selectedId === asset.id },
    };
  });
  const boxes = new Map<string, LabelBox>();
  for (const { id, position, data } of nodes) {
    if (data.exiting) continue;
    const half = Math.min(112, Math.max(data.asset.name.length * (data.focused ? 6.5 : 6), (data.owner?.length ?? 0) * 4.5) + 3);
    const gap = captionGap(data.glyph, data.focused);
    const height = data.owner ? 31 : 17;
    const top = position.y + (data.labelAbove ? -gap - height : gap);
    boxes.set(id, { left: position.x - half, right: position.x + half, top, bottom: top + height });
  }
  const names = [...boxes.values()];
  const visible = useMemo(() => new Set(visibleEdges), [visibleEdges]);
  const flowEdges: RelationEdge[] = Array.from(scene.edges, ([edge, opacity]) => {
    const exiting = !visible.has(edge);
    const id = edge.id;
    const chosen = selectedEdge?.id === id;
    const active = !exiting;
    return {
      id, type: "relation", source: edge.source, target: edge.target, focusable: !exiting,
      ariaRole: "button", ariaLabel: `${assetById.get(edge.source)!.name} ${copy.verb[edge.kind]} ${assetById.get(edge.target)!.name}`,
      domAttributes: { "aria-pressed": chosen, "aria-hidden": exiting || undefined, pointerEvents: exiting ? "none" : undefined },
      markerEnd: { type: MarkerType.ArrowClosed, color: active ? "var(--active-wire)" : "var(--wire)", width: 14, height: 14, markerUnits: "userSpaceOnUse" },
      data: { relation: edge, from: scene.points.get(edge.source)!, to: scene.points.get(edge.target)!,
        sourceGlyph: layout.glyphs.get(edge.source)!, targetGlyph: layout.glyphs.get(edge.target)!,
        centerId: exiting ? null : selectedId, center: selectedId ? scene.points.get(selectedId) : undefined, chosen, names, exiting, opacity,
        fromLabel: perspective ? boxes.get(edge.source) : undefined, toLabel: perspective ? boxes.get(edge.target) : undefined,
        active, muted: !!standaloneEdge && !active, motionKey: selectedId ?? id,
        lane: laneByEdge.get(edge)!, verb: copy.verb[edge.kind] },
    };
  });

  return (
    <div ref={frame} className={styles.frame} data-perspective={!!perspective} data-landscape-map="" onKeyDownCapture={keyDown}>
      {size.width > 0 && <ReactFlow<ObjectNode, RelationEdge>
        aria-label={copy.graphTitle} nodes={nodes} edges={flowEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
        nodeOrigin={centerOrigin} onInit={setFlow} defaultViewport={home} minZoom={minZoom} maxZoom={maxZoom}
        colorMode={scheme} ariaLabelConfig={ariaLabels} nodesDraggable={false} nodesConnectable={false}
        edgesReconnectable={false} elementsSelectable={false} nodesFocusable edgesFocusable autoPanOnNodeFocus={false}
        deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null} zoomOnDoubleClick={false}
        zoomOnScroll={!compact} preventScrolling={!compact}
        onNodeClick={(_, node) => {
          if (!targetPoints.has(node.id)) return;
          onSelect(node.id);
        }}
        onEdgeClick={(_, edge) => {
          if (!edge.data || edge.data.exiting) return;
          onSelectEdge(edge.data.relation);
        }}
        onPaneClick={perspective ? reset : undefined}>
        <Background color="var(--map-dot)" gap={20} size={0.75} />
        <DenseOverview layout={layout} assets={assets} domains={domains} edges={edges} active={!perspective}
          selectedEdge={standaloneEdge} copy={copy} onSelect={onSelect} onSelectEdge={onSelectEdge}
          onOpenDomain={onOpenDomain} onOpenUncategorized={onOpenUncategorized} />
        <Controls className={styles.controls} orientation="horizontal" position="bottom-left"
          showInteractive={false} showFitView={false}>
          <ControlButton aria-label={copy.reset} title={copy.reset} onClick={reset}><FitViewIcon /></ControlButton>
        </Controls>
      </ReactFlow>}
    </div>
  );
}
