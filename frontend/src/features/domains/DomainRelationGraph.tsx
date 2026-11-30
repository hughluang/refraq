"use client";

import { Button, Text, TextInput, UnstyledButton, useComputedColorScheme } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  getBezierPath,
  Handle,
  MarkerType,
  MiniMap,
  NodeToolbar,
  Position,
  ReactFlow,
  useInternalNode,
  useStore,
  type AriaLabelConfig,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { CloseIcon, FitViewIcon, PlusIcon, RouteIcon, SearchIcon, TableIcon } from "@/components/icons";
import {
  buildDomainGraph,
  nodeMatchesQuery,
  type DomainGraph,
  type GraphEdge,
  type GraphNode,
} from "./domainGraph";
import {
  layoutDomainGraph,
  type GraphLayoutResult,
  type GraphPoint,
} from "./domainGraphLayout";
import styles from "./DomainRelationGraph.module.css";
import type { DomainPanorama } from "./types";

type RegionData = { id: string; label: string; onOpenDomain: (id: string) => void };
type AssetData = GraphNode & {
  dimmedView: boolean;
  matched: boolean;
  selected: boolean;
  onOpen: () => void;
};
type FlowNode = Node<RegionData, "region"> | Node<AssetData, "entity" | "channel">;
type FlowEdgeData = {
  kind: GraphEdge["kind"];
  attributes: string[];
  tooltip: string;
  label: string | null;
  lane: number;
  route: GraphPoint[] | null;
};
type FlowEdge = Edge<FlowEdgeData, "relation">;
type GraphTarget = { kind: "node"; id: string } | { kind: "edge"; id: string };

const SPARSE_EDGE_LIMIT = 25;
const ENTITY_STATUS_KEY = {
  not_serving: "entities.status.notServing",
  serving: "entities.status.serving",
  deprecated: "entities.status.deprecated",
} as const;

function pairKey(source: string, target: string) {
  return source < target ? `${source}|${target}` : `${target}|${source}`;
}

function shortAttributeLabel(attributes: string[]): string | null {
  if (attributes.length === 0) return null;
  if (attributes.length === 1) return attributes[0];
  return `${attributes[0]} +${attributes.length - 1}`;
}

function roundedOrthogonalPath(points: GraphPoint[], radius = 8) {
  if (points.length < 2) return "";
  if (points.length === 2) return `M ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y}`;
  let path = `M ${points[0].x} ${points[0].y}`;
  for (let index = 1; index < points.length - 1; index += 1) {
    const prev = points[index - 1];
    const current = points[index];
    const next = points[index + 1];
    const inX = current.x - prev.x;
    const inY = current.y - prev.y;
    const outX = next.x - current.x;
    const outY = next.y - current.y;
    const inLength = Math.hypot(inX, inY) || 1;
    const outLength = Math.hypot(outX, outY) || 1;
    const curve = Math.min(radius, inLength / 2, outLength / 2);
    const startX = current.x - (inX / inLength) * curve;
    const startY = current.y - (inY / inLength) * curve;
    const endX = current.x + (outX / outLength) * curve;
    const endY = current.y + (outY / outLength) * curve;
    path += ` L ${startX} ${startY} Q ${current.x} ${current.y} ${endX} ${endY}`;
  }
  const last = points[points.length - 1];
  return `${path} L ${last.x} ${last.y}`;
}

function pathMidpoint(points: GraphPoint[]): GraphPoint {
  let total = 0;
  const lengths: number[] = [];
  for (let index = 1; index < points.length; index += 1) {
    const length = Math.hypot(points[index].x - points[index - 1].x, points[index].y - points[index - 1].y);
    lengths.push(length);
    total += length;
  }
  if (total === 0) return points[0];
  let remain = total / 2;
  for (let index = 0; index < lengths.length; index += 1) {
    const length = lengths[index];
    if (remain <= length || index === lengths.length - 1) {
      const ratio = length === 0 ? 0 : remain / length;
      return {
        x: points[index].x + (points[index + 1].x - points[index].x) * ratio,
        y: points[index].y + (points[index + 1].y - points[index].y) * ratio,
      };
    }
    remain -= length;
  }
  return points[0];
}

