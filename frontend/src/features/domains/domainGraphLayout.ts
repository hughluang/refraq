import ELK from "elkjs/lib/elk.bundled.js";

import type { DomainGraph, GraphNode } from "./domainGraph";

export const ENTITY_WIDTH = 196;
export const ENTITY_HEIGHT = 56;
export const ENTITY_SUB_HEIGHT = 68;
export const CHANNEL_WIDTH = 168;
export const CHANNEL_HEIGHT = 46;
export const CHANNEL_SUB_HEIGHT = 62;

const ROOT_ID = "root";

export type PositionedBox = {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
};

export type GraphPoint = { x: number; y: number };

export type GraphLayoutResult = {
  nodes: Map<string, PositionedBox>;
  /** Absolute bend points for edges ELK was able to route. Missing entries fall back to a curve. */
  edges: Map<string, GraphPoint[]>;
};

type ElkChild = {
  id: string;
  width: number;
  height: number;
};

type ElkEdgeInput = {
  id: string;
  sources: string[];
  targets: string[];
};

type ElkRoot = {
  id: string;
  layoutOptions: Record<string, string>;
  children: ElkChild[];
  edges: ElkEdgeInput[];
};

type LaidEdge = {
  id?: string;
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
  "elk.separateConnectedComponents": "true",
  "elk.randomSeed": "1",
  "elk.spacing.nodeNode": "36",
  "elk.spacing.componentComponent": "48",
  "elk.layered.spacing.nodeNodeBetweenLayers": "52",
  "elk.padding": "[top=16,left=16,bottom=16,right=16]",
};

export function hasDomainSubLabel(
  node: GraphNode,
  rootDomainId: string,
): boolean {
  if (!node.inDomain) return true;
  return Boolean(node.domainId && node.domainId !== rootDomainId);
}

function assetSize(node: GraphNode, rootDomainId: string) {
  const hasSub = hasDomainSubLabel(node, rootDomainId);
  if (node.kind === "entity") {
    return {
      width: ENTITY_WIDTH,
      height: hasSub ? ENTITY_SUB_HEIGHT : ENTITY_HEIGHT,
    };
  }
  return {
    width: CHANNEL_WIDTH,
    height: hasSub ? CHANNEL_SUB_HEIGHT : CHANNEL_HEIGHT,
  };
}

export async function layoutDomainGraph(
  graph: DomainGraph,
): Promise<GraphLayoutResult> {
  if (graph.nodes.length === 0) {
    return { nodes: new Map(), edges: new Map() };
  }

  const elk = new ELK();
  const requested = new Map<string, { width: number; height: number }>();

  const children: ElkChild[] = [...graph.nodes]
    .sort(byId)
    .map((node) => {
      const size = assetSize(node, graph.rootDomainId);
      requested.set(node.id, size);
      return { id: node.id, width: size.width, height: size.height };
    });

  const root: ElkRoot = {
    id: ROOT_ID,
    layoutOptions: LAYERED_OPTIONS,
    children,
    edges: [...graph.edges]
      .sort(byId)
      .map((edge) => ({
        id: edge.id,
        sources: [edge.source],
        targets: [edge.target],
      })),
  };

  const laid = await layoutWithFallback(elk, root);
  return readLayout(laid, requested);
}

async function layoutWithFallback(
  elk: InstanceType<typeof ELK>,
  root: ElkRoot,
): Promise<LaidNode> {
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
  requested: Map<string, { width: number; height: number }>,
): GraphLayoutResult {
  const nodes = new Map<string, PositionedBox>();
  const edges = new Map<string, GraphPoint[]>();

  for (const child of laid.children ?? []) {
    if (!child.id) continue;
    const fallback = requested.get(child.id);
    nodes.set(child.id, {
      id: child.id,
      x: child.x ?? 0,
      y: child.y ?? 0,
      width: child.width ?? fallback?.width ?? ENTITY_WIDTH,
      height: child.height ?? fallback?.height ?? ENTITY_HEIGHT,
    });
  }

  for (const edge of laid.edges ?? []) {
    if (!edge.id) continue;
    const points = edgePoints(edge);
    if (points.length >= 2) {
      edges.set(edge.id, points);
    }
  }

  return { nodes, edges };
}

function edgePoints(edge: LaidEdge): GraphPoint[] {
  const points: GraphPoint[] = [];
  for (const section of edge.sections ?? []) {
    const next = [
      section.startPoint,
      ...(section.bendPoints ?? []),
      section.endPoint,
    ];
    for (const point of next) {
      const prev = points[points.length - 1];
      if (prev && prev.x === point.x && prev.y === point.y) continue;
      points.push(point);
    }
  }
  return points;
}
