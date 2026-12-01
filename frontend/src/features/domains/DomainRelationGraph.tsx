"use client";

import {
  Badge,
  Button,
  Group,
  Select,
  Skeleton,
  Stack,
  Switch,
  Text,
  TextInput,
  UnstyledButton,
  useComputedColorScheme,
} from "@mantine/core";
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
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  CloseIcon,
  FitViewIcon,
  RouteIcon,
  SearchIcon,
  TableIcon,
} from "@/components/icons";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { fetchDomainRelations } from "@/features/domains/api";
import {
  buildDomainGraph,
  countEdgeKindDegrees,
  extractOneHopNeighborhood,
  FOCUS_MODE_THRESHOLD,
  HUB_LABEL_DEGREE_LIMIT,
  nodeMatchesQuery,
  type DomainGraph,
  type GraphEdge,
  type GraphNode,
  type RelationFilter,
} from "@/features/domains/domainGraph";
import {
  hasDomainSubLabel,
  layoutDomainGraph,
  type GraphLayoutResult,
  type GraphPoint,
} from "@/features/domains/domainGraphLayout";
import styles from "@/features/domains/DomainRelationGraph.module.css";
import type {
  DomainRelationsResponse,
  DomainTreeNode,
} from "@/features/domains/types";

type AssetData = GraphNode & {
  rootDomainId: string;
  dimmedView: boolean;
  matched: boolean;
  selected: boolean;
  onOpen: () => void;
};

type FlowNode = Node<AssetData, "entity" | "channel">;