function absoluteOrigin(parentId: string | null, layout: GraphLayoutResult): GraphPoint {
  if (!parentId) return { x: 0, y: 0 };
  const box = layout.regions.get(parentId);
  if (!box) return { x: 0, y: 0 };
  const parent = absoluteOrigin(box.parentId, layout);
  return { x: parent.x + box.x, y: parent.y + box.y };
}

function nodeCenter(id: string, layout: GraphLayoutResult): GraphPoint | null {
  const box = layout.nodes.get(id);
  if (!box) return null;
  const origin = absoluteOrigin(box.parentId, layout);
  return { x: origin.x + box.x + box.width / 2, y: origin.y + box.y + box.height / 2 };
}

function edgeAnchor(edge: GraphEdge, layout: GraphLayoutResult): GraphPoint | null {
  const route = layout.edges.get(edge.id);
  if (route && route.length >= 2) return pathMidpoint(route);
  const source = nodeCenter(edge.source, layout);
  const target = nodeCenter(edge.target, layout);
  if (!source || !target) return null;
  return { x: (source.x + target.x) / 2, y: (source.y + target.y) / 2 };
}

function useToolbarPosition(
  positionAbsoluteX: number,
  positionAbsoluteY: number,
  width: number | undefined | null,
  height: number | undefined | null,
) {
  return useStore((state) => {
    const zoom = state.transform[2] || 1;
    const nodeWidth = width ?? 0;
    const nodeHeight = height ?? 0;
    const left = state.transform[0] + positionAbsoluteX * zoom;
    const right = left + nodeWidth * zoom;
    const top = state.transform[1] + positionAbsoluteY * zoom;
    const bottom = top + nodeHeight * zoom;
    if (state.width - right >= 280) return Position.Right;
    if (left >= 280) return Position.Left;
    if (top >= 180) return Position.Top;
    return state.height - bottom >= 180 ? Position.Bottom : Position.Right;
  });
}

function NodeSummary({ data }: { data: AssetData }) {
  const t = useTranslate();
  const Icon = data.kind === "entity" ? TableIcon : RouteIcon;
  const kindLabel = data.kind === "entity" ? t("domains.graph.kindEntity") : t("domains.graph.kindChannel");
  const region = data.domainName ?? t("domains.graph.uncategorized");
  const status =
    data.kind === "entity"
      ? t(ENTITY_STATUS_KEY[data.status])
      : data.failing
        ? t("channels.persistentlyFailing")
        : data.active
          ? t("channels.status.active")
          : t("channels.status.inactive");
  const description = data.description?.trim() ?? "";
  return (
    <div className={styles.popover} data-testid="graph-summary">
      <div className={styles.popoverKind}>
        <Icon size={14} />
        <span>{kindLabel}</span>
      </div>
      <strong className={styles.popoverName}>{data.name}</strong>
      <div className={styles.popoverMeta}>
        <span>{t("domains.graph.summaryRegion")}: {region}</span>
        {data.kind === "entity" ? <span>{data.tableName}</span> : null}
        <span>{status}</span>
      </div>
      {description ? <p className={styles.popoverDescription}>{description}</p> : null}
      <Button size="xs" type="button" onClick={data.onOpen}>
        {t("domains.graph.open")}
      </Button>
    </div>
  );
}

function EdgeSummary({
  edge,
  sourceName,
  targetName,
}: {
  edge: GraphEdge;
  sourceName: string;
  targetName: string;
}) {
  const t = useTranslate();
  const kindLabel = edge.kind === "reference" ? t("domains.graph.legendReference") : t("domains.graph.legendFlow");
  return (
    <div className={styles.popover} data-testid="graph-summary">
      <div className={styles.popoverKind}>
        <span>{kindLabel}</span>
      </div>
      <strong className={styles.popoverName}>
        {sourceName} → {targetName}
      </strong>
      {edge.kind === "reference" ? (
        edge.attributes.length > 0 ? (
          <ul className={styles.attributeList}>
            {edge.attributes.map((attribute) => (
              <li key={attribute}>{attribute}</li>
            ))}
          </ul>
        ) : (
          <p className={styles.popoverDescription}>{t("domains.graph.noAttributes")}</p>
        )
      ) : null}
    </div>
  );
}

