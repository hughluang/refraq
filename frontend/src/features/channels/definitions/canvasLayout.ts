import type { NodeTypeSpec } from "./types";
import type { FlowNodeData } from "./graphValidation";
import { layoutNodePorts, CARD_WIDTH, CARD_HEIGHT, type PortPlacement } from "./portLayout";
import type { LayoutNode } from "./graphLayout";

export function canvasLayoutNode(
  node: {
    id: string;
    parentId?: string;
    data: Pick<FlowNodeData, "container" | "trigger" | "onError" | "executionOrder">;
    measured?: { width?: number; height?: number };
  },
  spec: NodeTypeSpec | undefined,
  errorWired: boolean,
  headerHeight?: number,
): LayoutNode {
  const frame = node.data.container != null;
  const width = frame ? undefined : (node.measured?.width ?? CARD_WIDTH);
  const height = frame ? undefined : (node.measured?.height ?? CARD_HEIGHT);
  const ports = layoutNodePorts(
    spec?.inputs ?? (node.data.trigger ? [] : [{ port: "main" }]),
    (spec?.outputs ?? [{ port: "main" }]).filter(
      (port) => port.port !== "error" || node.data.onError === "error_output" || errorWired,
    ),
    { frame },
  );
  const portGeometry = ({ port, top, position }: PortPlacement) => {
    if (width === undefined || height === undefined) return { port };
    return {
      port,
      offset: { x: position === "left" ? 0 : width, y: (parseFloat(top) / 100) * height },
    };
  };
  return {
    id: node.id,
    parent: node.parentId,
    order: node.data.executionOrder,
    trigger: node.data.trigger,
    container: node.data.container,
    width,
    height,
    headerHeight,
    inputs: ports.inputs.map(portGeometry),
    outputs: ports.outputs.map(portGeometry),
  };
}