type FlowEdgeData = {
  kind: GraphEdge["kind"];
  role?: "read" | "write";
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
  if (points.length === 2) {
    return `M ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y}`;
  }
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
    const length = Math.hypot(
      points[index].x - points[index - 1].x,
      points[index].y - points[index - 1].y,
    );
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

function nodeCenter(id: string, layout: GraphLayoutResult): GraphPoint | null {
  const box = layout.nodes.get(id);
  if (!box) return null;
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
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
  const kindLabel =
    data.kind === "entity"
      ? t("domains.graph.kindEntity")
      : t("domains.graph.kindChannel");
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
        <span>
          {t("domains.graph.summaryRegion")}: {region}
        </span>
        {data.kind === "entity" ? <span>{data.tableName}</span> : null}
        <span>{status}</span>
      </div>
      {description ? (
        <p className={styles.popoverDescription}>{description}</p>
      ) : null}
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
  const kindLabel =
    edge.kind === "entity_reference"
      ? t("domains.graph.legendReference")
      : edge.kind === "channel_call"
        ? t("domains.graph.legendCall")
        : t("domains.graph.legendFlow");

  return (
    <div className={styles.popover} data-testid="graph-summary">
      <div className={styles.popoverKind}>
        <span>{kindLabel}</span>
        {edge.role ? (
          <span>
            · {edge.role === "write" ? t("domains.graph.roleWrite") : t("domains.graph.roleRead")}
          </span>
        ) : null}
      </div>
      <strong className={styles.popoverName}>
        {sourceName} → {targetName}
      </strong>
      {edge.kind === "entity_reference" ? (
        edge.attributes.length > 0 ? (
          <ul className={styles.attributeList}>
            {edge.attributes.map((attribute) => (
              <li key={attribute}>{attribute}</li>
            ))}
          </ul>
        ) : (
          <p className={styles.popoverDescription}>
            {t("domains.graph.noAttributes")}
          </p>
        )
      ) : null}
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
  const toolbarPosition = useToolbarPosition(
    positionAbsoluteX,
    positionAbsoluteY,
    width,
    height,
  );
  const tip =
    data.kind === "entity"
      ? [data.tableName, data.description].filter(Boolean).join("\n")
      : (data.description ?? undefined);
  const showSub = hasDomainSubLabel(data, data.rootDomainId);
  const sub = showSub
    ? (data.domainName ?? t("domains.graph.uncategorized"))
    : null;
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
        <Handle
          type="target"
          position={Position.Left}
          isConnectable={false}
          style={{ opacity: 0, pointerEvents: "none" }}
        />
        <div className={styles.nodeTitleRow}>
          <span className={styles.nodeIcon} aria-hidden>
            <Icon size={14} />
          </span>
          {data.failing ? <span className={styles.dangerMark} /> : null}
          <span className={styles.nodeName}>{data.name}</span>
        </div>
        {sub ? <span className={styles.nodeSub}>{sub}</span> : null}
        <Handle
          type="source"
          position={Position.Right}
          isConnectable={false}
          style={{ opacity: 0, pointerEvents: "none" }}
        />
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
  box: {
    x: number;
    y: number;
    width: number;
    height: number;
    cx: number;
    cy: number;
  },
  towardX: number,
  towardY: number,
) {
  const dx = towardX - box.cx;
  const dy = towardY - box.cy;
  if (dx === 0 && dy === 0) return { x: box.cx, y: box.y };
  const scaleX =
    dx === 0 ? Number.POSITIVE_INFINITY : box.width / 2 / Math.abs(dx);
  const scaleY =
    dy === 0 ? Number.POSITIVE_INFINITY : box.height / 2 / Math.abs(dy);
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
        <BaseEdge
          id={props.id}
          path={path}
          markerEnd={props.markerEnd}
          style={props.style}
          interactionWidth={20}
        />
      </g>
      {label ? (
        <EdgeLabelRenderer>
          <div
            className={`nodrag nopan ${styles.edgeLabel}`}
            style={{
              transform: `translate(-50%, -50%) translate(${labelAt.x}px, ${labelAt.y}px)`,
            }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}

const nodeTypes = { entity: AssetNode, channel: AssetNode };
const edgeTypes = { relation: RelationEdge };

type GraphViewProps = {
  graph: DomainGraph;
  query: string;
  onOpenEntity: (id: string) => void;
  onOpenChannel: (id: string) => void;
};

export function DomainRelationGraph({
  graph,
  query,
  onOpenEntity,
  onOpenChannel,
}: GraphViewProps) {
  const t = useTranslate();
  const colorMode = useComputedColorScheme("light");
  const flowRef = useRef<ReactFlowInstance<FlowNode, FlowEdge> | null>(null);
  const [hover, setHover] = useState<GraphTarget | null>(null);
  const [selected, setSelected] = useState<GraphTarget | null>(null);
  const [placed, setPlaced] = useState<{
    graph: DomainGraph;
    layout: GraphLayoutResult;
  } | null>(null);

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

  const graphKey = useMemo(
    () =>
      `${graph.rootDomainId}:${graph.nodes.map((n) => n.id).join(",")}:${graph.edges.length}`,
    [graph],
  );

  useEffect(() => {
    if (!layout) return;
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => {
      raf2 = requestAnimationFrame(() => {
        void flowRef.current?.fitView({
          padding: 0.16,
          duration: 0,
          maxZoom: 1.1,
        });
      });
    });
    const timer = window.setTimeout(() => {
      void flowRef.current?.fitView({
        padding: 0.16,
        duration: 0,
        maxZoom: 1.1,
      });
    }, 60);
    return () => {
      cancelAnimationFrame(raf1);
      cancelAnimationFrame(raf2);
      window.clearTimeout(timer);
    };
  }, [layout, graphKey]);

  const ariaLabelConfig = useMemo<AriaLabelConfig>(
    () => ({
      "node.a11yDescription.default": t("domains.graph.a11y.node"),
      "node.a11yDescription.keyboardDisabled": t(
        "domains.graph.a11y.nodeKeyboard",
      ),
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
  const previewNeighbors = previewNodeId
    ? graph.neighbors.get(previewNodeId)
    : undefined;
  const previewEdge =
    preview?.kind === "edge"
      ? graph.edges.find((edge) => edge.id === preview.id)
      : undefined;
  const names = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node.name])),
    [graph.nodes],
  );

  function nodeIsFocused(id: string) {
    if (!preview) return false;
    if (previewNodeId) {
      return id === previewNodeId || Boolean(previewNeighbors?.has(id));
    }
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
      if (
        event.key === "Enter" &&
        selected?.kind === "node" &&
        selected.id === id
      ) {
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
    return graph.nodes.map((node) => {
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
        style: { width: box.width, height: box.height },
        ariaLabel: `${node.name}. ${t("domains.graph.a11y.node")}`,
        selected: selected?.kind === "node" && selected.id === node.id,
        data: {
          ...node,
          rootDomainId: graph.rootDomainId,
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
  }, [
    graph,
    layout,
    hasQuery,
    query,
    preview,
    previewNodeId,
    previewNeighbors,
    previewEdge,
    selected,
    onOpenEntity,
    onOpenChannel,
    t,
  ]);

  const edges: FlowEdge[] = useMemo(() => {
    if (!layout) return [];
    const pairCounts = new Map<string, number>();
    for (const edge of graph.edges) {
      const key = pairKey(edge.source, edge.target);
      pairCounts.set(key, (pairCounts.get(key) ?? 0) + 1);
    }
    const lanes = new Map<string, number>();
    const refDegrees = countEdgeKindDegrees(graph.edges, "entity_reference");
    const sparse = graph.edges.length <= SPARSE_EDGE_LIMIT;

    return graph.edges.map((edge) => {
      const key = pairKey(edge.source, edge.target);
      const lane = lanes.get(key) ?? 0;
      lanes.set(key, lane + 1);
      const active =
        (hover?.kind === "edge" && hover.id === edge.id) ||
        (selected?.kind === "edge" && selected.id === edge.id);
      const isHubEndpoint =
        (refDegrees.get(edge.source) ?? 0) > HUB_LABEL_DEGREE_LIMIT ||
        (refDegrees.get(edge.target) ?? 0) > HUB_LABEL_DEGREE_LIMIT;
      const showLabel =
        edge.kind === "entity_reference" &&
        (active || (!isHubEndpoint && sparse && pairCounts.get(key) === 1));
      const emphasized = previewNodeId
        ? edge.source === previewNodeId || edge.target === previewNodeId
        : previewEdge
          ? edge.id === previewEdge.id
          : false;
      const stroke = "var(--mantine-color-text)";
      const sourceName = names.get(edge.source) ?? edge.source;
      const targetName = names.get(edge.target) ?? edge.target;
      const kindLabel =
        edge.kind === "entity_reference"
          ? t("domains.graph.legendReference")
          : edge.kind === "channel_call"
            ? t("domains.graph.legendCall")
            : t("domains.graph.legendFlow");

      return {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        type: "relation",
        selectable: true,
        focusable: true,
        selected: selected?.kind === "edge" && selected.id === edge.id,
        ariaLabel: t("domains.graph.edgeAria", {
          kind: kindLabel,
          source: sourceName,
          target: targetName,
        }),
        data: {
          kind: edge.kind,
          role: edge.role,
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
          strokeDasharray:
            edge.kind === "entity_reference"
              ? "5 4"
              : edge.kind === "channel_call"
                ? "2 3"
                : undefined,
          opacity: preview && !emphasized ? 0.12 : emphasized ? 0.95 : 0.55,
        },
      };
    });
  }, [
    graph.edges,
    hover,
    selected,
    preview,
    previewNodeId,
    previewEdge,
    layout,
    names,
    t,
  ]);

  const selectedEdge =
    selected?.kind === "edge"
      ? (graph.edges.find((edge) => edge.id === selected.id) ?? null)
      : null;
  const selectedAnchor =
    selectedEdge && layout ? edgeAnchor(selectedEdge, layout) : null;

  return (
    <div
      className={styles.canvas}
      data-ready={layout ? "true" : "false"}
      onKeyDown={onCanvasKeyDown}
    >
      <div className={styles.canvasTools}>
        <Button
          size="xs"
          variant="default"
          leftSection={<FitViewIcon size={14} />}
          onClick={() =>
            void flowRef.current?.fitView({
              padding: 0.2,
              duration: 0,
              maxZoom: 1.1,
            })
          }
        >
          {t("domains.graph.a11y.fitView")}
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
        <span className={styles.legendItem}>
          <span className={styles.legendLineCall} />
          <span>{t("domains.graph.legendCall")}</span>
        </span>
      </div>

      <ReactFlow<FlowNode, FlowEdge>
        key={graphKey}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        colorMode={colorMode}
        minZoom={0.12}
        maxZoom={1.6}
        onInit={(instance) => {
          flowRef.current = instance;
          requestAnimationFrame(() => {
            void instance.fitView({ padding: 0.16, duration: 0, maxZoom: 1.1 });
          });
        }}
        fitView
        fitViewOptions={{ padding: 0.16, maxZoom: 1.1 }}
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
          setHover({ kind: "node", id: node.id });
        }}
        onNodeMouseLeave={(_, node) => {
          setHover((current) =>
            current?.kind === "node" && current.id === node.id ? null : current,
          );
        }}
        onEdgeMouseEnter={(_, edge) => setHover({ kind: "edge", id: edge.id })}
        onEdgeMouseLeave={(_, edge) => {
          setHover((current) =>
            current?.kind === "edge" && current.id === edge.id ? null : current,
          );
        }}
        onNodeClick={(_, node) => {
          setSelected({ kind: "node", id: node.id });
        }}
        onNodeDoubleClick={(_, node) => {
          openNode(node.id);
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
          nodeColor={() => "var(--mantine-color-gray-6)"}
        />
      </ReactFlow>
    </div>
  );
}

export type DomainRelationsTabProps = {
  domainId: string;
  domain: DomainTreeNode;
  tree: DomainTreeNode[];
  canReadEntities: boolean;
  canReadChannels: boolean;
};

export function DomainRelationsTab({ domainId }: DomainRelationsTabProps) {
  const t = useTranslate();
  const { push } = useConsoleNavigation();

  const [includeSubdomains, setIncludeSubdomains] = useState(true);
  const [includeIsolated, setIncludeIsolated] = useState(false);
  const [filter, setFilter] = useState<RelationFilter>("all");
  const [query, setQuery] = useState("");
  const [focusNodeId, setFocusNodeId] = useState<string | null>(null);

  const [data, setData] = useState<DomainRelationsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const loadRelations = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setFailed(false);
      try {
        const res = await fetchDomainRelations(
          domainId,
          {
            include_subdomains: includeSubdomains,
            include_isolated: includeIsolated,
          },
          { signal },
        );
        if (!signal?.aborted) {
          setData(res);
        }
      } catch (err) {
        if (!signal?.aborted) {
          setFailed(true);
          presentProblemNotification(t, err, {
            onRetry: () => {
              void loadRelations();
            },
          });
        }
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [domainId, includeSubdomains, includeIsolated, t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRelations(controller.signal);
    return () => controller.abort();
  }, [loadRelations]);

  useEffect(() => {
    setFocusNodeId(null);
  }, [domainId, includeSubdomains, includeIsolated, filter]);

  const fullGraph = useMemo(() => {
    if (!data) return null;
    return buildDomainGraph(data, { filter, includeIsolated });
  }, [data, filter, includeIsolated]);

  const isOverLimit = Boolean(
    fullGraph && fullGraph.nodes.length > FOCUS_MODE_THRESHOLD,
  );

  const activeFocusId =
    isOverLimit &&
    focusNodeId &&
    fullGraph?.nodes.some((n) => n.id === focusNodeId)
      ? focusNodeId
      : null;

  const displayGraph = useMemo(() => {
    if (!fullGraph) return null;
    if (isOverLimit) {
      return activeFocusId
        ? extractOneHopNeighborhood(fullGraph, activeFocusId)
        : null;
    }
    return fullGraph;
  }, [fullGraph, isOverLimit, activeFocusId]);

  const isolatedTotal =
    (data?.isolated_entity_count ?? 0) + (data?.isolated_channel_count ?? 0);

  const matchingFocusNodes = useMemo(() => {
    if (!fullGraph || !isOverLimit) return [];
    return fullGraph.nodes.filter((n) => nodeMatchesQuery(n, query));
  }, [fullGraph, isOverLimit, query]);

  const filterOptions = useMemo(
    () => [
      { value: "all", label: t("domains.graph.filterAll") },
      { value: "entity_references", label: t("domains.graph.filterEntityRefs") },
      {
        value: "channel_relations",
        label: t("domains.graph.filterChannelRels"),
      },
      { value: "cross_domain", label: t("domains.graph.filterCrossDomain") },
    ],
    [t],
  );

  return (
    <div className={styles.root} data-testid="domain-relations-tab">
      <div className={styles.toolbarBar}>
        <div className={styles.toolbarGroup}>
          <TextInput
            size="xs"
            miw={200}
            placeholder={t("domains.graph.searchPlaceholder")}
            leftSection={<SearchIcon size={14} />}
            rightSection={
              query ? (
                <UnstyledButton
                  aria-label={t("common.clear")}
                  onClick={() => setQuery("")}
                >
                  <CloseIcon size={13} />
                </UnstyledButton>
              ) : null
            }
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
          />
          <Select
            size="xs"
            w={200}
            value={filter}
            onChange={(val) =>
              setFilter((val as RelationFilter | null) ?? "all")
            }
            data={filterOptions}
            allowDeselect={false}
          />
          <Switch
            size="xs"
            label={t("domains.includeSubdomains")}
            checked={includeSubdomains}
            onChange={(event) =>
              setIncludeSubdomains(event.currentTarget.checked)
            }
          />
          <Switch
            size="xs"
            label={
              isolatedTotal > 0 && !includeIsolated
                ? t("domains.graph.showIsolatedWithCount", {
                    count: isolatedTotal,
                  })
                : t("domains.graph.showIsolated")
            }
            checked={includeIsolated}
            onChange={(event) =>
              setIncludeIsolated(event.currentTarget.checked)
            }
          />
        </div>

        {activeFocusId && fullGraph ? (
          <Group gap="xs">
            <Badge size="sm" variant="light">
              {t("domains.graph.focusBadge", {
                name:
                  fullGraph.nodes.find((n) => n.id === activeFocusId)?.name ??
                  activeFocusId,
              })}
            </Badge>
            <Button
              size="xs"
              variant="default"
              onClick={() => setFocusNodeId(null)}
            >
              {t("domains.graph.changeFocus")}
            </Button>
          </Group>
        ) : null}
      </div>

      {loading && !data ? (
        <Skeleton style={{ flex: 1, minHeight: "20rem" }} radius="md" />
      ) : failed && !data ? (
        <div className={styles.emptyState}>
          <Text size="sm" c="dimmed">
            {t("domains.loadFailed")}
          </Text>
          <Button size="xs" variant="default" onClick={() => void loadRelations()}>
            {t("common.retry")}
          </Button>
        </div>
      ) : isOverLimit && !activeFocusId ? (
        <div className={styles.focusPicker} data-testid="relations-focus-picker">
          <Stack gap={4}>
            <Text fw={600} size="sm">
              {t("domains.graph.focusTitle", {
                count: fullGraph?.nodes.length ?? 0,
                limit: FOCUS_MODE_THRESHOLD,
              })}
            </Text>
            <Text size="xs" c="dimmed">
              {t("domains.graph.focusDescription")}
            </Text>
          </Stack>
          <div className={styles.focusList}>
            {matchingFocusNodes.slice(0, 80).map((node) => {
              const Icon = node.kind === "entity" ? TableIcon : RouteIcon;
              return (
                <button
                  key={node.id}
                  type="button"
                  className={styles.focusOption}
                  onClick={() => setFocusNodeId(node.id)}
                >
                  <Group gap={6} wrap="nowrap" style={{ minWidth: 0 }}>
                    <Icon size={14} style={{ flexShrink: 0 }} />
                    <Text size="xs" fw={600} truncate>
                      {node.name}
                    </Text>
                  </Group>
                  <Text size="xs" c="dimmed" truncate>
                    {node.domainName ?? t("domains.graph.uncategorized")}
                  </Text>
                </button>
              );
            })}
          </div>
          {matchingFocusNodes.length === 0 ? (
            <Text size="xs" c="dimmed">
              {t("common.noMatch")}
            </Text>
          ) : null}
        </div>
      ) : !displayGraph || displayGraph.nodes.length === 0 ? (
        <div className={styles.emptyState}>
          <Text size="sm" c="dimmed">
            {t("domains.graph.emptyTitle")}
          </Text>
          {isolatedTotal > 0 && !includeIsolated ? (
            <Text size="xs" c="dimmed">
              {t("domains.graph.hiddenIsolatedNote", { count: isolatedTotal })}
            </Text>
          ) : null}
        </div>
      ) : (
        <DomainRelationGraph
          graph={displayGraph}
          query={query}
          onOpenEntity={(id) => push(`/console/entities/${id}`)}
          onOpenChannel={(id) => push(`/console/channels/${id}`)}
        />
      )}
    </div>
  );
}
