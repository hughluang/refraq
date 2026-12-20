import { useEffect, useMemo, useState, type RefObject } from "react";
import { canvasLayoutNode } from "./canvasLayout";
import { FRAME_MIN_HEIGHT, FRAME_MIN_WIDTH } from "./portLayout";
import { layoutGraph, type LayoutPlacement } from "./graphLayout";
import type { FlowNodeShape } from "./graphValidation";
import type { GraphEdge, NodeTypeSpec } from "./types";

type Measured = FlowNodeShape & { measured?: { width?: number; height?: number } };

// Geometry belongs to the view, including on the editor. Never emit a draft change.
export function useGraphLayout(
  nodes: Measured[],
  edges: GraphEdge[],
  catalog: NodeTypeSpec[],
  stage: RefObject<HTMLDivElement | null>,
  preview?: { nodes: Measured[]; edges: GraphEdge[] },
) {
  const [result, setResult] = useState({
    positions: new Map<string, LayoutPlacement>(),
    error: false,
  });
  const [headers, setHeaders] = useState<Record<string, number>>({});
  const frames = JSON.stringify(nodes.filter((n) => n.data.container).map((n) => n.id));
  useEffect(() => {
    const observer = new ResizeObserver((entries) => {
      setHeaders((prev) => {
        const updated = { ...prev };
        for (const entry of entries) {
          const id = entry.target.closest<HTMLElement>(".react-flow__node")?.dataset.id;
          if (id) updated[id] = (entry.target as HTMLElement).offsetHeight + 32;
        }
        return updated;
      });
    });
    for (const id of JSON.parse(frames)) {
      const header = stage.current?.querySelector(
        `[data-id="${CSS.escape(id)}"] .channel-flow-node__body`,
      );
      if (header) observer.observe(header);
    }
    return () => observer.disconnect();
  }, [frames, stage]);
  const types = new Map(catalog.map((s) => [s.type, s]));
  const layoutInput = (nodes: Measured[], edges: GraphEdge[]) => {
    const wired = new Set(
      edges.filter((e) => e.source.port === "error").map((e) => e.source.node_id),
    );
    return JSON.stringify({
      nodes: nodes.map((n) =>
        canvasLayoutNode(n, types.get(n.data.nodeType), wired.has(n.id), headers[n.id]),
      ),
      edges,
    });
  };
  const input = layoutInput(nodes, edges);
  const candidate = preview && layoutInput(preview.nodes, preview.edges);
  // Retrying the same layout after leaving a target starts a fresh request.
  const request = useMemo<Parameters<typeof layoutGraph>[0] | undefined>(
    () => candidate ? JSON.parse(candidate) : undefined,
    [candidate],
  );
  const [projection, setProjection] = useState<{
    request: Parameters<typeof layoutGraph>[0];
    positions: Map<string, LayoutPlacement> | null;
  }>();
  useEffect(() => {
    if (!request) return;
    let active = true;
    void layoutGraph(request)
      .then((positions) => {
        if (active) setProjection({ request, positions });
      })
      .catch(() => {
        if (active) setProjection({ request, positions: null });
      });
    return () => {
      active = false;
    };
  }, [request]);
  useEffect(() => {
    let active = true;
    const work: Parameters<typeof layoutGraph>[0] = JSON.parse(input);
    void layoutGraph(work)
      .then((positions) => {
        if (active) setResult({ positions, error: false });
      })
      .catch(() => {
        if (!active) return;
        setResult({
          error: true,
          positions: new Map(
            work.nodes.map((node, index) => [
              node.id,
              {
                position: { x: 0, y: index * 240 },
                width: FRAME_MIN_WIDTH,
                height: FRAME_MIN_HEIGHT,
              },
            ]),
          ),
        });
      });
    return () => {
      active = false;
    };
  }, [input]);
  const projected = projection && projection.request === request ? projection.positions : undefined;
  return {
    positions: result.positions,
    projected: projected ?? undefined,
    error: result.error || projected === null,
  };
}
