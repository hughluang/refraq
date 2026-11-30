import ELK from "elkjs/lib/elk.bundled.js";

import type { DomainGraph } from "./domainGraph";

export const ENTITY_WIDTH = 188;
export const ENTITY_HEIGHT = 60;
export const CHANNEL_WIDTH = 156;
export const CHANNEL_HEIGHT = 44;

const REGION_MIN_WIDTH = 220;
const REGION_MIN_HEIGHT = 120;
const REGION_HEADER = 36;
const REGION_PAD = 20;
const OUTSIDE_CHANNEL_HEIGHT = 64;
const ROOT_ID = "root";

export type PositionedBox = {
  id: string;
  parentId: string | null;
  x: number;
  y: number;
  width: number;
  height: number;
};

export type GraphPoint = { x: number; y: number };

export type GraphLayoutResult = {
  regions: Map<string, PositionedBox>;
  nodes: Map<string, PositionedBox>;
  /** Absolute bend points for edges ELK was able to route. Missing entries fall back to a curve. */
  edges: Map<string, GraphPoint[]>;
};

type ElkChild = {
  id: string;
  width?: number;
  height?: number;
  layoutOptions?: Record<string, string>;
  children?: ElkChild[];
  edges?: ElkEdgeInput[];
};

type ElkEdgeInput = {
  id: string;
  sources: string[];
  targets: string[];
};

type LaidEdge = {
  id?: string;
  container?: string;
  sections?: Array<{
    startPoint: GraphPoint;
    endPoint: GraphPoint;
    bendPoints?: GraphPoint[];
  }>;
};

type LaidNode = {
  id?: string;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  children?: LaidNode[];
  edges?: LaidEdge[];
};

const byId = (a: { id: string }, b: { id: string }) => a.id.localeCompare(b.id);

const LAYERED_OPTIONS: Record<string, string> = {
  "elk.algorithm": "layered",
  "elk.direction": "RIGHT",
  "elk.edgeRouting": "ORTHOGONAL",
  "elk.hierarchyHandling": "INCLUDE_CHILDREN",
  "elk.separateConnectedComponents": "true",
  "elk.randomSeed": "1",
  "elk.spacing.nodeNode": "36",
  "elk.spacing.componentComponent": "48",
  "elk.layered.spacing.nodeNodeBetweenLayers": "48",
};

const REGION_LAYOUT: Record<string, string> = {
  ...LAYERED_OPTIONS,
  "elk.padding": `[top=${REGION_HEADER},left=${REGION_PAD},bottom=${REGION_PAD},right=${REGION_PAD}]`,
  "elk.nodeSize.constraints": "MINIMUM_SIZE",
  "elk.nodeSize.minimum": `(${REGION_MIN_WIDTH}, ${REGION_MIN_HEIGHT})`,
};

export async function layoutDomainGraph(graph: DomainGraph): Promise<GraphLayoutResult> {
  const elk = new ELK();
  const regionIds = new Set(graph.regions.map((region) => region.id));
  const requested = new Map<string, { width: number; height: number }>();

  function assetSize(node: DomainGraph["nodes"][number]) {
    return {
      width: node.kind === "entity" ? ENTITY_WIDTH : CHANNEL_WIDTH,
      height:
        node.kind === "entity"
          ? ENTITY_HEIGHT
          : node.inDomain
            ? CHANNEL_HEIGHT
            : OUTSIDE_CHANNEL_HEIGHT,
    };
  }

  function buildContainer(scopeId: string | null): ElkChild[] {
    const regions = graph.regions.filter((region) => region.parentId === scopeId);
    const assets = graph.nodes.filter((node) => node.parentId === scopeId);
    const children: ElkChild[] = [
      ...regions.map((region) => ({
        id: region.id,
        layoutOptions: REGION_LAYOUT,
        children: buildContainer(region.id),
      })),
      ...assets.map((node) => {
        const size = assetSize(node);
        requested.set(node.id, size);
        return { id: node.id, width: size.width, height: size.height };
      }),
    ];
    children.sort(byId);
    return children;
  }

  const root: ElkChild = {
    id: ROOT_ID,
    layoutOptions: {
      ...LAYERED_OPTIONS,
      "elk.padding": "[top=0,left=0,bottom=0,right=0]",
    },
    children: buildContainer(null),
    edges: [...graph.edges]
      .sort(byId)
      .map((edge) => ({ id: edge.id, sources: [edge.source], targets: [edge.target] })),
  };

  const laid = await layoutWithFallback(elk, root);
  return readLayout(laid, regionIds, requested);
}

async function layoutWithFallback(elk: InstanceType<typeof ELK>, root: ElkChild): Promise<LaidNode> {
  try {
    return await elk.layout(root);
  } catch {
    return await elk.layout({
      ...root,
      layoutOptions: {
        ...root.layoutOptions,
        "elk.algorithm": "force",
        "elk.edgeRouting": "POLYLINE",
      },
    });
  }
}

function readLayout(
  laid: LaidNode,
  regionIds: Set<string>,
  requested: Map<string, { width: number; height: number }>,
): GraphLayoutResult {
  const regions = new Map<string, PositionedBox>();
  const nodes = new Map<string, PositionedBox>();
  const origins = new Map<string, GraphPoint>();
  const routed: Array<{ id: string; container: string; points: GraphPoint[] }> = [];

  function visit(node: LaidNode, parentOrigin: GraphPoint, parentId: string | null) {
    const id = node.id ?? ROOT_ID;
    const x = node.x ?? 0;
    const y = node.y ?? 0;
    const origin = { x: parentOrigin.x + x, y: parentOrigin.y + y };
    origins.set(id, origin);

    if (id !== ROOT_ID) {
      const fallback = requested.get(id);
      const box: PositionedBox = {
        id,
        parentId,
        x,
        y,
        width: node.width ?? fallback?.width ?? (regionIds.has(id) ? REGION_MIN_WIDTH : 0),
        height: node.height ?? fallback?.height ?? (regionIds.has(id) ? REGION_MIN_HEIGHT : 0),
      };
      if (regionIds.has(id)) regions.set(id, box);
      else nodes.set(id, box);
    }

    for (const edge of node.edges ?? []) {
      const points = edgePoints(edge);
      if (!edge.id || points.length < 2) continue;
      routed.push({ id: edge.id, container: edge.container ?? id, points });
    }

    const childParent = id === ROOT_ID ? null : id;
    for (const child of node.children ?? []) visit(child, origin, childParent);
  }

  visit(laid, { x: 0, y: 0 }, null);

  const edges = new Map<string, GraphPoint[]>();
  for (const edge of routed) {
    const origin = origins.get(edge.container) ?? { x: 0, y: 0 };
    edges.set(
      edge.id,
      edge.points.map((point) => ({ x: origin.x + point.x, y: origin.y + point.y })),
    );
  }

  return { regions, nodes, edges };
}

function edgePoints(edge: LaidEdge): GraphPoint[] {
  const points: GraphPoint[] = [];
  for (const section of edge.sections ?? []) {
    const next = [section.startPoint, ...(section.bendPoints ?? []), section.endPoint];
    for (const point of next) {
      const prev = points[points.length - 1];
      if (prev && prev.x === point.x && prev.y === point.y) continue;
      points.push(point);
    }
  }
  return points;
}