function RegionNode({ data }: NodeProps<Node<RegionData, "region">>) {
  return (
    <div className={styles.region}>
      <div className={styles.regionHeader}>
        <button
          type="button"
          className={`nodrag nopan ${styles.regionButton}`}
          onClick={() => data.onOpenDomain(data.id)}
        >
          {data.label}
        </button>
      </div>
    </div>
  );
}

function AssetNode({
  data,
  positionAbsoluteX,
  positionAbsoluteY,
  width,
  height,
}: NodeProps<Node<AssetData, "entity" | "channel">>) {
  const t = useTranslate();
  const toolbarPosition = useToolbarPosition(positionAbsoluteX, positionAbsoluteY, width, height);
  const tip =
    data.kind === "entity"
      ? [data.tableName, data.description].filter(Boolean).join("\n")
      : (data.description ?? undefined);
  const sub = !data.inDomain ? (data.domainName ?? t("domains.graph.uncategorized")) : null;
  const Icon = data.kind === "entity" ? TableIcon : RouteIcon;
  return (
    <>
      <NodeToolbar
        isVisible={data.selected}
        position={toolbarPosition}
        offset={12}
        className={styles.toolbar}
        onMouseDown={(event) => event.stopPropagation()}
        onClick={(event) => event.stopPropagation()}
      >
        <NodeSummary data={data} />
      </NodeToolbar>
      <div
        className={data.kind === "entity" ? styles.entityNode : styles.channelNode}
        title={tip || undefined}
        data-inactive={data.dimmed || undefined}
        data-outside={!data.inDomain || undefined}
        data-dimmed={data.dimmedView || undefined}
        data-match={data.matched || undefined}
        data-selected={data.selected || undefined}
      >
        <Handle type="target" position={Position.Left} isConnectable={false} style={{ opacity: 0, pointerEvents: "none" }} />
        <div className={styles.nodeTitleRow}>
          <span className={styles.nodeIcon} aria-hidden>
            <Icon size={14} />
          </span>
          {data.failing ? <span className={styles.dangerMark} /> : null}
          <span className={styles.nodeName}>{data.name}</span>
        </div>
        {sub ? <span className={styles.nodeSub}>{sub}</span> : null}
        <Handle type="source" position={Position.Right} isConnectable={false} style={{ opacity: 0, pointerEvents: "none" }} />
      </div>
    </>
  );
}

function nodeBox(node: ReturnType<typeof useInternalNode>) {
  if (!node) return null;
  const width = node.measured?.width ?? node.width ?? 0;
  const height = node.measured?.height ?? node.height ?? 0;
  if (width <= 0 || height <= 0) return null;
  const { x, y } = node.internals.positionAbsolute;
  return { x, y, width, height, cx: x + width / 2, cy: y + height / 2 };
}

function borderPoint(
  box: { x: number; y: number; width: number; height: number; cx: number; cy: number },
  towardX: number,
  towardY: number,
) {
  const dx = towardX - box.cx;
  const dy = towardY - box.cy;
  if (dx === 0 && dy === 0) return { x: box.cx, y: box.y };
  const scaleX = dx === 0 ? Number.POSITIVE_INFINITY : (box.width / 2) / Math.abs(dx);
  const scaleY = dy === 0 ? Number.POSITIVE_INFINITY : (box.height / 2) / Math.abs(dy);
  const scale = Math.min(scaleX, scaleY);
  return { x: box.cx + dx * scale, y: box.cy + dy * scale };
}

function RelationEdge(props: EdgeProps<FlowEdge>) {
  const sourceNode = useInternalNode(props.source);
  const targetNode = useInternalNode(props.target);
  const lane = props.data?.lane ?? 0;
  const route = props.data?.route;
  const sourceBox = nodeBox(sourceNode);
  const targetBox = nodeBox(targetNode);
  let path: string;
  let labelAt: GraphPoint;
  if (route && route.length >= 2) {
    path = roundedOrthogonalPath(route);
    labelAt = pathMidpoint(route);
  } else if (props.source === props.target && sourceBox) {
    const loop = 36 + lane * 14;
    path = `M ${sourceBox.cx},${sourceBox.y} C ${sourceBox.cx + loop},${sourceBox.y - loop} ${sourceBox.cx - loop},${sourceBox.y - loop} ${sourceBox.cx},${sourceBox.y}`;
    labelAt = { x: sourceBox.cx, y: sourceBox.y - loop };
  } else if (sourceBox && targetBox) {
    const from = borderPoint(sourceBox, targetBox.cx, targetBox.cy);
    const to = borderPoint(targetBox, sourceBox.cx, sourceBox.cy);
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const length = Math.hypot(dx, dy) || 1;
    const shift = lane * 12;
    const offsetX = (-dy / length) * shift;
    const offsetY = (dx / length) * shift;
    const midX = (from.x + to.x) / 2 + offsetX;
    const midY = (from.y + to.y) / 2 + offsetY;
    path = `M ${from.x + offsetX},${from.y + offsetY} Q ${midX},${midY} ${to.x + offsetX},${to.y + offsetY}`;
    labelAt = { x: midX, y: midY };
  } else {
    const [bezier, labelX, labelY] = getBezierPath({
      sourceX: props.sourceX,
      sourceY: props.sourceY,
      targetX: props.targetX,
      targetY: props.targetY,
      sourcePosition: props.sourcePosition,
      targetPosition: props.targetPosition,
    });
    path = bezier;
    labelAt = { x: labelX, y: labelY };
  }
  const label = props.data?.label;
  return (
    <>
      <g>
        {props.data?.tooltip ? <title>{props.data.tooltip}</title> : null}
        <BaseEdge id={props.id} path={path} markerEnd={props.markerEnd} style={props.style} interactionWidth={20} />
      </g>
      {label ? (
        <EdgeLabelRenderer>
          <div
            className={`nodrag nopan ${styles.edgeLabel}`}
            style={{ transform: `translate(-50%, -50%) translate(${labelAt.x}px, ${labelAt.y}px)` }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}

const nodeTypes = { region: RegionNode, entity: AssetNode, channel: AssetNode };
const edgeTypes = { relation: RelationEdge };

type Props = {
  panorama: DomainPanorama;
  canCreateEntity: boolean;
  onOpenDomain: (id: string) => void;
  onOpenEntity: (id: string) => void;
  onOpenChannel: (id: string) => void;
  onCreateEntity: () => void;
};

export function DomainRelationGraph({
  panorama,
  canCreateEntity,
  onOpenDomain,
  onOpenEntity,
  onOpenChannel,
  onCreateEntity,
}: Props) {
  const t = useTranslate();
  const colorMode = useComputedColorScheme("light");
  const flowRef = useRef<ReactFlowInstance<FlowNode, FlowEdge> | null>(null);
  const [query, setQuery] = useState("");
  const [hover, setHover] = useState<GraphTarget | null>(null);
  const [selected, setSelected] = useState<GraphTarget | null>(null);
  const [placed, setPlaced] = useState<{
    graph: DomainGraph;
    layout: GraphLayoutResult;
  } | null>(null);

  const graph = useMemo(() => buildDomainGraph(panorama), [panorama]);
  const layout = placed?.graph === graph ? placed.layout : null;

  useEffect(() => {
    let cancelled = false;
    void layoutDomainGraph(graph).then((next) => {
      if (!cancelled) setPlaced({ graph, layout: next });
    });
    return () => {
      cancelled = true;
    };
  }, [graph]);

  useEffect(() => {
    setHover(null);
    setSelected(null);
  }, [graph]);

  useEffect(() => {
    if (!layout) return;
    const frame = requestAnimationFrame(() => {
      void flowRef.current?.fitView({ padding: 0.2, duration: 0, maxZoom: 1.1 });
    });
    return () => cancelAnimationFrame(frame);
  }, [layout]);

  const ariaLabelConfig = useMemo<AriaLabelConfig>(
    () => ({
      "node.a11yDescription.default": t("domains.graph.a11y.node"),
      "node.a11yDescription.keyboardDisabled": t("domains.graph.a11y.nodeKeyboard"),
      "node.a11yDescription.ariaLiveMessage": ({ direction, x, y }) =>
        t("domains.graph.a11y.moved", { direction, x, y }),
      "edge.a11yDescription.default": t("domains.graph.a11y.edge"),
      "controls.ariaLabel": t("domains.graph.a11y.controls"),
      "controls.zoomIn.ariaLabel": t("domains.graph.a11y.zoomIn"),
      "controls.zoomOut.ariaLabel": t("domains.graph.a11y.zoomOut"),
      "controls.fitView.ariaLabel": t("domains.graph.a11y.fitView"),
      "controls.interactive.ariaLabel": t("domains.graph.a11y.interactive"),
      "minimap.ariaLabel": t("domains.graph.a11y.minimap"),
      "handle.ariaLabel": t("domains.graph.a11y.handle"),
    }),
    [t],
  );

  const hasQuery = query.trim().length > 0;
  const preview = hover ?? selected;
  const previewNodeId = preview?.kind === "node" ? preview.id : null;
  const previewNeighbors = previewNodeId ? graph.neighbors.get(previewNodeId) : undefined;
  const previewEdge = preview?.kind === "edge" ? graph.edges.find((edge) => edge.id === preview.id) : undefined;
  const names = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node.name])), [graph.nodes]);

  function nodeIsFocused(id: string) {
    if (!preview) return false;
    if (previewNodeId) return id === previewNodeId || Boolean(previewNeighbors?.has(id));
    return id === previewEdge?.source || id === previewEdge?.target;
  }

  function openNode(id: string) {
    const node = graph.nodes.find((item) => item.id === id);
    if (!node) return;
    if (node.kind === "entity") onOpenEntity(id);
    else onOpenChannel(id);
  }

  function onCanvasKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      setSelected(null);
      return;
    }
    if (event.key !== "Enter" && event.key !== " ") return;
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.closest("input, textarea, select, button, a")) return;
    const nodeElement = target.closest(".react-flow__node");
    if (nodeElement) {
      const id = nodeElement.getAttribute("data-id");
      if (!id || !graph.nodes.some((node) => node.id === id)) return;
      if (event.key === "Enter" && selected?.kind === "node" && selected.id === id) {
        event.preventDefault();
        openNode(id);
        return;
      }
      event.preventDefault();
      setSelected({ kind: "node", id });
      return;
    }
    const edgeElement = target.closest(".react-flow__edge");
    if (!edgeElement) return;
    const id = edgeElement.getAttribute("data-id");
    if (!id || !graph.edges.some((edge) => edge.id === id)) return;
    event.preventDefault();
    setSelected({ kind: "edge", id });
  }

  const nodes: FlowNode[] = useMemo(() => {
    if (!layout) return [];
    const regionNodes: FlowNode[] = [...graph.regions]
      .sort((a, b) => Number(Boolean(a.parentId)) - Number(Boolean(b.parentId)) || a.id.localeCompare(b.id))
      .map((region) => {
        const box = layout.regions.get(region.id)!;
        return {
          id: region.id,
          type: "region",
          position: { x: box.x, y: box.y },
          width: box.width,
          height: box.height,
          zIndex: 0,
          ...(region.parentId ? { parentId: region.parentId } : {}),
          style: { width: box.width, height: box.height, pointerEvents: "none" },
          data: { id: region.id, label: region.name, onOpenDomain },
          draggable: false,
          selectable: false,
          focusable: false,
          connectable: false,
        };
      });
    const assetNodes: FlowNode[] = graph.nodes.map((node) => {
      const box = layout.nodes.get(node.id)!;
      const matched = hasQuery && nodeMatchesQuery(node, query);
      const focused = nodeIsFocused(node.id);
      return {
        id: node.id,
        type: node.kind,
        position: { x: box.x, y: box.y },
        width: box.width,
        height: box.height,
        zIndex: 1,
        ...(node.parentId ? { parentId: node.parentId } : {}),
        style: { width: box.width, height: box.height },
        ariaLabel: `${node.name}. ${t("domains.graph.a11y.node")}`,
        selected: selected?.kind === "node" && selected.id === node.id,
        data: {
          ...node,
          dimmedView: (hasQuery && !matched) || (preview !== null && !focused),
          matched,
          selected: selected?.kind === "node" && selected.id === node.id,
          onOpen: () => {
            if (node.kind === "entity") onOpenEntity(node.id);
            else onOpenChannel(node.id);
          },
        },
        draggable: false,
        selectable: true,
        focusable: true,
        connectable: false,
      };
    });
    return [...regionNodes, ...assetNodes];
  }, [graph, layout, hasQuery, query, preview, previewNodeId, previewNeighbors, previewEdge, selected, onOpenDomain, onOpenEntity, onOpenChannel, t]);

  const edges: FlowEdge[] = useMemo(() => {
    if (!layout) return [];
    const pairCounts = new Map<string, number>();
    for (const edge of graph.edges) {
      const key = pairKey(edge.source, edge.target);
      pairCounts.set(key, (pairCounts.get(key) ?? 0) + 1);
    }
    const lanes = new Map<string, number>();
    const sparse = graph.edges.length <= SPARSE_EDGE_LIMIT;
    return graph.edges.map((edge) => {
      const key = pairKey(edge.source, edge.target);
      const lane = lanes.get(key) ?? 0;
      lanes.set(key, lane + 1);
      const active =
        (hover?.kind === "edge" && hover.id === edge.id) ||
        (selected?.kind === "edge" && selected.id === edge.id);
      const showLabel =
        edge.kind === "reference" && (active || (sparse && pairCounts.get(key) === 1));
      const emphasized = previewNodeId
        ? edge.source === previewNodeId || edge.target === previewNodeId
        : previewEdge
          ? edge.id === previewEdge.id
          : false;
      const stroke = "var(--mantine-color-text)";
      const sourceName = names.get(edge.source) ?? edge.source;
      const targetName = names.get(edge.target) ?? edge.target;
      const kindLabel = edge.kind === "reference" ? t("domains.graph.legendReference") : t("domains.graph.legendFlow");
      return {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        type: "relation",
        selectable: true,
        focusable: true,
        selected: selected?.kind === "edge" && selected.id === edge.id,
        ariaLabel: t("domains.graph.edgeAria", { kind: kindLabel, source: sourceName, target: targetName }),
        data: {
          kind: edge.kind,
          attributes: edge.attributes,
          tooltip: edge.attributes.join(", "),
          label: showLabel ? shortAttributeLabel(edge.attributes) : null,
          lane,
          route: layout.edges.get(edge.id) ?? null,
        },
        markerEnd: { type: MarkerType.ArrowClosed, color: stroke },
        style: {
          stroke,
          strokeWidth: emphasized ? 2.2 : 1.4,
          strokeDasharray: edge.kind === "reference" ? "5 4" : undefined,
          opacity: preview && !emphasized ? 0.12 : emphasized ? 0.95 : 0.55,
        },
      };
    });
  }, [graph.edges, hover, selected, preview, previewNodeId, previewEdge, layout, names, t]);

  const selectedEdge = selected?.kind === "edge" ? graph.edges.find((edge) => edge.id === selected.id) ?? null : null;
  const selectedAnchor = selectedEdge && layout ? edgeAnchor(selectedEdge, layout) : null;

  if (graph.nodes.length === 0) {
    return (
      <div className={styles.emptyState}>
        <Text size="sm" c="dimmed">{t("domains.graph.emptyTitle")}</Text>
        {canCreateEntity ? (
          <Button size="xs" variant="light" leftSection={<PlusIcon size={14} />} onClick={onCreateEntity}>
            {t("domains.panorama.newEntity")}
          </Button>
        ) : null}
      </div>
    );
  }

  return (
    <div className={styles.canvas} data-ready={layout ? "true" : "false"} onKeyDown={onCanvasKeyDown}>
      <div className={styles.tools}>
        <TextInput
          size="xs"
          miw={200}
          placeholder={t("domains.graph.searchPlaceholder")}
          leftSection={<SearchIcon size={14} />}
          rightSection={
            query ? (
              <UnstyledButton aria-label={t("domains.flow.clearSelection")} onClick={() => setQuery("")}>
                <CloseIcon size={13} />
              </UnstyledButton>
            ) : null
          }
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
        />
        <Button
          size="xs"
          variant="default"
          leftSection={<FitViewIcon size={14} />}
          onClick={() => void flowRef.current?.fitView({ padding: 0.2, duration: 0, maxZoom: 1.1 })}
        >
          {t("domains.flow.fitCanvas")}
        </Button>
      </div>

      <div className={styles.legend}>
        <span className={styles.legendItem}>
          <TableIcon size={12} />
          <span>{t("domains.graph.kindEntity")}</span>
        </span>
        <span className={styles.legendItem}>
          <RouteIcon size={12} />
          <span>{t("domains.graph.kindChannel")}</span>
        </span>
        <span className={styles.legendItem}>
          <span className={styles.legendLineRef} />
          <span>{t("domains.graph.legendReference")}</span>
        </span>
        <span className={styles.legendItem}>
          <span className={styles.legendLineFlow} />
          <span>{t("domains.graph.legendFlow")}</span>
        </span>
      </div>

      <ReactFlow<FlowNode, FlowEdge>
        key={panorama.domain.id}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        colorMode={colorMode}
        onInit={(instance) => { flowRef.current = instance; }}
        fitView
        fitViewOptions={{ padding: 0.2, maxZoom: 1.1 }}
        panOnDrag
        zoomOnScroll
        zoomOnDoubleClick={false}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable
        edgesFocusable
        elementsSelectable
        edgesReconnectable={false}
        disableKeyboardA11y
        deleteKeyCode={null}
        selectionKeyCode={null}
        multiSelectionKeyCode={null}
        ariaLabelConfig={ariaLabelConfig}
        onNodeMouseEnter={(_, node) => {
          if (node.type !== "region") setHover({ kind: "node", id: node.id });
        }}
        onNodeMouseLeave={(_, node) => {
          setHover((current) => (current?.kind === "node" && current.id === node.id ? null : current));
        }}
        onEdgeMouseEnter={(_, edge) => setHover({ kind: "edge", id: edge.id })}
        onEdgeMouseLeave={(_, edge) => {
          setHover((current) => (current?.kind === "edge" && current.id === edge.id ? null : current));
        }}
        onNodeClick={(_, node) => {
          if (node.type === "entity" || node.type === "channel") setSelected({ kind: "node", id: node.id });
        }}
        onNodeDoubleClick={(_, node) => {
          if (node.type === "entity" || node.type === "channel") openNode(node.id);
        }}
        onEdgeClick={(_, edge) => setSelected({ kind: "edge", id: edge.id })}
        onPaneClick={() => setSelected(null)}
        proOptions={{ hideAttribution: true }}
      >
        {selectedEdge && selectedAnchor ? (
          <EdgeLabelRenderer>
            <div
              className={`nodrag nopan ${styles.edgePopover}`}
              style={{
                transform: `translate(-50%, calc(-100% - 12px)) translate(${selectedAnchor.x}px, ${selectedAnchor.y}px)`,
              }}
              onMouseDown={(event) => event.stopPropagation()}
              onClick={(event) => event.stopPropagation()}
            >
              <EdgeSummary
                edge={selectedEdge}
                sourceName={names.get(selectedEdge.source) ?? selectedEdge.source}
                targetName={names.get(selectedEdge.target) ?? selectedEdge.target}
              />
            </div>
          </EdgeLabelRenderer>
        ) : null}
        <Background />
        <Controls
          position="bottom-right"
          orientation="horizontal"
          showFitView={false}
          showInteractive={false}
        />
        <MiniMap
          position="bottom-right"
          pannable
          zoomable
          style={{ marginBottom: 46 }}
          nodeStrokeWidth={0}
          nodeBorderRadius={4}
          nodeColor={(node) =>
            node.type === "region" ? "var(--mantine-color-gray-4)" : "var(--mantine-color-gray-6)"
          }
        />
      </ReactFlow>
    </div>
  );
}
