"use client";

import {
  Modal,
  ActionIcon,
  Button,
  Menu,
  Paper,
  Stack,
  Text,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { usePermissions, useTranslate } from "@refinedev/core";
import {
  Background,
  BaseEdge,
  EdgeToolbar,
  Handle,
  MarkerType,
  NodeResizer,
  NodeToolbar,
  Position,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  ViewportPortal,
  applyEdgeChanges,
  applyNodeChanges,
  getBezierPath,
  useReactFlow,
  useStoreApi,
  type Connection,
  type Edge,
  type EdgeChange,
  type EdgeProps,
  type Node,
  type NodeChange,
  type NodeProps,
  type Viewport,
} from "@xyflow/react";
import {
  Fragment,
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useCallback,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

import "@xyflow/react/dist/style.css";
import "./ChannelCanvas.css";

import { EmptyState } from "@/components/feedback/EmptyState";
import { presentConsoleNotification } from "@/providers/notification-provider";
import { CanvasToolbar } from "@/features/channels/definitions/CanvasToolbar";
import { previewViewport } from "./previewViewport";
import { useGraphLayout } from "./useGraphLayout";
import { appendNodes, branches, linkProblem, planEdit, type Edit } from "./graphEdit";
import { snap, targets, type Magnet } from "./magneticTargets";
import type { GraphNode } from "./types";
import {
  formatShortcutChord,
  type ShortcutChord,
} from "@/features/channels/definitions/CanvasShortcuts";
import {
  parseFragment,
  pasteFragment,
  serializeFragment,
  type PasteSkip,
} from "@/features/channels/definitions/canvasClipboard";
import {
  canvasShortcutTarget,
  canvasViewportDuration,
} from "@/features/channels/definitions/useCanvasShortcuts";
import { NodePicker, type PickerEntry } from "@/features/channels/definitions/NodePicker";

import {
  createHistory,
  pushHistory,
  redoHistory,
  shouldCommitEdgeChanges,
  shouldCommitNodeChanges,
  undoHistory,
  type History,
} from "@/features/channels/definitions/canvasHistory";
import { defaultConfig, type SchemaObject } from "@/features/channels/definitions/configSchemaForm";
import {
  flowFromGraph,
  insertableTypes,
  localSubchannelOutputSchema,
  localSubchannelProblems,
  nodeRef,
  graphFromFlow,
  newGraphId,
  outputTargetTypes,
  type FlowNodeData,
  type FlowNodeShape,
  type FlowNoteShape,
  graphKey,
} from "@/features/channels/definitions/graphValidation";
import { publishedInboundPath } from "@/features/channels/definitions/inboundPath";
import { useNodeInspection } from "./useNodeInspection";
import { NodeConfigPanel } from "@/features/channels/definitions/NodeConfigPanel";
import {
  respondNodeOffered,
  returnNodeOffered,
} from "@/features/channels/definitions/paletteOffer";
import { familyTint, nodeTypeIcon } from "@/features/channels/definitions/nodeVisual";
import { MOTION_MS } from "@/theme/tokens";
import { listExecutions } from "@/features/channels/definitions/api";
import { latestExecutionQuery } from "@/features/channels/definitions/datasetView";
import {
  ResultRegion,
  SampleBar,
  UpstreamRegion,
  useNodeSample,
  type RunNodeInfo,
} from "@/features/channels/definitions/NodeRunRegions";
import type { PathSegment } from "@/features/channels/definitions/RunExecutionOutput";
import {
  executionCountByNode,
  phaseByNode,
  recordedKey,
  scopeRequest,
  type NodeRunPhase,
} from "@/features/channels/definitions/runSession";
import type { ChannelTemplatePreview } from "@/features/channels/definitions/TemplateRunPreview";
import { canAuthorNodeType } from "@/features/channels/definitions/nodePermission";
import { nodeTypeLabel } from "@/features/channels/definitions/nodeTypeCopy";
import {
  EACH_INSET,
  FRAME_MIN_HEIGHT,
  FRAME_MIN_WIDTH,
  layoutNodePorts,
  parentsFirst,
  type HandleSide,
  type PortPlacement,
} from "@/features/channels/definitions/portLayout";
import { presentNodeStatus, toneVariable, type Tone } from "@/components/display/statusTone";
import {
  AdjustmentsIcon,
  CheckIcon,
  CircleDashedIcon,
  ClockIcon,
  CloseIcon,
  CopyIcon,
  CutIcon,
  DuplicateIcon,
  ErrorIcon,
  FitViewIcon,
  LoaderIcon,
  NoteIcon,
  PasteIcon,
  PlayIcon,
} from "@/components/icons";
import { CanvasPlusIcon } from "@/features/channels/definitions/CanvasPlusIcon";
import { problemIdentity, type ProblemGraph } from "@/features/channels/definitions/problemLabel";
import {
  completionSamples,
  templateInsertion,
  upstreamOutputs,
} from "@/features/channels/definitions/templateLogic";
import { outputPath } from "@/features/channels/definitions/templateScope";
import type { TemplateCaret } from "@/features/channels/definitions/TemplateField";
import { useShowInstant } from "@/hooks/useFormatInstant";
import type {
  ChannelRunDetail,
  ContainerDeclaration,
  ExpressionContext,
  Graph,
  GraphProblem,
  InspectionFocus,
  NodeExecution,
  NodeSampleScopeLevel,
  NodeTypeSpec,
  RefinedPort,
} from "@/features/channels/definitions/types";

function copyContainer(
  container: ContainerDeclaration | null | undefined,
): ContainerDeclaration | null {
  if (container == null) return null;
  return { round_templates: [...container.round_templates] };
}

function sameContainer(
  left: ContainerDeclaration | null,
  right: ContainerDeclaration | null,
): boolean {
  if (left == null || right == null) return left == null && right == null;
  return (
    left.round_templates.length === right.round_templates.length &&
    left.round_templates.every((name, index) => name === right.round_templates[index])
  );
}

type ChannelNode = Node<FlowNodeData, "channel">;
type NoteData = { text: string };
type NoteCanvasNode = Node<NoteData, "note"> & { width: number; height: number };
type CanvasNode = ChannelNode | NoteCanvasNode;
type PlannedMagnet = Magnet & { change: NonNullable<ReturnType<typeof planEdit>> };
type PreviewSize = { id: string; width: number; height: number };

const NOTE_WIDTH = 240;
const NOTE_HEIGHT = 120;
const NOTE_MIN_WIDTH = 160;
const NOTE_MIN_HEIGHT = 80;
const NOTE_MAX_SIZE = 2000;

function isChannelNode(node: CanvasNode): node is ChannelNode {
  return node.type !== "note";
}

function isNoteNode(node: CanvasNode): node is NoteCanvasNode {
  return node.type === "note";
}

function candidateNodes(
  nodes: readonly FlowNodeShape[],
  previous: readonly CanvasNode[],
  isSelected: (id: string) => boolean,
  previewSize?: PreviewSize,
): ChannelNode[] {
  // Only measurements survive an edit. A new root node omits its old parentId.
  const measurements = new Map(previous.map((node) => [node.id, node.measured]));
  if (previewSize) {
    const { id, width, height } = previewSize;
    measurements.set(id, { width, height });
  }
  return nodes.map((node) => ({
    ...node,
    type: "channel",
    zIndex: 1,
    selected: isSelected(node.id),
    measured: measurements.get(node.id),
  }));
}

function noteCanvasNode(note: FlowNoteShape, selected: boolean): NoteCanvasNode {
  return {
    id: note.id,
    type: "note",
    position: note.position,
    width: note.width,
    height: note.height,
    style: { width: note.width, height: note.height },
    data: { text: note.data.text },
    selected,
    zIndex: 0,
    connectable: false,
  };
}

function settleNote(node: NoteCanvasNode): NoteCanvasNode {
  return {
    ...node,
    zIndex: 0,
    connectable: false,
    style: { ...node.style, width: node.width, height: node.height },
  };
}

type CanvasSnapshot = {
  nodes: CanvasNode[];
  edges: Edge[];
};

type ProblemHighlight = {
  nodeId: string | null;
  edgeId: string | null;
  key: string;
};

type PickerPlace =
  | { mode: "open" }
  | { mode: "beside"; sourceId: string }
  | { mode: "after-port"; sourceId: string; sourceHandle: string }
  | { mode: "insert-edge"; edgeId: string };

type PickerGhost = {
  position: { x: number; y: number };
  sourceId: string;
  sourceHandle: string;
};

type PickerState = {
  key: number;
  /** Toolbar and empty-canvas add toggle this picker shut and mark the button. */
  fromAdd: boolean;
  anchor: { x: number; y: number };
  preferAbove: boolean;
  place: PickerPlace;
  ghost: PickerGhost | null;
  returnFocusId: string | null;
};

export type PickerIntent =
  | { kind: "free" }
  | { kind: "afterPort"; sourceId: string; sourceHandle: string }
  | { kind: "insertOnEdge"; edgeId: string };

type CanvasMenuState =
  | { kind: "node"; nodeId: string; x: number; y: number }
  | { kind: "note"; nodeId: string; x: number; y: number }
  | { kind: "selection"; x: number; y: number }
  | { kind: "edge"; edgeId: string; x: number; y: number }
  | {
      kind: "pane";
      x: number;
      y: number;
      paste: "pending" | "ready" | "blocked";
      text: string;
    };

const SKIP_NOTE_MS = 4000;

const NODE_DRAG_THRESHOLD = 4;
const NUDGE_STEP = 8;
const NUDGE_SHIFT_STEP = 40;
const NUDGE_COALESCE_MS = 500;
/** How long an output add control stays after the pointer leaves the node. */
const PORT_ADD_HIDE_MS = 200;
const ARROW_DELTA: Record<string, { x: number; y: number }> = {
  ArrowUp: { x: 0, y: -1 },
  ArrowDown: { x: 0, y: 1 },
  ArrowLeft: { x: -1, y: 0 },
  ArrowRight: { x: 1, y: 0 },
};
const CANVAS_MIN_ZOOM = 0.25;
const CANVAS_MAX_ZOOM = 2;
const CHANNEL_EDGE_TYPE = "channel";
const CHANNEL_EDGE_MARKER = { type: MarkerType.ArrowClosed, color: "context-stroke" };

/** The engine keeps an `error` port dead unless `on_error` is `error_output`. */
function errorPortDormant(
  onError: string | undefined,
  sourceHandle: string | null | undefined,
): boolean {
  return sourceHandle === "error" && onError !== "error_output";
}
const nodeTypes = { channel: ChannelFlowNode, note: NoteFlowNode };
const edgeTypes = { [CHANNEL_EDGE_TYPE]: ChannelFlowEdge };
const PROBLEM_STROKE = "var(--refraq-tone-danger)";

function highlightTargets(problem: GraphProblem, active: ProblemHighlight): boolean {
  return active.nodeId
    ? problem.node_id === active.nodeId
    : problem.edge_id != null && problem.edge_id === active.edgeId;
}
const CanvasSurfaceContext = createContext<{
  editing: boolean;
  mutable: boolean;
  openNode: (nodeId: string) => void;
  openPickerAt: (screenPoint: { x: number; y: number }, intent: PickerIntent) => void;
  duplicateNode: (nodeId: string) => void;
  remove: (id: string) => void;
  badges: Map<string, string>;
  busyOutputs: ReadonlySet<string>;
  editingNoteId: string | null;
  draftNoteText: (noteId: string, text: string) => void;
  endNoteEdit: (noteId: string) => void;
}>({
  editing: false,
  mutable: false,
  openNode: () => {},
  openPickerAt: () => {},
  duplicateNode: () => {},
  remove: () => {},
  badges: new Map(),
  busyOutputs: new Set<string>(),
  editingNoteId: null,
  draftNoteText: () => {},
  endNoteEdit: () => {},
});
const CanvasCatalogContext = createContext<readonly NodeTypeSpec[]>([]);
const CanvasRunContext = createContext<{
  phases: ReadonlyMap<string, string>;
  counts: ReadonlyMap<string, number>;
  onRun: (nodeId: string) => void;
}>({
  phases: new Map(),
  counts: new Map(),
  onRun: () => {},
});

const CanvasMotionContext = createContext<{
  entering: ReadonlySet<string>;
  drawing: ReadonlySet<string>;
}>({
  entering: new Set(),
  drawing: new Set(),
});

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function idsAdded(before: readonly { id: string }[], after: readonly { id: string }[]): string[] {
  const known = new Set(before.map((item) => item.id));
  return after.flatMap((item) => (known.has(item.id) ? [] : [item.id]));
}

type Props = {
  graph: Graph;
  catalog: NodeTypeSpec[];
  /** Edit page keeps authoring chrome. Browse hides it. */
  appearance: "edit" | "browse";
  /** Draft mutations are allowed. */
  mutable: boolean;
  /**
   * Bumps after a draft save so the canvas adopts the stored graph without remounting.
   * Selection, the open side panel, the viewport, and undo history stay.
   */
  adoptToken?: number;
  problems: GraphProblem[];
  ports?: readonly RefinedPort[];
  context?: ExpressionContext | null;
  onChange: (graph: Graph) => void;
  sessionRun?: ChannelRunDetail | null;
  /** Null hides the template previews. */
  templatePreview?: ChannelTemplatePreview | null;
  onRun?: (nodeId: string) => void;
  /** Set on the editor canvas. */
  channelId?: string;
  /** Published graph. The inbound panel copies its hook path, not the draft path. */
  publishedGraph?: Graph | null;
  /** Selects this node once when the canvas opens. */
  focusNodeId?: string | null;
  /**
   * Run detail row selection. Opens `nodeId` at the selected execution.
   * `token` applies the request again for the same node.
   */
  runNodeFocus?: InspectionFocus | null;
  onInspect?: (focus: Omit<InspectionFocus, "token">) => void;
  onResolved?: (token: number, seq: number) => void;
  /**
   * Run detail. When set, including `null` before the host mounts, the node
   * panel is portaled into this element instead of covering the canvas.
   * Omit it on the editor, which keeps the overlay.
   */
  inspectorHost?: HTMLElement | null;
  /** Run detail. True while the node panel is mounted, including its leave. */
  onInspectorOpenChange?: (open: boolean) => void;
};

function InspectorFrame({
  external,
  host,
  children,
}: {
  external: boolean;
  host: HTMLElement | null | undefined;
  children: ReactNode;
}) {
  if (!external) return children;
  if (!host) return null;
  return createPortal(children, host);
}

export function ChannelCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <ChannelCanvasBody {...props} />
    </ReactFlowProvider>
  );
}

function ChannelCanvasBody({
  graph,
  catalog,
  appearance,
  mutable,
  adoptToken = 0,
  problems: serverProblems,
  ports = [],
  context = null,
  onChange,
  sessionRun = null,
  templatePreview = null,
  onRun = () => {},
  channelId,
  focusNodeId = null,
  publishedGraph = null,
  runNodeFocus = null,
  onInspect,
  onResolved,
  inspectorHost,
  onInspectorOpenChange,
}: Props) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const colorScheme = useComputedColorScheme("light", { getInitialValueInEffect: false });
  const { data: heldPermissions } = usePermissions<string[]>({});
  const {
    screenToFlowPosition, flowToScreenPosition, setCenter, getInternalNode,
    fitView, getViewport, setViewport,
  } = useReactFlow();
  const store = useStoreApi();
  const triggerTypes = useMemo(
    () => new Set(catalog.filter((item) => item.trigger).map((item) => item.type)),
    [catalog],
  );
  const containers = useMemo(() => {
    const map = new Map<string, ContainerDeclaration | null>();
    for (const item of catalog) map.set(item.type, item.container);
    return map;
  }, [catalog]);
  const declaredContainer = (typeId: string): ContainerDeclaration | null =>
    copyContainer(containers.get(typeId));
  const initial = useMemo(
    () => flowFromGraph(graph, triggerTypes, containers),
    // The canvas owns edits after mount. The parent remounts only when a draft is loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const seededNodes: CanvasNode[] = [
    ...initial.notes.map((note) => noteCanvasNode(note, false)),
    ...initial.nodes.map((node) => ({ ...node, type: "channel" as const, zIndex: 1 })),
  ];
  const seededEdges = channelEdges(initial.edges);
  const [nodes, setNodes] = useState<CanvasNode[]>(seededNodes);
  const [edges, setEdges] = useState<Edge[]>(seededEdges);
  const [enteringIds, setEnteringIds] = useState<ReadonlySet<string>>(() => new Set());
  const [drawingIds, setDrawingIds] = useState<ReadonlySet<string>>(() => new Set());
  const [configNodeId, setConfigNodeId] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [picker, setPicker] = useState<PickerState | null>(null);
  const [highlight, setHighlight] = useState<ProblemHighlight | null>(null);
  const [problemsDismissed, setProblemsDismissed] = useState(0);
  const [connectNote, setConnectNote] = useState<{
    x: number;
    y: number;
    message?: string;
  } | null>(null);
  const [skipNote, setSkipNote] = useState("");
  const [contextMenu, setContextMenu] = useState<CanvasMenuState | null>(null);
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);
  const nodesRef = useRef(nodes);
  const edgesRef = useRef(edges);
  const historyRef = useRef<History<CanvasSnapshot>>(
    createHistory(snapshotOf(seededNodes, seededEdges)),
  );
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null);
  const noteEditOrigin = useRef<{ id: string; text: string } | null>(null);
  const commitQueued = useRef(false);
  const flowRootRef = useRef<HTMLDivElement>(null);
  const closeTimerRef = useRef<number | null>(null);
  const closingRef = useRef(false);
  const focusReturnRef = useRef<string | null>(null);
  const cancelOverlayCloseRef = useRef<() => void>(() => {});
  const beginCloseRef = useRef<() => void>(() => {});
  const retainPickerRef = useRef(false);
  const pickerSeq = useRef(0);
  const skipTimer = useRef<number | null>(null);
  const pointerRef = useRef<{ x: number; y: number } | null>(null);
  const menuSeq = useRef(0);
  const highlightRef = useRef<ProblemHighlight | null>(highlight);
  nodesRef.current = nodes;
  edgesRef.current = edges;
  highlightRef.current = highlight;
  useEffect(() => {
    if (catalog.length === 0) return;
    const byType = new Map(catalog.map((item) => [item.type, item]));
    const current = nodesRef.current;
    let changed = false;
    const next = current.map((node) => {
      if (!isChannelNode(node)) return node;
      const spec = byType.get(node.data.nodeType);
      if (!spec) return node;
      const container = copyContainer(spec.container);
      if (node.data.trigger === spec.trigger && sameContainer(node.data.container, container)) {
        return node;
      }
      changed = true;
      return { ...node, data: { ...node.data, trigger: spec.trigger, container } };
    });
    if (!changed) return;
    nodesRef.current = next;
    setNodes(next);
  }, [catalog]);
  const settingsRef = useRef(graph.settings);
  settingsRef.current = graph.settings;
  const problems = useMemo(() => {
    if (!mutable) return serverProblems;
    const local = localSubchannelProblems(
      nodes.flatMap((node) =>
        isChannelNode(node)
          ? [{ id: node.id, type: node.data.nodeType, config: node.data.config }]
          : [],
      ),
      channelId,
    );
    if (local.length === 0) return serverProblems;
    const seen = new Set(
      serverProblems.map((item) => `${item.node_id ?? ""}:${item.path.join(".")}:${item.code}`),
    );
    return [
      ...serverProblems,
      ...local.filter(
        (item) => !seen.has(`${item.node_id ?? ""}:${item.path.join(".")}:${item.code}`),
      ),
    ];
  }, [mutable, nodes, serverProblems]);
  const problemKey = problems.map((problem) => problemIdentity(problem)).join("|");
  const highlightKey = highlight?.key ?? "";
  useEffect(() => {
    const active = highlightRef.current;
    const resolved =
      active != null && !problems.some((problem) => highlightTargets(problem, active))
        ? null
        : active;
    if (active && resolved == null) {
      highlightRef.current = null;
      setHighlight(null);
    }
    const painted = paintProblems(nodesRef.current, edgesRef.current, resolved);
    nodesRef.current = painted.nodes;
    edgesRef.current = painted.edges;
    setNodes(painted.nodes);
    setEdges(painted.edges);
    // problemKey and highlightKey are the stable digests. The arrays themselves are new each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [problemKey, highlightKey]);

  const graphOf = (nextNodes: CanvasNode[], nextEdges: Edge[]) =>
    graphFromFlow(
      nextNodes.filter(isChannelNode),
      nextEdges,
      settingsRef.current,
      nextNodes.filter(isNoteNode),
    );

  const emit = (nextNodes: CanvasNode[], nextEdges: Edge[]) =>
    onChange(graphOf(nextNodes, nextEdges));

  const graphNow = () => graphOf(nodesRef.current, edgesRef.current);

  const publishHistory = (next: History<CanvasSnapshot>) => {
    historyRef.current = next;
    setCanUndo(next.past.length > 0);
    setCanRedo(next.future.length > 0);
  };

  const pushSnap = () => {
    const snap = snapshotOf(nodesRef.current, edgesRef.current);
    if (sameSnapshot(historyRef.current.present, snap)) return;
    publishHistory(pushHistory(historyRef.current, snap));
  };

  const commitNow = () => {
    commitQueued.current = false;
    pushSnap();
  };

  const flushCommit = () => {
    if (!commitQueued.current) return;
    commitQueued.current = false;
    pushSnap();
  };

  const scheduleCommit = () => {
    if (commitQueued.current) return;
    commitQueued.current = true;
    queueMicrotask(() => {
      if (!commitQueued.current) return;
      commitQueued.current = false;
      pushSnap();
    });
  };

  const nudgeTimer = useRef<number | null>(null);

  const flushNudge = () => {
    if (nudgeTimer.current == null) return;
    window.clearTimeout(nudgeTimer.current);
    nudgeTimer.current = null;
    pushSnap();
  };

  const nudgeDirty = () =>
    !sameSnapshot(historyRef.current.present, snapshotOf(nodesRef.current, edgesRef.current));

  const scheduleNudgeCommit = () => {
    if (nudgeTimer.current != null) window.clearTimeout(nudgeTimer.current);
    nudgeTimer.current = window.setTimeout(() => {
      nudgeTimer.current = null;
      pushSnap();
    }, NUDGE_COALESCE_MS);
    // Undo during the burst flushes it first. Flags follow the uncommitted snap:
    // a burst that lands back on the current snapshot must not enable undo or hide redo.
    const dirty = nudgeDirty();
    setCanUndo(dirty || historyRef.current.past.length > 0);
    setCanRedo(!dirty && historyRef.current.future.length > 0);
  };

  const nudgeSelection = (dx: number, dy: number) => {
    if (!nodesRef.current.some((n) => n.selected && isNoteNode(n))) return;
    const next = nodesRef.current.map((n) =>
      n.selected && isNoteNode(n)
        ? { ...n, position: { x: n.position.x + dx, y: n.position.y + dy } }
        : n,
    );
    nodesRef.current = next;
    setNodes(next);
    emit(next, edgesRef.current);
    scheduleNudgeCommit();
  };

  const restore = (snap: CanvasSnapshot) => {
    cancelOverlayCloseRef.current();
    const painted = paintProblems(snap.nodes, snap.edges);
    nodesRef.current = painted.nodes;
    edgesRef.current = painted.edges;
    setNodes(painted.nodes);
    setEdges(painted.edges);
    forgetMotion();
    setConfigNodeId(painted.nodes.find((node) => node.selected && isChannelNode(node))?.id ?? null);
    emit(painted.nodes, painted.edges);
  };

  const undo = () => {
    flushNudge();
    flushCommit();
    const next = undoHistory(historyRef.current);
    if (next === historyRef.current) return;
    publishHistory(next);
    restore(next.present);
  };

  const redo = () => {
    // A dirty burst is an uncommitted edit. Flushing it would drop the redo stack
    // and then find nothing to redo. Leave both in place until the burst settles.
    if (nudgeTimer.current != null && nudgeDirty()) return;
    flushNudge();
    flushCommit();
    const next = redoHistory(historyRef.current);
    if (next === historyRef.current) return;
    publishHistory(next);
    restore(next.present);
  };

  const [magnet, setMagnet] = useState<{
    points: Magnet[];
    nodeId: string;
    over?: PlannedMagnet;
    name: string;
    x: number;
    y: number;
    detail: string;
  } | null>(null);
  const reveal = useRef<string | null>(null);
  const currentGraph = useMemo(() => graphOf(nodes, edges), [nodes, edges, graph.settings]);
  const landing = magnet?.over;
  const [previewSize, setPreviewSize] = useState<PreviewSize>();
  const projection = useMemo(() => {
    if (!landing || landing.change.choices) return;
    const graph = landing.change.graph;
    const flow = flowFromGraph(graph, triggerTypes, containers);
    const projectedNodes: CanvasNode[] = [
      ...nodes.filter(isNoteNode),
      ...candidateNodes(flow.nodes, nodes, (id) => id === magnet?.nodeId, previewSize),
    ];
    return { graph, edit: landing.edit, nodes: projectedNodes, edges: channelEdges(flow.edges) };
  }, [landing, previewSize, magnet?.nodeId, nodes, triggerTypes, containers]);
  const {
    positions,
    projected,
    error: layoutError,
  } = useGraphLayout(
    nodes.filter(isChannelNode),
    currentGraph.edges,
    catalog,
    flowRootRef,
    projection && { nodes: projection.nodes.filter(isChannelNode), edges: projection.graph.edges },
  );
  const view = projected && projection;
  const gestureViewport = useRef<Viewport | null>(null);
  const showViewport = useCallback((next: Viewport) => {
    const current = getViewport();
    if (current.x !== next.x || current.y !== next.y || current.zoom !== next.zoom) {
      void setViewport(next, { duration: 0 });
    }
  }, [getViewport, setViewport]);
  useLayoutEffect(() => {
    const base = gestureViewport.current;
    if (!base) return;
    const pane = flowRootRef.current?.querySelector(".react-flow");
    let next = base;
    if (pane && projected && view) {
      const rect = pane.getBoundingClientRect();
      const panels = Array.from(
        pane.querySelectorAll(".channel-canvas-toolbar, .react-flow__minimap"),
        (element) => {
          const { left, top, width, height } = element.getBoundingClientRect();
          return { x: left - rect.left, y: top - rect.top, width, height };
        },
      ).filter((panel) => panel.width && panel.height);
      const frames = new Set(
        view.nodes.flatMap((node) => (isChannelNode(node) && node.data.container ? [node.id] : [])),
      );
      next = previewViewport(
        base,
        { x: 0, y: 0, width: rect.width, height: rect.height },
        panels,
        projected,
        view.graph.edges,
        view.edit,
        CANVAS_MIN_ZOOM,
        frames,
      );
    }
    showViewport(next);
  }, [projected, view, showViewport]);

  const viewEdges = view?.edges ?? edges;
  const existingEdges = new Set(edges.map((e) => e.id));
  const measurePreview = (changes: NodeChange<CanvasNode>[]) => {
    for (const c of changes) {
      if (c.type !== "dimensions" || c.id !== magnet?.nodeId || !c.dimensions) continue;
      const { width, height } = c.dimensions;
      if (width && height && (previewSize?.width !== width || previewSize.height !== height)) {
        setPreviewSize({ id: c.id, width, height });
      }
    }
  };
  const viewGraph = view?.graph ?? currentGraph;
  const groups = useMemo(() => branches(viewGraph), [viewGraph]);
  const badges = new Map<string, string>();
  const flowNodes = parentsFirst(view?.nodes ?? nodes).map((node): CanvasNode => {
    if (isNoteNode(node)) return { ...node, draggable: mutable };
    const box = (projected ?? positions).get(node.id);
    const group = groups.get(node.id);
    const labels = [];
    if (box?.waiting) labels.push(t("channels.canvas.waiting"));
    if (group) labels.push(String(group.findIndex((n) => n.id === node.id) + 1));
    if (labels.length) badges.set(node.id, labels.join(" · "));
    return {
      ...node,
      draggable: false,
      parentId: box?.parentId,
      position: box?.position ?? node.position,
      style: node.data.container
        ? { width: box?.width ?? FRAME_MIN_WIDTH, height: box?.height ?? FRAME_MIN_HEIGHT }
        : undefined,
    };
  });
  const firstLayout = useRef(true);
  useEffect(() => {
    if (!positions.size) return;
    const frame = requestAnimationFrame(() => {
      const id = reveal.current ?? (firstLayout.current ? focusNodeId : null);
      reveal.current = null;
      const node = id ? getInternalNode(id) : undefined;
      if (node) ensureVisible(node.internals.positionAbsolute);
      else if (firstLayout.current) void fitView({ duration: 0 });
      firstLayout.current = false;
    });
    return () => cancelAnimationFrame(frame);
  }, [positions]);

  const adoptedToken = useRef(adoptToken);
  useEffect(() => {
    if (adoptedToken.current === adoptToken) return;
    adoptedToken.current = adoptToken;
    const nextGraph = graph;
    if (graphKey(graphNow()) === graphKey(nextGraph)) return;
    cancelOverlayCloseRef.current();
    const selectedNodeIds = new Set(
      nodesRef.current.filter((node) => node.selected).map((node) => node.id),
    );
    const selectedEdgeIds = new Set(
      edgesRef.current.filter((edge) => edge.selected).map((edge) => edge.id),
    );
    const flow = flowFromGraph(nextGraph, triggerTypes, containers);
    const adoptedNodes: CanvasNode[] = [
      ...flow.notes.map((note) => noteCanvasNode(note, selectedNodeIds.has(note.id))),
      ...flow.nodes.map((node) => ({
        ...node,
        type: "channel" as const,
        zIndex: 1,
        selected: selectedNodeIds.has(node.id),
      })),
    ];
    const adoptedEdges = channelEdges(
      flow.edges.map((edge) => ({
        ...edge,
        selected: selectedEdgeIds.has(edge.id),
      })),
    );
    const painted = paintProblems(adoptedNodes, adoptedEdges);
    nodesRef.current = painted.nodes;
    edgesRef.current = painted.edges;
    setNodes(painted.nodes);
    setEdges(painted.edges);
    forgetMotion();
    setConfigNodeId((current) =>
      current != null && painted.nodes.some((node) => node.id === current) ? current : null,
    );
    // The stored graph is one undo step ahead of the pre-save canvas, so undo
    // returns to that unsaved graph.
    pushSnap();
  }, [adoptToken, triggerTypes, containers, graph]);

  useEffect(() => {
    if (mutable) return;
    setPicker(null);
  }, [mutable]);

  useEffect(() => {
    if (mutable && appearance === "edit") return;
    setContextMenu((current) => (current?.kind === "edge" ? null : current));
  }, [mutable, appearance]);

  const clearHighlight = () => {
    if (highlightRef.current == null) return;
    highlightRef.current = null;
    setHighlight(null);
    const painted = paintProblems(nodesRef.current, edgesRef.current, null);
    nodesRef.current = painted.nodes;
    edgesRef.current = painted.edges;
    setNodes(painted.nodes);
    setEdges(painted.edges);
  };

  const centerOnHighlight = (active: ProblemHighlight) => {
    const centerOf = (nodeId: string) => {
      const node = getInternalNode(nodeId);
      if (!node) return null;
      return {
        x: node.internals.positionAbsolute.x + (node.measured.width ?? 0) / 2,
        y: node.internals.positionAbsolute.y + (node.measured.height ?? 0) / 2,
      };
    };
    if (active.nodeId) {
      const center = centerOf(active.nodeId);
      if (center) void setCenter(center.x, center.y, { duration: canvasViewportDuration() });
      return;
    }
    if (!active.edgeId) return;
    const edge = edgesRef.current.find((item) => item.id === active.edgeId);
    if (!edge) return;
    const source = centerOf(edge.source);
    const target = centerOf(edge.target);
    if (!source || !target) return;
    void setCenter((source.x + target.x) / 2, (source.y + target.y) / 2, {
      duration: canvasViewportDuration(),
    });
  };

  const focusProblem = (problem: GraphProblem) => {
    if (!problem.node_id && !problem.edge_id) return;
    cancelOverlayCloseRef.current();
    const next: ProblemHighlight = {
      nodeId: problem.node_id,
      edgeId: problem.node_id ? null : problem.edge_id,
      key: problemIdentity(problem),
    };
    highlightRef.current = next;
    setHighlight(next);
    const painted = paintProblems(
      nodesRef.current.map((node) => ({
        ...node,
        selected: next.nodeId != null && node.id === next.nodeId,
      })),
      edgesRef.current.map((edge) => ({
        ...edge,
        selected: next.edgeId != null && edge.id === next.edgeId,
      })),
      next,
    );
    nodesRef.current = painted.nodes;
    edgesRef.current = painted.edges;
    setNodes(painted.nodes);
    setEdges(painted.edges);
    setConfigNodeId(next.nodeId);
    setPicker(null);
    centerOnHighlight(next);
  };

  const focusedNode = useRef<string | null>(null);
  useEffect(() => {
    if (!focusNodeId || focusedNode.current === focusNodeId) return;
    if (!nodesRef.current.some((node) => node.id === focusNodeId)) return;
    focusedNode.current = focusNodeId;
    inspectLatest(focusNodeId);
    focusProblem({
      code: "focus",
      node_id: focusNodeId,
      edge_id: null,
      path: [],
      detail: "",
    });
  }, [focusNodeId]);

  const activeRef = useRef({ mutable, adoptToken });
  activeRef.current = { mutable, adoptToken };
  const [prompt, setPrompt] = useState<{
    title: string;
    detail: string;
    actions: { label: string; run: () => void }[];
  } | null>(null);
  const stopGesture = useRef<(() => void) | null>(null);
  useEffect(() => {
    setPrompt(null);
    activeRef.current = { mutable, adoptToken };
    return () => {
      activeRef.current.mutable = false;
      stopGesture.current?.();
    };
  }, [mutable, adoptToken]);
  const guard = () => {
    const before = JSON.stringify(graphNow());
    return () =>
      activeRef.current.mutable &&
      activeRef.current.adoptToken === adoptToken &&
      JSON.stringify(graphNow()) === before;
  };
  const install = (next: Graph, selected: string[]) => {
    flushNudge();
    flushCommit();
    const prior = nodesRef.current,
      priorEdges = edgesRef.current;
    const flow = flowFromGraph(next, triggerTypes, containers);
    const updated: CanvasNode[] = [
      ...flow.notes.map((n) => noteCanvasNode(n, selected.includes(n.id))),
      ...candidateNodes(flow.nodes, prior, (id) => selected.includes(id)),
    ];
    const links = channelEdges(flow.edges);
    nodesRef.current = updated;
    edgesRef.current = links;
    setNodes(updated);
    setEdges(links);
    setPicker(null);
    setConfigNodeId(null);
    clearHighlight();
    rememberEntering(idsAdded(prior, updated));
    rememberDrawing(idsAdded(priorEdges, links), links);
    emit(updated, links);
    commitNow();
  };
  const summary = (next: Graph) => {
    const before = graphNow();
    const name = new Map([...before.nodes, ...next.nodes].map((n) => [n.id, n.name]));
    const list = (a: Graph, b: Graph, sign: string) =>
      a.edges
        .filter((e) => !b.edges.some((other) => other.id === e.id))
        .map(
          (e) =>
            `${sign} ${name.get(e.source.node_id)} · ${e.source.port} → ${name.get(e.target.node_id)}`,
        );
    const scopes = next.nodes.flatMap((n) => {
      const old = before.nodes.find((item) => item.id === n.id);
      const root = t("channels.canvas.root");
      return old && old.parent !== n.parent
        ? [`${name.get(old.parent ?? "") ?? root} → ${name.get(n.parent ?? "") ?? root}`]
        : [];
    });
    return [...scopes, ...list(before, next, "−"), ...list(next, before, "+")].join("\n");
  };
  const reject = () =>
    setConnectNote({
      x: picker?.anchor.x ?? 12,
      y: picker?.anchor.y ?? 12,
      message: "channels.canvas.addRejected",
    });
  const submit = (request: Edit | PlannedMagnet, cut = false) => {
    if (!mutable) return;
    const current = guard();
    const { edit, change: result } =
      "change" in request ? request : { edit: request, change: planEdit(graphNow(), catalog, request) };
    setPicker(null);
    if (!result) {
      reject();
      return;
    }
    if (edit.kind === "place" && result.choices) {
      setPrompt({
        title: t("channels.canvas.choosePort"),
        detail: edit.node.name,
        actions: result.choices.map((output) => ({
          label: portLabel(t, output),
          run: () => {
            if (current()) submit({ ...edit, output });
          },
        })),
      });
      return;
    }
    const commit = async () => {
      if (!current()) return;
      if (cut && edit.kind === "delete" && !(await writeFragment(edit.ids))) return;
      if (!current()) return;
      const selected =
        edit.kind === "place" ? [edit.node.id] : edit.kind === "order" ? [edit.id] : [];
      reveal.current = selected[0] ?? null;
      install(result.graph, selected);
    };
    if (result.confirm) {
      setPrompt({
        title: t("channels.canvas." + result.confirm, { count: result.count }),
        detail: summary(result.graph),
        actions: [{ label: t("channels.canvas.apply"), run: () => void commit() }],
      });
    } else void commit();
  };
  const newNode = (spec: NodeTypeSpec): GraphNode => {
    const existing = graphNow().nodes;
    const label = nodeTypeLabel(t, spec);
    let name = label,
      i = 1;
    while (existing.some((n) => n.name === name)) name = label + " " + ++i;
    return {
      id: newGraphId("nd"),
      ref: nodeRef(
        spec.type,
        existing.map((n) => n.ref),
      ),
      name,
      type: spec.type,
      type_version: spec.type_version ?? 1,
      on_error: "stop",
      retry: null,
      execution_order: 0,
      config:
        spec.type === "trigger.inbound"
          ? {
              path: "",
              credential_id: "",
              response: { mode: "immediate", body: { kind: "static", text: "" } },
            }
          : defaultConfig(spec.config_schema as SchemaObject),
    };
  };
  const beginMagnet = (event: React.PointerEvent, node: GraphNode) => {
    if (!mutable || event.button !== 0 || !flowRootRef.current || stopGesture.current) return;
    const current = guard();
    const original = graphNow();
    const start = { x: event.clientX, y: event.clientY };
    const source = (event.target as Element).closest<HTMLElement>(".react-flow__node-channel");
    const box = source?.getBoundingClientRect();
    const scale = source && box?.width ? source.offsetWidth / box.width : 1;
    let points: PlannedMagnet[] | undefined;
    const move = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId) return;
      if (!points) {
        if (Math.hypot(e.clientX - start.x, e.clientY - start.y) < NODE_DRAG_THRESHOLD) return;
        if (!flowRootRef.current || !current()) {
          stop();
          return;
        }
        gestureViewport.current = getViewport();
        points = targets(flowRootRef.current, original, node).flatMap((point) => {
          const change = planEdit(original, catalog, point.edit);
          return change ? [{ ...point, change }] : [];
        });
        setPicker(null);
      }
      const at = { x: e.clientX, y: e.clientY };
      const over = snap(points, at);
      const preview = over && !over.change.choices ? over.change.graph : undefined;
      if (source && points.length) {
        source.classList.toggle("channel-node-moving", !preview);
        source.style.translate = preview
          ? ""
          : `${(at.x - start.x) * scale}px ${(at.y - start.y) * scale}px`;
      }
      const detail =
        over?.edit.kind === "order"
          ? t("channels.canvas.reorder") + " " + over.label
          : preview
            ? summary(preview)
            : (over?.label ?? "");
      setMagnet({ ...at, name: node.name, nodeId: node.id, points, over, detail });
    };
    const finish = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId) return;
      const hit = points && snap(points, { x: e.clientX, y: e.clientY });
      if (points) {
        const suppress = (click: MouseEvent) => {
          click.stopPropagation();
          click.preventDefault();
        };
        window.addEventListener("click", suppress, { once: true, capture: true });
        setTimeout(() => window.removeEventListener("click", suppress, true), 0);
      }
      stop();
      if (hit && current()) submit(hit);
    };
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        stop();
      }
    };
    const stop = () => {
      if (source) {
        source.classList.remove("channel-node-moving");
        source.style.removeProperty("translate");
      }
      const base = gestureViewport.current;
      gestureViewport.current = null;
      if (base) showViewport(base);
      setMagnet(null);
      setPreviewSize(undefined);
      stopGesture.current = null;
      window.removeEventListener("pointermove", move, true);
      window.removeEventListener("pointerup", finish, true);
      window.removeEventListener("pointercancel", stop, true);
      window.removeEventListener("keydown", cancel, true);
      window.removeEventListener("blur", stop);
      window.removeEventListener("wheel", stop, true);
      window.removeEventListener("resize", stop);
    };
    stopGesture.current = stop;
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", finish, true);
    window.addEventListener("pointercancel", stop, true);
    window.addEventListener("keydown", cancel, true);
    window.addEventListener("blur", stop);
    window.addEventListener("wheel", stop, true);
    window.addEventListener("resize", stop);
  };
  const orderTarget = (id: string, delta: number) => {
    const group = groups.get(id);
    return group?.[group.findIndex((n) => n.id === id) + delta]?.id;
  };
  const reorder = (id: string, delta: number) => {
    const to = orderTarget(id, delta);
    if (to) submit({ kind: "order", id, to });
  };
  const ensureVisible = (position: { x: number; y: number }) => {
    const pane = flowRootRef.current?.querySelector(".react-flow");
    if (!(pane instanceof HTMLElement)) return;
    const rect = pane.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8) return;
    const topLeft = flowToScreenPosition(position);
    const bottomRight = flowToScreenPosition({ x: position.x + 208, y: position.y + 56 });
    const inside =
      topLeft.x >= rect.left &&
      topLeft.y >= rect.top &&
      bottomRight.x <= rect.right &&
      bottomRight.y <= rect.bottom;
    if (inside) return;
    void setCenter(position.x + 104, position.y + 28, {
      zoom: store.getState().transform[2],
      duration: canvasViewportDuration(),
    });
  };

  const stagePoint = (screen: { x: number; y: number }) => {
    const stage = flowRootRef.current?.getBoundingClientRect();
    if (!stage) return screen;
    return { x: screen.x - stage.left, y: screen.y - stage.top };
  };

  const focusedNodeId = () => {
    const active = document.activeElement;
    if (!(active instanceof HTMLElement)) return null;
    const node = active.closest(".react-flow__node");
    return node instanceof HTMLElement ? node.getAttribute("data-id") : null;
  };

  const showPicker = (next: Omit<PickerState, "key">) => {
    if (!mutable || appearance !== "edit") return;
    retainPickerRef.current = true;
    queueMicrotask(() => {
      retainPickerRef.current = false;
    });
    pickerSeq.current += 1;
    cancelOverlayCloseRef.current();
    setConfigNodeId(null);
    setConnectNote(null);
    setPicker({ ...next, key: pickerSeq.current });
  };

  /** Named entry for a later canvas menu. Toolbar, Tab, and a dragged wire use their own openers. */
  function openPickerAt(screenPoint: { x: number; y: number }, intent: PickerIntent) {
    const anchor = stagePoint(screenPoint);
    if (intent.kind === "free") {
      showPicker({
        fromAdd: false,
        anchor,
        preferAbove: false,
        place: { mode: "open" },
        ghost: null,
        returnFocusId: focusedNodeId(),
      });
      return;
    }
    if (intent.kind === "afterPort") {
      showPicker({
        fromAdd: false,
        anchor,
        preferAbove: false,
        place: {
          mode: "after-port",
          sourceId: intent.sourceId,
          sourceHandle: intent.sourceHandle,
        },
        ghost: null,
        returnFocusId: intent.sourceId,
      });
      return;
    }
    const edge = edgesRef.current.find((item) => item.id === intent.edgeId);
    if (!edge) return;
    showPicker({
      fromAdd: false,
      anchor,
      preferAbove: false,
      place: { mode: "insert-edge", edgeId: edge.id },
      ghost: null,
      returnFocusId: focusedNodeId(),
    });
  }

  const openAddPicker = (screen: { x: number; y: number }, preferAbove: boolean) => {
    if (!mutable || appearance !== "edit") return;
    if (picker?.fromAdd) {
      beginCloseRef.current();
      return;
    }
    const selected = nodesRef.current.filter((node) => node.selected && isChannelNode(node));
    const place: PickerPlace =
      selected.length === 1 && selected[0]
        ? { mode: "beside", sourceId: selected[0].id }
        : { mode: "open" };
    showPicker({
      fromAdd: true,
      anchor: stagePoint(screen),
      preferAbove,
      place,
      ghost: null,
      returnFocusId: selected.length === 1 ? selected[0]!.id : focusedNodeId(),
    });
  };

  const openToolbarPicker = () => {
    const button = flowRootRef.current?.querySelector(".channel-canvas-toolbar__add");
    if (!(button instanceof HTMLElement)) return;
    const rect = button.getBoundingClientRect();
    openAddPicker({ x: rect.left, y: rect.top }, true);
  };

  const onNodesChange = (changes: NodeChange<CanvasNode>[]) => {
    changes = changes.filter(
      (c) =>
        c.type === "select" ||
        c.type === "dimensions" ||
        (mutable &&
          c.type === "position" &&
          nodesRef.current.some((n) => n.id === c.id && isNoteNode(n))),
    );
    const next = applyNodeChanges(changes, nodesRef.current).map((node) =>
      isNoteNode(node) ? settleNote(node) : node,
    );
    nodesRef.current = next;
    setNodes(next);
    const selected = next.find((node) => node.selected);
    setConfigNodeId((current) => {
      if (current == null) return null;
      const open = next.find((node) => node.id === current);
      if (!open) return null;
      // Pane click starts the leave, then React Flow deselects. Keep the overlay
      // mounted until that leave finishes. A removed node still closes now.
      if (closingRef.current) return current;
      return open.selected ? current : null;
    });
    const marked = highlightRef.current;
    if (marked && selected && selected.id !== marked.nodeId) clearHighlight();
    if (selected && !retainPickerRef.current) setPicker(null);
    if (
      !store.getState().multiSelectionActive &&
      selected &&
      edgesRef.current.some((edge) => edge.selected)
    ) {
      const cleared = edgesRef.current.map((edge) => ({ ...edge, selected: false }));
      edgesRef.current = cleared;
      setEdges(cleared);
    }
    if (noteEditOrigin.current && !next.some((node) => node.id === noteEditOrigin.current?.id)) {
      noteEditOrigin.current = null;
      setEditingNoteId(null);
    }
    const noteResizing = changes.some(
      (change) =>
        change.type === "dimensions" &&
        change.resizing === true &&
        next.some((node) => node.id === change.id && isNoteNode(node)),
    );
    const noteResizeEnded = changes.some(
      (change) =>
        change.type === "dimensions" &&
        change.resizing === false &&
        next.some((node) => node.id === change.id && isNoteNode(node)),
    );
    if (shouldCommitNodeChanges(changes) || noteResizeEnded) {
      emit(next, edgesRef.current);
      scheduleCommit();
    } else if (changes.some((change) => change.type === "position") || noteResizing) {
      emit(next, edgesRef.current);
    }
  };

  const onEdgesChange = (changes: EdgeChange[]) => {
    const next = applyEdgeChanges(changes, edgesRef.current);
    edgesRef.current = next;
    setEdges(next);
    const selected = next.find((edge) => edge.selected);
    const marked = highlightRef.current;
    if (marked && selected && selected.id !== marked.edgeId) clearHighlight();
    if (selected && !store.getState().multiSelectionActive) {
      focusReturnRef.current = null;
      setConfigNodeId(null);
      if (nodesRef.current.some((node) => node.selected)) {
        const cleared = nodesRef.current.map((node) => ({ ...node, selected: false }));
        nodesRef.current = cleared;
        setNodes(cleared);
      }
    }
    if (shouldCommitEdgeChanges(changes)) {
      emit(nodesRef.current, next);
      scheduleCommit();
    }
  };

  const onConnect = (c: Connection) => {
    if (mutable)
      submit({
        kind: "connect",
        source: { node_id: c.source, port: c.sourceHandle || "main" },
        target: { node_id: c.target, port: c.targetHandle || "main" },
      });
  };

  const onConnectEnd = (
    event: MouseEvent | TouchEvent,
    connectionState: {
      isValid: boolean | null;
      fromNode: { id: string } | null;
      fromHandle: { type: string; id?: string | null } | null;
    },
  ) => {
    if (!mutable || connectionState.isValid === true) return;
    if (!connectionState.fromNode || connectionState.fromHandle?.type !== "source") return;
    const point = eventPoint(event);
    if (!point) return;
    const under = document.elementFromPoint(point.x, point.y);
    if (!under?.closest(".react-flow")) return;
    const sourceHandle = connectionState.fromHandle.id || "main";
    const anchor = stagePoint(point);
    const nodeEl = under.closest(".react-flow__node");
    if (nodeEl instanceof HTMLElement) {
      const targetId = nodeEl.getAttribute("data-id");
      if (!targetId) return;
      const message = linkProblem(
        graphNow(),
        catalog,
        { node_id: connectionState.fromNode.id, port: sourceHandle },
        { node_id: targetId, port: "main" },
      );
      if (message) setConnectNote({ x: anchor.x + 12, y: anchor.y + 12, message });
      return;
    }
    const specs = outputTargetTypes(graphNow(), catalog, connectionState.fromNode.id, sourceHandle);
    if (specs.length === 0) {
      setConnectNote({ x: anchor.x + 12, y: anchor.y + 12 });
      return;
    }
    setConnectNote(null);
    releaseSelection();
    const position = screenToFlowPosition(point);
    showPicker({
      fromAdd: false,
      anchor,
      preferAbove: false,
      place: {
        mode: "after-port",
        sourceId: connectionState.fromNode.id,
        sourceHandle,
      },
      ghost: { position, sourceId: connectionState.fromNode.id, sourceHandle },
      returnFocusId: connectionState.fromNode.id,
    });
  };

  const releaseSelection = () => {
    if (nodesRef.current.some((node) => node.selected)) {
      const nextNodes = nodesRef.current.map((node) =>
        node.selected ? { ...node, selected: false } : node,
      );
      nodesRef.current = nextNodes;
      setNodes(nextNodes);
    }
    if (edgesRef.current.some((edge) => edge.selected)) {
      const nextEdges = edgesRef.current.map((edge) =>
        edge.selected ? { ...edge, selected: false } : edge,
      );
      edgesRef.current = nextEdges;
      setEdges(nextEdges);
    }
    setConfigNodeId(null);
  };

  const clearSelection = () => {
    releaseSelection();
    clearHighlight();
    setPicker(null);
    setProblemsDismissed((count) => count + 1);
  };

  const restoreNodeFocus = (nodeId: string | null) => {
    if (!nodeId) return;
    const node = flowRootRef.current?.querySelector(
      `.react-flow__node[data-id="${CSS.escape(nodeId)}"]`,
    );
    if (node instanceof HTMLElement) node.focus();
  };

  const cancelOverlayClose = () => {
    if (closeTimerRef.current != null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    closingRef.current = false;
    focusReturnRef.current = null;
    setLeaving(false);
  };
  cancelOverlayCloseRef.current = cancelOverlayClose;

  const finishOverlayClose = (nodeId: string | null, pickerAtClose: PickerState | null) => {
    closeTimerRef.current = null;
    closingRef.current = false;
    setLeaving(false);
    if (nodeId != null && nodesRef.current.some((node) => node.id === nodeId && node.selected)) {
      const nextNodes = nodesRef.current.map((node) =>
        node.id === nodeId ? { ...node, selected: false } : node,
      );
      nodesRef.current = nextNodes;
      setNodes(nextNodes);
    }
    setConfigNodeId((current) => (current === nodeId ? null : current));
    setPicker((current) => (current === pickerAtClose ? null : current));
  };

  const beginClose = () => {
    if (picker != null && configNodeId == null) {
      const returnId = picker.returnFocusId;
      setPicker(null);
      setConnectNote(null);
      restoreNodeFocus(returnId);
      return;
    }
    const overlayOpen = configNodeId != null || picker != null;
    if (!overlayOpen) {
      clearSelection();
      return;
    }
    if (closingRef.current) return;
    const nodeId = configNodeId;
    const pickerAtClose = picker;
    focusReturnRef.current = nodeId;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      clearSelection();
      return;
    }
    closingRef.current = true;
    clearHighlight();
    setProblemsDismissed((count) => count + 1);
    setLeaving(true);
    closeTimerRef.current = window.setTimeout(() => {
      finishOverlayClose(nodeId, pickerAtClose);
    }, MOTION_MS.base);
  };
  beginCloseRef.current = beginClose;

  const selected =
    nodes.find((node): node is ChannelNode => node.id === configNodeId && isChannelNode(node)) ??
    null;
  const selectedSpec = catalog.find((item) => item.type === selected?.data.nodeType);
  const overlayRef = useRef<HTMLDivElement>(null);
  const labelGraph = problemGraphOf(nodes, edges, catalog);
  const revealKey = selected != null && highlight?.nodeId === selected.id ? highlight.key : null;
  const outputSchemas = new Map<string, SchemaObject | null>();
  for (const port of ports) {
    if (port.direction !== "output") continue;
    outputSchemas.set(`${port.node_id}:${port.port}`, port.schema);
    if (port.port === "main") outputSchemas.set(port.node_id, port.schema);
  }
  for (const node of nodes) {
    if (!isChannelNode(node)) continue;
    const local = localSubchannelOutputSchema(node.data.nodeType, node.data.config);
    if (local && (node.data.nodeType === "trigger.subchannel" || !outputSchemas.has(node.id))) {
      outputSchemas.set(`${node.id}:main`, local);
      outputSchemas.set(node.id, local);
    }
  }
  const summaryKey = sessionRun ? recordedKey(sessionRun) : "";
  const [latestExecutions, setLatestExecutions] = useState<NodeExecution[]>([]);
  const latestExecutionKey = useRef("");
  useEffect(() => {
    if (!sessionRun || !channelId) {
      setLatestExecutions([]);
      return;
    }
    const queries = sessionRun.node_summaries.flatMap((summary) => {
      const query = latestExecutionQuery(summary);
      return query ? [query] : [];
    });
    if (queries.length === 0) {
      latestExecutionKey.current = summaryKey;
      setLatestExecutions([]);
      return;
    }
    let cancelled = false;
    void Promise.allSettled(
      queries.map((query) => listExecutions(channelId, sessionRun.run.job_id, query)),
    ).then((results) => {
      if (cancelled) return;
      latestExecutionKey.current = summaryKey;
      setLatestExecutions(
        results.flatMap((result) => (result.status === "fulfilled" ? result.value.items : [])),
      );
    });
    return () => {
      cancelled = true;
    };
  }, [sessionRun, channelId, summaryKey]);
  const latestStatus = useMemo(() => {
    const statuses = new Map<string, string>();
    for (const item of latestExecutions) statuses.set(item.node_id, item.status);
    return statuses;
  }, [latestExecutions]);
  const phases = useMemo(
    () =>
      sessionRun ? phaseByNode(sessionRun, sessionRun.graph ?? graph, latestStatus) : new Map(),
    [sessionRun, graph, latestStatus],
  );
  useEffect(() => {
    setDrawingIds((current) => {
      if (current.size === 0) return current;
      let changed = false;
      const next = new Set(current);
      for (const id of current) {
        const edge = edgesRef.current.find((item) => item.id === id);
        if (edge && phases.get(edge.target) === "running") {
          next.delete(id);
          changed = true;
        }
      }
      return changed ? next : current;
    });
  }, [phases]);
  useEffect(() => {
    const root = flowRootRef.current;
    if (!root) return;
    const onEnd = (event: Event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const name = "animationName" in event ? String(event.animationName) : "";
      if (name === "channel-flow-node-enter") {
        const id = target.closest(".react-flow__node")?.getAttribute("data-id");
        if (id) releaseEntering(id);
        return;
      }
      if (name === "channel-flow-edge-draw") {
        const id = target.closest(".react-flow__edge")?.getAttribute("data-id");
        if (id) releaseDrawing(id);
      }
    };
    root.addEventListener("animationend", onEnd);
    return () => root.removeEventListener("animationend", onEnd);
  });
  const counts = useMemo(
    () =>
      sessionRun ? executionCountByNode(sessionRun.node_summaries) : new Map<string, number>(),
    [sessionRun],
  );
  const [pinnedRounds, setPinnedRounds] = useState<Record<string, number>>({});
  const inspectLatest = (nodeId: string) => {
    if (!onInspect) return;
    const cached =
      latestExecutionKey.current === summaryKey
        ? latestExecutions.find((item) => item.node_id === nodeId)
        : undefined;
    onInspect(cached ? { nodeId, seq: cached.seq } : { nodeId });
  };
  const [adoptedRounds, setAdoptedRounds] = useState<Record<string, number>>({});
  const [roundTotals, setRoundTotals] = useState<Record<string, number>>({});
  const resolvedScope = useRef<NodeSampleScopeLevel[]>([]);
  const sampleScope = useMemo(
    () =>
      selected
        ? scopeRequest(
            graph.nodes.map((node) => ({
              id: node.id,
              parent: node.parent,
              container: declaredContainer(node.type),
            })),
            selected.id,
            pinnedRounds,
            resolvedScope.current,
          )
        : undefined,
    [catalog, graph.nodes, pinnedRounds, selected],
  );
  const browsing = appearance === "browse";
  const [showFocus, setShowFocus] = useState<InspectionFocus | null>(null);
  useEffect(() => {
    setShowFocus(null);
    setPinnedRounds({});
    setRoundTotals({});
    setAdoptedRounds({});
    resolvedScope.current = [];
  }, [sessionRun?.run.job_id, browsing]);
  const snapshot = sessionRun?.graph?.nodes.find((node) => node.id === selected?.id);
  const focus = runNodeFocus ?? showFocus;
  const activeFocus = selected && focus?.nodeId === selected.id ? focus : null;
  const inspect = (next: Omit<InspectionFocus, "token">) => {
    if (onInspect) onInspect(next);
    else setShowFocus((prior) => ({ ...next, token: (prior?.token ?? 0) + 1 }));
  };
  const matchesSnapshot = snapshot && snapshot.type === selected?.data.nodeType;
  const defaultFocus = !onInspect && selected ? { nodeId: selected.id, token: 0 } : null;
  const hasRoundInput = (selectedSpec?.container?.round_templates.length ?? 0) > 0;
  const history = useNodeInspection(
    channelId,
    sessionRun?.run.job_id,
    browsing && matchesSnapshot ? (activeFocus ?? defaultFocus) : null,
    summaryKey,
    Boolean(
      !onInspect &&
      snapshot &&
      JSON.stringify(snapshot.config) !== JSON.stringify(selected?.data.config),
    ),
    onResolved,
  );
  const draft = useNodeSample({
    channelId: channelId ?? "",
    jobId: sessionRun?.run.job_id ?? null,
    nodeId: selected?.id ?? null,
    graph,
    scope: sampleScope,
    recordedKey: summaryKey,
    containerRound:
      selected && hasRoundInput
        ? (pinnedRounds[selected.id] ?? adoptedRounds[selected.id] ?? 0)
        : undefined,
    enabled: Boolean(!browsing && channelId && sessionRun && selected),
  });
  const sampleState = browsing ? history : draft;
  useEffect(() => {
    const next = draft.sample;
    if (!next) return;
    resolvedScope.current = next.scope;
    setAdoptedRounds((current) => {
      let changed = false;
      const adopted = { ...current };
      for (const level of next.scope) {
        if (pinnedRounds[level.container_node_id] != null) continue;
        if (adopted[level.container_node_id] !== level.round) {
          adopted[level.container_node_id] = level.round;
          changed = true;
        }
      }
      return changed ? adopted : current;
    });
    setRoundTotals((current) => {
      let changed = false;
      const totals = { ...current };
      for (const level of next.scope) {
        if (totals[level.container_node_id] == null) {
          totals[level.container_node_id] = level.rounds_total;
          changed = true;
        }
      }
      return changed ? totals : current;
    });
  }, [pinnedRounds, draft.sample]);
  const draftRoundOf = useCallback(
    (containerId: string) =>
      pinnedRounds[containerId] ??
      adoptedRounds[containerId] ??
      sampleState.sample?.scope.find((level) => level.container_node_id === containerId)?.round ??
      0,
    [adoptedRounds, pinnedRounds, sampleState.sample],
  );
  const draftTotalOf = useCallback(
    (containerId: string) =>
      roundTotals[containerId] ??
      sampleState.sample?.scope.find((level) => level.container_node_id === containerId)
        ?.rounds_total ??
      0,
    [roundTotals, sampleState.sample],
  );
  const setDraftRound = useCallback((containerId: string, round: number) => {
    setPinnedRounds((current) =>
      current[containerId] === round ? current : { ...current, [containerId]: round },
    );
  }, []);
  const rememberRounds = useCallback((containerId: string, total: number) => {
    setRoundTotals((current) =>
      current[containerId] === total ? current : { ...current, [containerId]: total },
    );
  }, []);
  const scope = history.sample?.scope;
  const roundKey = JSON.stringify([sessionRun?.run.job_id, selected?.id, history.sample?.node.seq]);
  const roundOf = browsing
    ? (id: string) =>
        id === selected?.id
          ? (pinnedRounds[roundKey] ?? activeFocus?.container_round ?? 0)
          : (scope?.find((level) => level.container_node_id === id)?.round ?? 0)
    : draftRoundOf;
  const totalOf = browsing
    ? (id: string) =>
        id === selected?.id
          ? (roundTotals[roundKey] ?? 0)
          : (scope?.find((level) => level.container_node_id === id)?.rounds_total ?? 0)
    : draftTotalOf;
  const setRound = (id: string, round: number) => {
    if (!browsing) return setDraftRound(id, round);
    if (!selected) return;
    if (id === selected.id) {
      const seq = history.sample?.node.seq;
      if (seq == null) return;
      if (hasRoundInput) inspect({ nodeId: id, seq, container_round: round });
      else setDraftRound(roundKey, round);
    } else {
      const parent = scope?.find((level) => level.container_node_id === id);
      if (parent?.container_seq != null) {
        inspect({ nodeId: selected.id, container_seq: parent.container_seq, round });
      }
    }
  };
  const rememberHistoryRounds = useCallback(
    (_id: string, total: number) => {
      rememberRounds(roundKey, total);
    },
    [rememberRounds, roundKey],
  );
  const caretRef = useRef<TemplateCaret | null>(null);
  const [insertReady, setInsertReady] = useState(false);
  const onTemplateCaret = useCallback((caret: TemplateCaret | null) => {
    caretRef.current = caret;
    setInsertReady(caret != null);
  }, []);
  const onInsert = useCallback((ref: string, path: PathSegment[]) => {
    const caret = caretRef.current;
    if (!caret) return;
    const place = caret.read();
    caret.write(
      place.from,
      place.to,
      templateInsertion(place.text, place.head, outputPath(ref, path)),
    );
  }, []);
  const completion = useMemo(
    () => completionSamples(sampleState.sample?.upstream ?? []),
    [sampleState.sample],
  );
  const canvasNodes: RunNodeInfo[] = nodes.flatMap((node) =>
    isChannelNode(node)
      ? [
          {
            id: node.id,
            name: node.data.name,
            ref: node.data.ref,
            type: node.data.nodeType,
            parent: node.parentId,
            container: declaredContainer(node.data.nodeType),
          },
        ]
      : [],
  );
  const runNodes =
    browsing && matchesSnapshot && sessionRun?.graph
      ? sessionRun.graph.nodes.map((node) => ({
          id: node.id,
          ref: node.ref,
          name: node.name,
          type: node.type,
          parent: node.parent ?? undefined,
          container: declaredContainer(node.type),
        }))
      : canvasNodes;
  const overlayKey = selected?.id ?? null;
  const pickerKey = picker?.key ?? null;
  const externalInspector = inspectorHost !== undefined;
  useLayoutEffect(() => {
    onInspectorOpenChange?.(selected != null);
  }, [onInspectorOpenChange, selected]);
  useEffect(() => {
    if (overlayKey == null || leaving) return;
    overlayRef.current?.focus();
  }, [inspectorHost, overlayKey, leaving]);
  useEffect(() => {
    if (overlayKey != null || leaving || pickerKey != null) return;
    const nodeId = focusReturnRef.current;
    if (!nodeId) return;
    focusReturnRef.current = null;
    restoreNodeFocus(nodeId);
  }, [overlayKey, leaving, pickerKey]);
  useEffect(() => {
    if ((overlayKey == null && pickerKey == null) || leaving) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      beginCloseRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [overlayKey, pickerKey, leaving]);
  useEffect(() => {
    if (contextMenu == null) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      event.preventDefault();
      event.stopPropagation();
      menuSeq.current += 1;
      setContextMenu(null);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [contextMenu]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (!canvasShortcutTarget(event.target)) return;
      if (configNodeId != null || picker != null || leaving) return;
      clearSelection();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [configNodeId, picker, leaving]);
  useEffect(
    () => () => {
      if (closeTimerRef.current != null) window.clearTimeout(closeTimerRef.current);
      if (nudgeTimer.current != null) window.clearTimeout(nudgeTimer.current);
    },
    [],
  );
  const hasTrigger = nodes.some((node) => isChannelNode(node) && node.data.trigger);
  const pickerTypes = (): NodeTypeSpec[] => {
    if (!picker) return [];
    const paletteNodes = nodes.flatMap((node) =>
      isChannelNode(node)
        ? [{ type: node.data.nodeType, trigger: node.data.trigger, config: node.data.config }]
        : [],
    );
    const respondOffered = respondNodeOffered(paletteNodes);
    const returnOffered = returnNodeOffered(paletteNodes);
    const visible = catalog.filter((item) => {
      if (hasTrigger && item.trigger) return false;
      if (item.type === "action.respond" && !respondOffered) return false;
      if (item.type === "action.return" && !returnOffered) return false;
      return true;
    });
    const place = picker.place;
    if (place.mode === "after-port") {
      const reachable = new Set(
        outputTargetTypes(graphNow(), catalog, place.sourceId, place.sourceHandle).map(
          (item) => item.type,
        ),
      );
      return visible.filter((item) => reachable.has(item.type));
    }
    if (place.mode === "insert-edge") {
      const edge = edges.find((item) => item.id === place.edgeId);
      if (!edge) return [];
      const reachable = new Set(
        insertableTypes(graphNow(), catalog, {
          source: { node_id: edge.source, port: edge.sourceHandle || "main" },
          target: { node_id: edge.target, port: edge.targetHandle || "main" },
        }).map((item) => item.type),
      );
      return visible.filter((item) => reachable.has(item.type));
    }
    return visible;
  };
  const pickerEntries: PickerEntry[] = pickerTypes().map((item) => {
    const allowed = canAuthorNodeType(item.permission, heldPermissions);
    const reason =
      !allowed && item.permission
        ? t("channels.canvas.permissionRequired", { permission: item.permission })
        : "";
    return { spec: item, disabled: !allowed, reason };
  });

  const chooseSpec = (spec: NodeTypeSpec) => {
    if (!picker || !mutable || !canAuthorNodeType(spec.permission, heldPermissions)) return;
    const node = newNode(spec);
    const place = picker.place;
    if (place.mode === "insert-edge")
      return submit({ kind: "place", node, at: { kind: "edge", id: place.edgeId } });
    if (place.mode === "after-port")
      return submit({
        kind: "place",
        node,
        at: { kind: "port", source: { node_id: place.sourceId, port: place.sourceHandle } },
      });
    if (place.mode === "beside" && !spec.trigger) {
      const source = graphNow().nodes.find((n) => n.id === place.sourceId);
      const outputs =
        catalog
          .find((s) => s.type === source?.type)
          ?.outputs.filter((p) => p.port !== "error" || source?.on_error === "error_output") ?? [];
      const edits = outputs
        .map(
          (p) =>
            ({
              kind: "place",
              node,
              at: { kind: "port", source: { node_id: place.sourceId, port: p.port } },
            }) as const,
        )
        .filter((e) => planEdit(graphNow(), catalog, e));
      if (edits.length === 1) return submit(edits[0]);
      if (edits.length > 1) {
        setPicker(null);
        const current = guard();
        setPrompt({
          title: t("channels.canvas.choosePort"),
          detail: source?.name ?? "",
          actions: edits.map((edit) => ({
            label: portLabel(t, edit.at.source.port),
            run: () => {
              if (current()) submit(edit);
            },
          })),
        });
        return;
      }
    }
    submit({ kind: "place", node, at: { kind: "unlinked" } });
  };

  const selectAll = () => {
    const nextNodes = nodesRef.current.map((node) => ({ ...node, selected: true }));
    const nextEdges = edgesRef.current.map((edge) => ({ ...edge, selected: true }));
    nodesRef.current = nextNodes;
    edgesRef.current = nextEdges;
    setNodes(nextNodes);
    setEdges(nextEdges);
    if (nextNodes.length !== 1) setConfigNodeId(null);
  };

  const selectedNodeIds = () =>
    nodesRef.current.filter((node) => node.selected).map((node) => node.id);

  const showSkip = (skipped: PasteSkip) => {
    const parts: string[] = [];
    if (skipped.trigger > 0) {
      parts.push(t("channels.canvas.skipTrigger", { count: skipped.trigger }));
    }
    if (skipped.permission > 0) {
      parts.push(
        t("channels.canvas.skipPermission", {
          count: skipped.permission,
          permission: skipped.permissions.join(", "),
        }),
      );
    }
    if (skipped.unknown > 0) {
      parts.push(t("channels.canvas.skipUnknown", { count: skipped.unknown }));
    }
    if (parts.length === 0) return;
    if (skipTimer.current != null) window.clearTimeout(skipTimer.current);
    setSkipNote(parts.join(" "));
    skipTimer.current = window.setTimeout(() => {
      skipTimer.current = null;
      setSkipNote("");
    }, SKIP_NOTE_MS);
  };

  useEffect(
    () => () => {
      if (skipTimer.current != null) window.clearTimeout(skipTimer.current);
    },
    [],
  );

  const applyAdded = (result: ReturnType<typeof pasteFragment>) => {
    showSkip(result.skipped);
    if (result.nodes.length === 0 && result.notes.length === 0) return;
    const graph = graphNow();
    const next = appendNodes(graph, result.nodes);
    next.edges = [...graph.edges, ...result.edges];
    if (result.notes.length) next.notes = [...(graph.notes ?? []), ...result.notes];
    reveal.current = result.nodes[0]?.id ?? null;
    install(
      next,
      [...result.nodes, ...result.notes].map((n) => n.id),
    );
  };

  const duplicateIds = (ids: readonly string[]) => {
    if (!mutable || appearance !== "edit" || ids.length === 0) return;
    const fragment = serializeFragment(graphNow(), ids);
    applyAdded(pasteFragment(fragment, graphNow(), catalog, heldPermissions, null));
  };

  const writeFragment = async (ids: readonly string[]) => {
    if (ids.length === 0) return false;
    const text = JSON.stringify(serializeFragment(graphNow(), ids));
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      presentConsoleNotification({
        type: "error",
        title: t("channels.canvas.clipboardFailed"),
      });
      return false;
    }
  };

  const removeNodes = (ids: readonly string[], cut = false) => {
    if (ids.length) submit({ kind: "delete", ids: [...ids] }, cut);
  };

  const removeEdge = (edgeId: string) => {
    if (!edgesRef.current.some((edge) => edge.id === edgeId)) return;
    const nextEdges = edgesRef.current.filter((edge) => edge.id !== edgeId);
    edgesRef.current = nextEdges;
    setEdges(nextEdges);
    emit(nodesRef.current, nextEdges);
    commitNow();
  };

  const pasteText = (text: string) => {
    if (!mutable || appearance !== "edit") return;
    const fragment = parseFragment(text);
    if (!fragment) return;
    const point = pointerRef.current;
    applyAdded(
      pasteFragment(
        fragment,
        graphNow(),
        catalog,
        heldPermissions,
        point ? screenToFlowPosition(point) : null,
      ),
    );
  };

  const viewportCenter = () => {
    const pane = flowRootRef.current?.querySelector(".react-flow");
    const rect = pane instanceof HTMLElement ? pane.getBoundingClientRect() : null;
    if (!rect || rect.width < 8 || rect.height < 8) return { x: 160, y: 120 };
    return screenToFlowPosition({
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
    });
  };

  const addNote = (position: { x: number; y: number }) => {
    if (!mutable || appearance !== "edit") return;
    cancelOverlayCloseRef.current();
    clearHighlight();
    const created = noteCanvasNode(
      {
        id: newGraphId("nt"),
        position,
        width: NOTE_WIDTH,
        height: NOTE_HEIGHT,
        data: { text: "" },
      },
      true,
    );
    const nextNodes: CanvasNode[] = [
      ...nodesRef.current.map((node) => ({ ...node, selected: false })),
      created,
    ];
    const nextEdges = edgesRef.current.map((edge) => ({ ...edge, selected: false }));
    nodesRef.current = nextNodes;
    edgesRef.current = nextEdges;
    setNodes(nextNodes);
    setEdges(nextEdges);
    rememberEntering([created.id]);
    setConfigNodeId(null);
    setPicker(null);
    noteEditOrigin.current = { id: created.id, text: "" };
    setEditingNoteId(created.id);
    emit(nextNodes, nextEdges);
    commitNow();
  };

  const draftNoteText = (noteId: string, text: string) => {
    const next = nodesRef.current.map((node) =>
      isNoteNode(node) && node.id === noteId ? { ...node, data: { text } } : node,
    );
    nodesRef.current = next;
    setNodes(next);
  };

  const endNoteEdit = (noteId: string) => {
    const origin = noteEditOrigin.current;
    if (origin?.id === noteId) noteEditOrigin.current = null;
    setEditingNoteId((current) => (current === noteId ? null : current));
    const node = nodesRef.current.find((item) => item.id === noteId);
    if (
      !node ||
      !origin ||
      origin.id !== noteId ||
      !isNoteNode(node) ||
      node.data.text === origin.text
    ) {
      return;
    }
    emit(nodesRef.current, edgesRef.current);
    commitNow();
  };

  const selectOnly = (nodeId: string) => {
    const nextNodes = nodesRef.current.map((node) => ({ ...node, selected: node.id === nodeId }));
    const nextEdges = edgesRef.current.map((edge) => ({ ...edge, selected: false }));
    nodesRef.current = nextNodes;
    edgesRef.current = nextEdges;
    setNodes(nextNodes);
    setEdges(nextEdges);
  };

  const openNodeMenu = (nodeId: string, x: number, y: number) => {
    const selected = nodesRef.current.filter((node) => node.selected);
    const already = selected.some((node) => node.id === nodeId);
    if (already && selected.length > 1) {
      setContextMenu({ kind: "selection", x, y });
      return;
    }
    if (!already) selectOnly(nodeId);
    const target = nodesRef.current.find((node) => node.id === nodeId);
    setContextMenu(
      target && isNoteNode(target)
        ? { kind: "note", nodeId, x, y }
        : { kind: "node", nodeId, x, y },
    );
  };

  const openPaneMenu = (x: number, y: number) => {
    const seq = menuSeq.current + 1;
    menuSeq.current = seq;
    const canPaste = mutable && appearance === "edit";
    setContextMenu({ kind: "pane", x, y, paste: "pending", text: "" });
    if (!canPaste) return;
    const read = navigator.clipboard?.readText?.bind(navigator.clipboard);
    if (!read) {
      setContextMenu({ kind: "pane", x, y, paste: "blocked", text: "" });
      return;
    }
    void read().then(
      (text) => {
        if (menuSeq.current !== seq) return;
        setContextMenu((current) =>
          current?.kind === "pane" ? { ...current, paste: "ready", text } : current,
        );
      },
      () => {
        if (menuSeq.current !== seq) return;
        setContextMenu((current) =>
          current?.kind === "pane" ? { ...current, paste: "blocked", text: "" } : current,
        );
      },
    );
  };

  const closeMenu = () => {
    menuSeq.current += 1;
    setContextMenu(null);
  };

  const openNodeConfig = (nodeId: string) => {
    cancelOverlayClose();
    setConfigNodeId(nodeId);
    setPicker(null);
    const marked = highlightRef.current;
    if (marked && marked.nodeId !== nodeId) clearHighlight();
  };
  const openNode = (nodeId: string) => {
    openNodeConfig(nodeId);
    inspectLatest(nodeId);
  };
  const appliedRunFocus = useRef<number | null>(null);
  useEffect(() => {
    if (!runNodeFocus) {
      appliedRunFocus.current = null;
      return;
    }
    if (appliedRunFocus.current === runNodeFocus.token) return;
    appliedRunFocus.current = runNodeFocus.token;
    setPinnedRounds({});
    openNodeConfig(runNodeFocus.nodeId);
    selectOnly(runNodeFocus.nodeId);
  }, [runNodeFocus]);

  const onCanvasKeyDownCapture = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (mutable && canvasShortcutTarget(event.target)) {
      const ids = selectedNodeIds();
      if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        event.stopPropagation();
        if (ids.length) removeNodes(ids);
        else
          onEdgesChange(
            edgesRef.current.filter((e) => e.selected).map((e) => ({ type: "remove", id: e.id })),
          );
        return;
      }
      if (event.altKey && ids.length === 1 && ["ArrowUp", "ArrowDown"].includes(event.key)) {
        event.preventDefault();
        event.stopPropagation();
        reorder(ids[0], event.key === "ArrowUp" ? -1 : 1);
        return;
      }
    }
    const delta = ARROW_DELTA[event.key];
    if (!delta) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (!canvasShortcutTarget(event.target)) return;
    event.preventDefault();
    event.stopPropagation();
    if (!mutable) return;
    const step = event.shiftKey ? NUDGE_SHIFT_STEP : NUDGE_STEP;
    nudgeSelection(delta.x * step, delta.y * step);
  };

  const onCanvasKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Enter") return;
    const target = event.target;
    if (!(target instanceof HTMLElement) || !target.classList.contains("react-flow__node")) return;
    const nodeId = target.getAttribute("data-id");
    if (!nodeId) return;
    const focused = nodesRef.current.find((node) => node.id === nodeId);
    if (!focused || isNoteNode(focused)) return;
    if (nodesRef.current.filter((node) => node.selected).length > 1) return;
    openNode(nodeId);
  };

  const selectedNodes = nodes.filter((node) => node.selected);
  const adjacentTo = selectedNodes.length === 1 ? selectedNodes[0]!.id : null;
  const busyOutputs = new Set(
    viewEdges.map((edge) => `${edge.source}:${edge.sourceHandle || "main"}`),
  );
  const onErrorByNode = new Map(
    nodes.filter(isChannelNode).map((node) => [node.id, node.data.onError] as const),
  );
  const stageRect = flowRootRef.current?.getBoundingClientRect();
  const pickerFrame = { width: stageRect?.width ?? 0, height: stageRect?.height ?? 0 };

  return (
    <Stack gap={0} flex={1} mih={0} h="100%" w="100%" pos="relative">
      <CanvasSurfaceContext.Provider
        value={{
          editing: appearance === "edit",
          mutable,
          openNode,
          openPickerAt,
          duplicateNode: (nodeId) => duplicateIds([nodeId]),
          remove: (id) => removeNodes([id]),
          badges,
          busyOutputs,
          editingNoteId,
          draftNoteText,
          endNoteEdit,
        }}
      >
        <CanvasCatalogContext.Provider value={catalog}>
          <CanvasRunContext.Provider value={{ phases, counts, onRun }}>
            <CanvasMotionContext.Provider value={{ entering: enteringIds, drawing: drawingIds }}>
              <div
                ref={flowRootRef}
                data-magnet-active={magnet != null || undefined}
                data-layout-preview={view ? true : undefined}
                className={
                  appearance === "edit"
                    ? "channel-canvas-stage"
                    : "channel-canvas-stage channel-canvas-stage--browse"
                }
                onKeyDownCapture={onCanvasKeyDownCapture}
                onKeyDown={onCanvasKeyDown}
                onPointerDownCapture={(event) => {
                  const target = event.target as HTMLElement;
                  if (
                    target.closest(
                      "button,input,textarea,.react-flow__handle,.nodrag,.channel-node-config",
                    ) ||
                    event.shiftKey
                  )
                    return;
                  const id = target.closest<HTMLElement>(".react-flow__node-channel")?.dataset.id;
                  const node = id && graphNow().nodes.find((n) => n.id === id);
                  if (node) beginMagnet(event, node);
                }}
                onPointerDown={(event) => {
                  setConnectNote(null);
                  pointerRef.current = { x: event.clientX, y: event.clientY };
                }}
                onPointerMove={(event) => {
                  pointerRef.current = { x: event.clientX, y: event.clientY };
                }}
                onPointerLeave={() => {
                  pointerRef.current = null;
                }}
              >
                <ReactFlow
                  colorMode={colorScheme}
                  nodes={flowNodes}
                  edges={viewEdges.map((edge) => {
                    const connection = t("channels.canvas.edge", {
                      source: portLabel(t, edge.sourceHandle || "main"),
                      target: portLabel(t, edge.targetHandle || "main"),
                    });
                    const dormant = errorPortDormant(
                      onErrorByNode.get(edge.source),
                      edge.sourceHandle,
                    );
                    const idle = t("channels.canvas.errorPortIdle");
                    return {
                      ...edge,
                      ariaLabel: dormant ? `${connection} ${idle}` : connection,
                      className:
                        [
                          edge.className,
                          view && !existingEdges.has(edge.id) ? "channel-preview-edge" : "",
                          dormant ? "channel-flow-edge--dormant" : "",
                          phases.get(edge.target) === "running" ? "channel-flow-edge--live" : "",
                          drawingIds.has(edge.id) && phases.get(edge.target) !== "running"
                            ? "channel-flow-edge--draw"
                            : "",
                          phases.get(edge.source) === "dead" || phases.get(edge.target) === "dead"
                            ? "channel-flow-edge--settled"
                            : "",
                          adjacentTo != null &&
                          (edge.source === adjacentTo || edge.target === adjacentTo)
                            ? "channel-flow-edge--adjacent"
                            : "",
                        ]
                          .filter(Boolean)
                          .join(" ") || undefined,
                    };
                  })}
                  nodeTypes={nodeTypes}
                  edgeTypes={edgeTypes}
                  defaultEdgeOptions={{ type: CHANNEL_EDGE_TYPE, markerEnd: CHANNEL_EDGE_MARKER }}
                  onNodesChange={view ? measurePreview : onNodesChange}
                  onEdgesChange={view ? undefined : onEdgesChange}
                  onNodeClick={(event, node) => {
                    if (isNoteNode(node)) return;
                    if (event.shiftKey) return;
                    if (onInspect || configNodeId != null) openNode(node.id);
                  }}
                  onNodeDoubleClick={(_, node) => {
                    if (isNoteNode(node)) {
                      if (mutable && appearance === "edit") {
                        if (noteEditOrigin.current?.id !== node.id) {
                          noteEditOrigin.current = { id: node.id, text: node.data.text };
                        }
                        setEditingNoteId(node.id);
                      }
                      return;
                    }
                    if (nodesRef.current.filter((item) => item.selected).length > 1) return;
                    openNode(node.id);
                  }}
                  onConnect={onConnect}
                  onConnectEnd={onConnectEnd}
                  onPaneClick={beginClose}
                  onNodeContextMenu={(event, node) => {
                    event.preventDefault();
                    event.stopPropagation();
                    openNodeMenu(node.id, event.clientX, event.clientY);
                  }}
                  onSelectionContextMenu={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setContextMenu({ kind: "selection", x: event.clientX, y: event.clientY });
                  }}
                  onEdgeContextMenu={(event, edge) => {
                    event.preventDefault();
                    event.stopPropagation();
                    if (!mutable || appearance !== "edit") return;
                    setContextMenu({
                      kind: "edge",
                      edgeId: edge.id,
                      x: event.clientX,
                      y: event.clientY,
                    });
                  }}
                  onPaneContextMenu={(event) => {
                    event.preventDefault();
                    openPaneMenu(event.clientX, event.clientY);
                  }}
                  isValidConnection={isValidConnection}
                  nodesDraggable={mutable}
                  nodesConnectable={mutable}
                  elementsSelectable
                  nodeDragThreshold={NODE_DRAG_THRESHOLD}
                  nodeClickDistance={NODE_DRAG_THRESHOLD}
                  multiSelectionKeyCode="Shift"
                  selectionKeyCode="Shift"
                  selectionMode={SelectionMode.Partial}
                  deleteKeyCode={null}
                  zoomOnDoubleClick={false}
                  minZoom={CANVAS_MIN_ZOOM}
                  maxZoom={CANVAS_MAX_ZOOM}
                  fitView
                >
                  {appearance === "edit" ? <Background gap={16} /> : null}
                  {picker?.ghost ? <ConnectGhost ghost={picker.ghost} /> : null}
                  <CanvasToolbar
                    editing={appearance === "edit"}
                    mutable={mutable}
                    canUndo={canUndo}
                    canRedo={canRedo}
                    addExpanded={picker?.fromAdd ?? false}
                    onAdd={openToolbarPicker}
                    onAddNote={() => addNote(viewportCenter())}
                    onUndo={undo}
                    onRedo={redo}
                    onSelectAll={selectAll}
                    onCopy={() => {
                      void writeFragment(selectedNodeIds());
                    }}
                    onCut={() => {
                      const ids = selectedNodeIds();
                      removeNodes(ids, true);
                    }}
                    onDuplicate={() => duplicateIds(selectedNodeIds())}
                    onPaste={pasteText}
                    overlayOpen={
                      configNodeId != null || picker != null || leaving || contextMenu != null
                    }
                    catalog={catalog}
                    problems={problems}
                    problemGraph={labelGraph}
                    activeProblemKey={highlight?.key ?? null}
                    problemsDismissed={problemsDismissed}
                    onFocusProblem={focusProblem}
                    minZoom={CANVAS_MIN_ZOOM}
                    maxZoom={CANVAS_MAX_ZOOM}
                  />
                </ReactFlow>
                {prompt && mutable ? (
                  <Modal opened title={prompt.title} onClose={() => setPrompt(null)}>
                    <Stack>
                      <Text size="sm" style={{ whiteSpace: "pre-line" }}>
                        {prompt.detail}
                      </Text>
                      {prompt.actions.map((action, i) => (
                        <Button
                          key={i}
                          onClick={() => {
                            setPrompt(null);
                            action.run();
                          }}
                        >
                          {action.label}
                        </Button>
                      ))}
                      <Button variant="default" onClick={() => setPrompt(null)}>
                        {t("actions.cancel")}
                      </Button>
                    </Stack>
                  </Modal>
                ) : null}
                {magnet &&
                  createPortal(
                    <div className="channel-magnets">
                      {(!view ? magnet.points : []).map((p, i) => (
                        <span
                          key={i}
                          className="channel-magnet"
                          data-active={magnet.over === p}
                          style={{ left: p.x, top: p.y }}
                        >
                          {p.edit.kind === "order" ? "↕" : <CanvasPlusIcon />}
                        </span>
                      ))}
                      <Paper
                        shadow="md"
                        withBorder
                        p="xs"
                        style={{
                          position: "fixed",
                          left: view
                            ? magnet.x < window.innerWidth / 2
                              ? window.innerWidth - 296
                              : 16
                            : Math.max(0, Math.min(window.innerWidth - 300, magnet.x + 18)),
                          top: view
                            ? 16
                            : Math.max(0, Math.min(window.innerHeight - 160, magnet.y + 18)),
                          width: 280,
                        }}
                      >
                        <Text fw={600} size="sm">
                          {magnet.name}
                        </Text>
                        <Text size="xs" style={{ whiteSpace: "pre-line" }}>
                          {magnet.detail ||
                            t(
                              magnet.points.length
                                ? "channels.canvas.snap"
                                : "channels.canvas.noDrop",
                            )}
                        </Text>
                      </Paper>
                    </div>,
                    document.body,
                  )}
                {layoutError ? (
                  <Text role="alert" className="channel-canvas-clipboard-note" size="sm">
                    {t("channels.canvas.layoutFailed")}
                  </Text>
                ) : null}
                {connectNote ? (
                  <Text
                    className="channel-canvas-connect-note"
                    style={{ left: connectNote.x, top: connectNote.y }}
                    size="sm"
                    c="dimmed"
                    aria-live="polite"
                  >
                    {t(connectNote.message ?? "channels.canvas.connectNone")}
                  </Text>
                ) : null}
                {skipNote ? (
                  <Text
                    className="channel-canvas-clipboard-note"
                    size="sm"
                    c="dimmed"
                    aria-live="polite"
                  >
                    {skipNote}
                  </Text>
                ) : null}
                {contextMenu ? (
                  <CanvasContextMenu
                    menu={contextMenu}
                    order={
                      contextMenu.kind === "node" && mutable
                        ? [-1, 1]
                            .filter((d) => orderTarget(contextMenu.nodeId, d))
                            .map((d) => ({
                              label: t(d < 0 ? "channels.canvas.earlier" : "channels.canvas.later"),
                              run: () => {
                                closeMenu();
                                reorder(contextMenu.nodeId, d);
                              },
                            }))
                        : []
                    }
                    editing={appearance === "edit"}
                    mutable={mutable}
                    onClose={closeMenu}
                    onSettings={(nodeId) => {
                      closeMenu();
                      openNode(nodeId);
                    }}
                    onRun={(nodeId) => {
                      closeMenu();
                      onRun(nodeId);
                    }}
                    onDuplicate={() => {
                      const ids =
                        contextMenu.kind === "node" || contextMenu.kind === "note"
                          ? [contextMenu.nodeId]
                          : selectedNodeIds();
                      closeMenu();
                      duplicateIds(ids);
                    }}
                    onCopy={() => {
                      const ids =
                        contextMenu.kind === "node" || contextMenu.kind === "note"
                          ? [contextMenu.nodeId]
                          : selectedNodeIds();
                      closeMenu();
                      void writeFragment(ids);
                    }}
                    onCut={() => {
                      const ids =
                        contextMenu.kind === "node" || contextMenu.kind === "note"
                          ? [contextMenu.nodeId]
                          : selectedNodeIds();
                      closeMenu();
                      removeNodes(ids, true);
                    }}
                    onDeleteNodes={() => {
                      const ids =
                        contextMenu.kind === "node" || contextMenu.kind === "note"
                          ? [contextMenu.nodeId]
                          : selectedNodeIds();
                      closeMenu();
                      removeNodes(ids);
                    }}
                    onInsert={(edgeId, point) => {
                      closeMenu();
                      openPickerAt(point, { kind: "insertOnEdge", edgeId });
                    }}
                    onDeleteEdge={(edgeId) => {
                      closeMenu();
                      removeEdge(edgeId);
                    }}
                    onAdd={(point) => {
                      closeMenu();
                      openPickerAt(point, { kind: "free" });
                    }}
                    onAddNote={(point) => {
                      closeMenu();
                      addNote(screenToFlowPosition(point));
                    }}
                    onPaste={(text, point) => {
                      closeMenu();
                      const fragment = parseFragment(text);
                      if (!fragment) return;
                      applyAdded(
                        pasteFragment(
                          fragment,
                          graphNow(),
                          catalog,
                          heldPermissions,
                          screenToFlowPosition(point),
                        ),
                      );
                    }}
                    onFit={() => {
                      closeMenu();
                      void fitView({ duration: canvasViewportDuration() });
                    }}
                  />
                ) : null}
                {nodes.length === 0 ? (
                  <div className="channel-canvas-empty">
                    <EmptyState
                      message={t("channels.canvas.empty")}
                      action={
                        appearance === "edit" && mutable ? (
                          <Button
                            type="button"
                            size="xs"
                            variant="default"
                            onClick={(event) => {
                              const rect = event.currentTarget.getBoundingClientRect();
                              openAddPicker({ x: rect.left, y: rect.bottom }, false);
                            }}
                          >
                            {t("channels.canvas.add")}
                          </Button>
                        ) : null
                      }
                    />
                  </div>
                ) : null}
                {selected ? (
                  <InspectorFrame external={externalInspector} host={inspectorHost}>
                    <Paper
                      ref={overlayRef}
                      withBorder
                      shadow="md"
                      p="sm"
                      tabIndex={-1}
                      aria-label={selected.data.name}
                      className={[
                        "channel-node-config",
                        externalInspector ? "" : "channel-node-config--detail",
                        leaving ? "channel-node-config--leave" : "",
                      ]
                        .filter(Boolean)
                        .join(" ")}
                      aria-hidden={leaving || undefined}
                      onPointerDown={(event) => event.stopPropagation()}
                    >
                      <NodeConfigPanel
                        channelId={channelId}
                        nodeId={selected.id}
                        data={selected.data}
                        spec={selectedSpec ?? null}
                        schema={(selectedSpec?.config_schema as SchemaObject | undefined) ?? null}
                        editable={mutable}
                        canRun={appearance === "edit" ? mutable : null}
                        revealKey={revealKey}
                        problems={problems.filter((problem) => problem.node_id === selected.id)}
                        graph={labelGraph}
                        scope={{
                          nodes: upstreamOutputs(
                            selected.id,
                            nodes.flatMap((node) =>
                              isChannelNode(node)
                                ? [
                                    {
                                      id: node.id,
                                      ref: node.data.ref,
                                      name: node.data.name,
                                      parent: node.parentId,
                                      container: node.data.container,
                                    },
                                  ]
                                : [],
                            ),
                            edges.map((edge) => ({
                              source: edge.source,
                              target: edge.target,
                              sourcePort: edge.sourceHandle ?? undefined,
                              targetPort: edge.targetHandle ?? undefined,
                            })),
                            outputSchemas,
                            completion,
                          ),
                          context: {
                            channel: context?.channel ?? null,
                            run: context?.run ?? null,
                            platform: context?.platform ?? null,
                          },
                        }}
                        templatePreview={browsing ? null : templatePreview}
                        recordedInput={
                          sampleState.sample ? sampleState.sample.node.input : undefined
                        }
                        baselineConfig={sessionRun?.graph ? (snapshot?.config ?? {}) : null}
                        sampleScope={sampleScope}
                        runTime={
                          sessionRun?.run.started_at ? showInstant(sessionRun.run.started_at) : null
                        }
                        publishedHookPath={publishedInboundPath(publishedGraph, selected.id)}
                        onTemplateCaret={mutable ? onTemplateCaret : undefined}
                        phase={
                          browsing
                            ? (history.sample?.node.status ?? null)
                            : (phases.get(selected.id) ?? null)
                        }
                        sampleBar={
                          sessionRun && (!browsing || matchesSnapshot) ? (
                            <SampleBar
                              run={sessionRun.run}
                              nodeId={selected.id}
                              nodes={runNodes}
                              sample={sampleState.sample}
                              loading={sampleState.loading}
                              channelId={channelId ?? ""}
                              jobId={sessionRun.run.job_id}
                              roundOf={roundOf}
                              totalOf={totalOf}
                              onRound={setRound}
                            />
                          ) : null
                        }
                        upstream={
                          <UpstreamRegion
                            channelId={channelId ?? ""}
                            jobId={sessionRun?.run.job_id ?? null}
                            hasUpstream={
                              browsing && snapshot
                                ? Boolean(
                                    sessionRun?.graph?.edges.some(
                                      (edge) => edge.target.node_id === selected.id,
                                    ),
                                  )
                                : edges.some((edge) => edge.target === selected.id)
                            }
                            detail={sessionRun}
                            sample={sampleState.sample}
                            loading={sampleState.loading}
                            failure={sampleState.failure}
                            retry={sampleState.retry}
                            browsing={browsing}
                            catalog={catalog}
                            ports={ports}
                            roundOf={roundOf}
                            onOpenNode={(nodeId) => {
                              if (browsing) setPinnedRounds({});
                              const level = scope?.find(
                                (item) => item.container_node_id === nodeId,
                              );
                              if (browsing && level?.container_seq != null) {
                                inspect({
                                  nodeId,
                                  seq: level.container_seq,
                                  container_round: level.round,
                                });
                                openNodeConfig(nodeId);
                              } else {
                                openNode(nodeId);
                              }
                            }}
                            onInsert={mutable ? onInsert : undefined}
                            insertReady={insertReady}
                          />
                        }
                        result={
                          <ResultRegion
                            channelId={channelId ?? ""}
                            jobId={sessionRun?.run.job_id ?? null}
                            nodeId={selected.id}
                            nodeType={selected.data.nodeType}
                            nodes={runNodes}
                            detail={sessionRun}
                            sample={sampleState.sample}
                            loading={sampleState.loading}
                            failure={sampleState.failure}
                            retry={sampleState.retry}
                            browsing={browsing}
                            catalog={catalog}
                            ports={ports}
                            selectedRound={roundOf(selected.id)}
                            onRound={setRound}
                            onRoundsTotal={browsing ? rememberHistoryRounds : rememberRounds}
                            recordedKey={summaryKey}
                          />
                        }
                        onClose={beginClose}
                        onChange={(nodeId, data) => {
                          const next = nodesRef.current.map((node) =>
                            node.id === nodeId && isChannelNode(node) ? { ...node, data } : node,
                          );
                          nodesRef.current = next;
                          setNodes(next);
                          emit(next, edgesRef.current);
                          commitNow();
                        }}
                        onRun={onRun}
                      />
                    </Paper>
                  </InspectorFrame>
                ) : null}
                {picker ? (
                  <NodePicker
                    key={picker.key}
                    entries={pickerEntries}
                    anchor={picker.anchor}
                    frame={pickerFrame}
                    preferAbove={picker.preferAbove}
                    onStartDrag={(event, spec) => beginMagnet(event, newNode(spec))}
                    onSelect={chooseSpec}
                    onClose={beginClose}
                  />
                ) : null}
              </div>
            </CanvasMotionContext.Provider>
          </CanvasRunContext.Provider>
        </CanvasCatalogContext.Provider>
      </CanvasSurfaceContext.Provider>
    </Stack>
  );

  function paintProblems(
    currentNodes: CanvasNode[],
    currentEdges: Edge[],
    active: ProblemHighlight | null = highlightRef.current,
  ) {
    return {
      nodes: currentNodes.map((node) =>
        isNoteNode(node)
          ? node
          : {
              ...node,
              data: { ...node.data, problem: active?.nodeId === node.id },
            },
      ),
      edges: channelEdges(
        currentEdges.map((edge) => ({
          ...edge,
          style: active?.edgeId === edge.id ? { stroke: PROBLEM_STROKE } : undefined,
        })),
      ),
    };
  }

  function isValidConnection(connection: Connection | Edge) {
    if (!mutable) return false;
    return !linkProblem(
      graphNow(),
      catalog,
      { node_id: connection.source, port: connection.sourceHandle || "main" },
      { node_id: connection.target, port: connection.targetHandle || "main" },
    );
  }

  function rememberEntering(ids: readonly string[]) {
    if (ids.length === 0 || prefersReducedMotion()) return;
    setEnteringIds((current) => {
      const next = new Set(current);
      for (const id of ids) next.add(id);
      return next;
    });
  }

  function rememberDrawing(ids: readonly string[], pool: readonly Edge[]) {
    if (ids.length === 0 || prefersReducedMotion()) return;
    const fresh = ids.filter((id) => {
      const edge = pool.find((item) => item.id === id);
      return edge != null && phases.get(edge.target) !== "running";
    });
    if (fresh.length === 0) return;
    setDrawingIds((current) => {
      const next = new Set(current);
      for (const id of fresh) next.add(id);
      return next;
    });
  }

  function forgetMotion() {
    setEnteringIds((current) => (current.size === 0 ? current : new Set()));
    setDrawingIds((current) => (current.size === 0 ? current : new Set()));
  }

  function releaseEntering(id: string) {
    setEnteringIds((current) => {
      if (!current.has(id)) return current;
      const next = new Set(current);
      next.delete(id);
      return next;
    });
  }

  function releaseDrawing(id: string) {
    setDrawingIds((current) => {
      if (!current.has(id)) return current;
      const next = new Set(current);
      next.delete(id);
      return next;
    });
  }
}

function snapshotOf(nodes: CanvasNode[], edges: Edge[]): CanvasSnapshot {
  return {
    nodes: nodes.map((node) =>
      isNoteNode(node)
        ? {
            ...settleNote(node),
            position: { ...node.position },
            selected: Boolean(node.selected),
            data: { text: node.data.text },
          }
        : {
            ...node,
            position: { x: 0, y: 0 },
            selected: Boolean(node.selected),
            data: {
              ...node.data,
              problem: false,
              config: { ...node.data.config },
              retry: node.data.retry ? { ...node.data.retry } : null,
            },
          },
    ),
    edges: edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      sourceHandle: edge.sourceHandle,
      targetHandle: edge.targetHandle,
      selected: Boolean(edge.selected),
    })),
  };
}

function sameSnapshot(left: CanvasSnapshot, right: CanvasSnapshot): boolean {
  return JSON.stringify(structural(left)) === JSON.stringify(structural(right));
}

function structural(snap: CanvasSnapshot) {
  return {
    nodes: snap.nodes.map((node) =>
      isNoteNode(node)
        ? {
            id: node.id,
            x: node.position.x,
            y: node.position.y,
            width: node.width,
            height: node.height,
            text: node.data.text,
          }
        : {
            id: node.id,
            ref: node.data.ref,
            version: node.data.typeVersion,
            type: node.data.nodeType,
            executionOrder: node.data.executionOrder,
            name: node.data.name,
            config: node.data.config,
            onError: node.data.onError,
            retry: node.data.retry,
            trigger: node.data.trigger,
            parent: node.parentId ?? null,
          },
    ),
    edges: snap.edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      sourceHandle: edge.sourceHandle ?? null,
      targetHandle: edge.targetHandle ?? null,
    })),
  };
}

function eventPoint(event: MouseEvent | TouchEvent): { x: number; y: number } | null {
  if ("changedTouches" in event) {
    const touch = event.changedTouches[0];
    return touch ? { x: touch.clientX, y: touch.clientY } : null;
  }
  return { x: event.clientX, y: event.clientY };
}

function ConnectGhost({ ghost }: { ghost: PickerGhost }) {
  const { getInternalNode } = useReactFlow();
  const internal = getInternalNode(ghost.sourceId);
  const bounds = internal?.internals.handleBounds?.source ?? [];
  const handle = bounds.find((item) => (item.id ?? "main") === ghost.sourceHandle) ?? bounds[0];
  const sourceX = internal
    ? internal.internals.positionAbsolute.x +
      (handle ? handle.x + handle.width / 2 : (internal.measured.width ?? 208))
    : ghost.position.x;
  const sourceY = internal
    ? internal.internals.positionAbsolute.y +
      (handle ? handle.y + handle.height / 2 : (internal.measured.height ?? 56) / 2)
    : ghost.position.y + 28;
  const [path] = getBezierPath({
    sourceX,
    sourceY,
    targetX: ghost.position.x,
    targetY: ghost.position.y + 28,
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
  });
  return (
    <ViewportPortal>
      <svg
        className="channel-node-placeholder__edge"
        width={1}
        height={1}
        style={{ position: "absolute", overflow: "visible" }}
      >
        <path
          d={path}
          fill="none"
          stroke="var(--mantine-color-dimmed)"
          strokeDasharray="6 4"
          strokeWidth={1.5}
        />
      </svg>
      <div
        className="channel-node-placeholder"
        style={{
          position: "absolute",
          width: 208,
          height: 56,
          transform: `translate(${ghost.position.x}px, ${ghost.position.y}px)`,
        }}
      />
    </ViewportPortal>
  );
}

function CanvasContextMenu({
  order,
  menu,
  editing,
  mutable,
  onClose,
  onSettings,
  onRun,
  onDuplicate,
  onCopy,
  onCut,
  onDeleteNodes,
  onInsert,
  onDeleteEdge,
  onAdd,
  onAddNote,
  onPaste,
  onFit,
}: {
  order: { label: string; run: () => void }[];
  menu: CanvasMenuState;
  editing: boolean;
  mutable: boolean;
  onClose: () => void;
  onSettings: (nodeId: string) => void;
  onRun: (nodeId: string) => void;
  onDuplicate: () => void;
  onCopy: () => void;
  onCut: () => void;
  onDeleteNodes: () => void;
  onInsert: (edgeId: string, point: { x: number; y: number }) => void;
  onDeleteEdge: (edgeId: string) => void;
  onAdd: (point: { x: number; y: number }) => void;
  onAddNote: (point: { x: number; y: number }) => void;
  onPaste: (text: string, point: { x: number; y: number }) => void;
  onFit: () => void;
}) {
  const t = useTranslate();
  const command = /Mac|iPhone|iPad|iPod/.test(navigator.userAgent);
  const canMutate = editing && mutable;
  const point = { x: menu.x, y: menu.y };
  const hint = (chord: ShortcutChord) => (
    <Text size="xs" c="dimmed">
      {formatShortcutChord(chord, command)}
    </Text>
  );
  const entries: ReactNode[] = order.map((o) => (
    <Menu.Item key={o.label} onClick={o.run}>
      {o.label}
    </Menu.Item>
  ));
  if (menu.kind === "node") {
    entries.push(
      <Menu.Item
        key="settings"
        leftSection={<AdjustmentsIcon size={14} />}
        rightSection={hint({ key: "Enter" })}
        onClick={() => onSettings(menu.nodeId)}
      >
        {t("channels.node.settings")}
      </Menu.Item>,
    );
    if (editing) {
      entries.push(
        <Menu.Item
          key="run"
          disabled={!mutable}
          leftSection={<PlayIcon size={14} />}
          onClick={() => onRun(menu.nodeId)}
        >
          {t("channels.canvas.runToNode")}
        </Menu.Item>,
      );
    }
  }
  if ((menu.kind === "node" || menu.kind === "note" || menu.kind === "selection") && canMutate) {
    entries.push(
      <Menu.Item
        key="duplicate"
        leftSection={<DuplicateIcon size={14} />}
        rightSection={hint({ mod: true, key: "D" })}
        onClick={onDuplicate}
      >
        {t("channels.canvas.duplicate")}
      </Menu.Item>,
    );
  }
  if (menu.kind === "node" || menu.kind === "note" || menu.kind === "selection") {
    entries.push(
      <Menu.Item
        key="copy"
        leftSection={<CopyIcon size={14} />}
        rightSection={hint({ mod: true, key: "C" })}
        onClick={onCopy}
      >
        {t("channels.canvas.copy")}
      </Menu.Item>,
    );
  }
  if ((menu.kind === "node" || menu.kind === "note" || menu.kind === "selection") && canMutate) {
    entries.push(
      <Menu.Item
        key="cut"
        leftSection={<CutIcon size={14} />}
        rightSection={hint({ mod: true, key: "X" })}
        onClick={onCut}
      >
        {t("channels.canvas.cut")}
      </Menu.Item>,
      <Menu.Item
        key="delete"
        className="channel-canvas-menu__danger"
        leftSection={<CloseIcon size={14} />}
        rightSection={hint({ key: "Delete" })}
        onClick={onDeleteNodes}
      >
        {t("channels.node.delete")}
      </Menu.Item>,
    );
  }
  if (menu.kind === "edge" && canMutate) {
    entries.push(
      <Menu.Item
        key="insert"
        leftSection={<CanvasPlusIcon />}
        onClick={() => onInsert(menu.edgeId, point)}
      >
        {t("channels.canvas.insertNode")}
      </Menu.Item>,
      <Menu.Item
        key="delete-edge"
        className="channel-canvas-menu__danger"
        leftSection={<CloseIcon size={14} />}
        rightSection={hint({ key: "Delete" })}
        onClick={() => onDeleteEdge(menu.edgeId)}
      >
        {t("channels.node.delete")}
      </Menu.Item>,
    );
  }
  if (menu.kind === "pane") {
    if (canMutate) {
      entries.push(
        <Menu.Item key="add" leftSection={<CanvasPlusIcon />} onClick={() => onAdd(point)}>
          {t("channels.canvas.addHere")}
        </Menu.Item>,
        <Menu.Item
          key="add-note"
          leftSection={<NoteIcon size={14} />}
          onClick={() => onAddNote(point)}
        >
          {t("channels.canvas.addNote")}
        </Menu.Item>,
        <Menu.Item
          key="paste"
          disabled={menu.paste !== "ready"}
          leftSection={<PasteIcon size={14} />}
          rightSection={hint({ mod: true, key: "V" })}
          onClick={() => onPaste(menu.text, point)}
        >
          {t("channels.canvas.paste")}
        </Menu.Item>,
      );
    }
    entries.push(
      <Menu.Item
        key="fit"
        leftSection={<FitViewIcon size={14} />}
        rightSection={hint({ shift: true, key: "1" })}
        onClick={onFit}
      >
        {t("channels.canvas.fitView")}
      </Menu.Item>,
    );
  }
  if (entries.length === 0) return null;
  return (
    <Menu
      opened
      withinPortal
      position="bottom-start"
      offset={4}
      trapFocus={false}
      onClose={onClose}
    >
      <Menu.Target>
        <span
          aria-hidden
          style={{
            position: "fixed",
            left: menu.x,
            top: menu.y,
            width: 1,
            height: 1,
            pointerEvents: "none",
          }}
        />
      </Menu.Target>
      <Menu.Dropdown
        onContextMenu={(event) => {
          event.preventDefault();
        }}
      >
        {entries}
        {menu.kind === "pane" && menu.paste === "blocked" && canMutate ? (
          <Text size="xs" c="dimmed" px="sm" pb={4}>
            {t("channels.canvas.pasteShortcut")}
          </Text>
        ) : null}
      </Menu.Dropdown>
    </Menu>
  );
}

function problemGraphOf(
  nodes: CanvasNode[],
  edges: Edge[],
  catalog: readonly NodeTypeSpec[],
): ProblemGraph {
  return {
    nodes: nodes.flatMap((node) =>
      isChannelNode(node) ? [{ id: node.id, name: node.data.name, type: node.data.nodeType }] : [],
    ),
    configSchemas: Object.fromEntries(catalog.map((item) => [item.type, item.config_schema])),
    edges: edges.map((edge) => ({
      id: edge.id,
      source: { node_id: edge.source },
      target: { node_id: edge.target },
    })),
  };
}

function pointerStillOnEdge(target: EventTarget | null, edgeId: string): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest(".react-flow__edge")?.getAttribute("data-id") === edgeId) return true;
  if (target.closest(".react-flow__edge-toolbar")?.getAttribute("data-id") === edgeId) return true;
  if (target.closest(".channel-flow-edge__delete")?.getAttribute("data-edge-id") === edgeId)
    return true;
  return target.closest(".channel-flow-edge__insert")?.getAttribute("data-edge-id") === edgeId;
}

function channelEdges(edges: Edge[]): Edge[] {
  if (edges.every((edge) => edge.type === CHANNEL_EDGE_TYPE)) return edges;
  return edges.map((edge) =>
    edge.type === CHANNEL_EDGE_TYPE ? edge : { ...edge, type: CHANNEL_EDGE_TYPE },
  );
}

function ChannelFlowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  selected,
  style,
  markerEnd,
  markerStart,
  interactionWidth,
  deletable = true,
}: EdgeProps) {
  const t = useTranslate();
  const { editing, mutable, openPickerAt } = useContext(CanvasSurfaceContext);
  const { deleteElements } = useReactFlow();
  const drawing = useContext(CanvasMotionContext).drawing.has(id);
  const [hovered, setHovered] = useState(false);
  useLayoutEffect(() => {
    if (!drawing) return;
    const group = document.querySelector(`.react-flow__edge[data-id="${CSS.escape(id)}"]`);
    const path = group?.querySelector(".react-flow__edge-path");
    if (!(group instanceof SVGElement) || !(path instanceof SVGElement)) return;
    const measure = path as SVGElement & { getTotalLength?: () => number };
    if (typeof measure.getTotalLength !== "function") return;
    let length = 0;
    try {
      length = measure.getTotalLength();
    } catch {
      return;
    }
    if (!(length > 0)) return;
    group.style.setProperty("--channel-edge-length", `${length}`);
    path.style.animation = "none";
    void path.getBoundingClientRect();
    path.style.removeProperty("animation");
  }, [drawing, id]);
  const hideTimer = useRef<number | null>(null);
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  useEffect(
    () => () => {
      if (hideTimer.current != null) window.clearTimeout(hideTimer.current);
    },
    [],
  );

  const enter = () => {
    if (hideTimer.current != null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
    setHovered(true);
  };

  const leave = (event: { relatedTarget: EventTarget | null }) => {
    if (pointerStillOnEdge(event.relatedTarget, id)) return;
    if (hideTimer.current != null) window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null;
      setHovered(false);
    }, 80);
  };

  const visible = editing && deletable && (Boolean(selected) || hovered);

  return (
    <>
      <g onMouseEnter={enter} onMouseLeave={leave}>
        <BaseEdge
          id={id}
          path={path}
          style={style}
          markerEnd={markerEnd}
          markerStart={markerStart}
          interactionWidth={interactionWidth}
        />
      </g>
      {visible ? (
        <EdgeToolbar edgeId={id} x={labelX} y={labelY} isVisible className="nodrag nopan">
          <span className="channel-flow-edge__tools">
            {mutable ? (
              <FlowPlusButton
                className="channel-flow-edge__insert"
                edgeId={id}
                label={t("channels.canvas.insertNode")}
                onMouseEnter={enter}
                onMouseLeave={leave}
                onClick={(point) => openPickerAt(point, { kind: "insertOnEdge", edgeId: id })}
              />
            ) : null}
            <button
              type="button"
              className="channel-flow-edge__delete nodrag nopan"
              data-edge-id={id}
              aria-label={t("channels.node.delete")}
              disabled={!mutable}
              onMouseEnter={enter}
              onMouseLeave={leave}
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => {
                event.stopPropagation();
                void deleteElements({ edges: [{ id }] });
              }}
            >
              <CloseIcon size={10} />
            </button>
          </span>
        </EdgeToolbar>
      ) : null}
    </>
  );
}

function NodeToolButton({
  label,
  className,
  disabled = false,
  onClick,
  children,
}: {
  label: string;
  className: string;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip label={label} openDelay={200} withinPortal={false}>
      <ActionIcon
        type="button"
        variant="default"
        size="sm"
        className={`${className} nodrag nopan`}
        aria-label={label}
        disabled={disabled}
        onPointerDown={(event) => event.stopPropagation()}
        onClick={(event) => {
          event.stopPropagation();
          onClick();
        }}
      >
        {children}
      </ActionIcon>
    </Tooltip>
  );
}

function NoteFlowNode({ id, data, selected }: NodeProps<Node<NoteData, "note">>) {
  const t = useTranslate();
  const { editing, mutable, editingNoteId, draftNoteText, endNoteEdit } =
    useContext(CanvasSurfaceContext);
  const entering = useContext(CanvasMotionContext).entering.has(id);
  const fieldRef = useRef<HTMLTextAreaElement>(null);
  const live = editingNoteId === id;
  const canEdit = editing && mutable;

  useEffect(() => {
    if (!live) return;
    fieldRef.current?.focus();
  }, [live]);

  return (
    <div
      className={entering ? "channel-note channel-flow-node--entering" : "channel-note"}
      aria-label={t("channels.canvas.noteLabel")}
    >
      {selected && canEdit ? (
        <NodeResizer
          minWidth={NOTE_MIN_WIDTH}
          minHeight={NOTE_MIN_HEIGHT}
          maxWidth={NOTE_MAX_SIZE}
          maxHeight={NOTE_MAX_SIZE}
          color="var(--mantine-color-yellow-light-color)"
        />
      ) : null}
      {live ? (
        <textarea
          ref={fieldRef}
          className="channel-note__input nodrag nowheel"
          maxLength={4000}
          value={data.text}
          aria-label={t("channels.canvas.noteLabel")}
          placeholder={t("channels.canvas.notePlaceholder")}
          onChange={(event) => draftNoteText(id, event.currentTarget.value)}
          onBlur={() => endNoteEdit(id)}
          onKeyDown={(event) => {
            if (event.key !== "Escape") return;
            event.preventDefault();
            event.stopPropagation();
            event.currentTarget.blur();
          }}
        />
      ) : (
        <div className="channel-note__body">
          {data.text ? (
            data.text
          ) : (
            <span className="channel-note__placeholder">
              {t("channels.canvas.notePlaceholder")}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

function ChannelFlowNode({ id, data, selected }: NodeProps<ChannelNode>) {
  const t = useTranslate();
  const { editing, mutable, openNode, openPickerAt, duplicateNode, busyOutputs, remove, badges } =
    useContext(CanvasSurfaceContext);
  const catalog = useContext(CanvasCatalogContext);
  const spec = catalog.find((item) => item.type === data.nodeType);
  const [hovered, setHovered] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const hideTimer = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (hideTimer.current != null) window.clearTimeout(hideTimer.current);
    },
    [],
  );
  const showAdd = () => {
    if (hideTimer.current != null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
    setHovered(true);
  };
  const scheduleHideAdd = (event: { relatedTarget: EventTarget | null }) => {
    const next = event.relatedTarget;
    const root = rootRef.current;
    if (root != null && next instanceof Node && root.contains(next)) return;
    if (hideTimer.current != null) window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null;
      setHovered(false);
    }, PORT_ADD_HIDE_MS);
  };
  const inputs = spec ? spec.inputs : data.trigger ? [] : [{ port: "main", description: "" }];
  const outputs = spec ? spec.outputs : [{ port: "main", description: "" }];
  const frame = data.container != null;
  const errorWired = busyOutputs.has(`${id}:error`);
  const showError = data.onError === "error_output" || errorWired;
  const laid = layoutNodePorts(
    inputs,
    showError ? outputs : outputs.filter((port) => port.port !== "error"),
    { frame },
  );
  const errorIdle = showError && errorPortDormant(data.onError, "error");
  const run = useContext(CanvasRunContext);
  const entering = useContext(CanvasMotionContext).entering.has(id);
  const phase = run.phases.get(id);
  const phaseSeen = useRef(false);
  const phasePrior = useRef<string | null>(null);
  const [pop, setPop] = useState(false);
  useEffect(() => {
    const next = phase ?? null;
    if (!phaseSeen.current) {
      phaseSeen.current = true;
      phasePrior.current = next;
      return;
    }
    const prior = phasePrior.current;
    phasePrior.current = next;
    if (next === "succeeded" && (prior === "running" || prior == null) && !prefersReducedMotion()) {
      setPop(true);
    } else if (next !== "succeeded") {
      setPop(false);
    }
  }, [phase]);
  const presented = phase ? presentNodeStatus(phase) : null;
  const phaseStatus = presented
    ? {
        tone: presented.tone,
        labelKey: phase === "waiting" ? "channels.canvas.phase.waiting" : presented.labelKey,
      }
    : null;
  const count = run.counts.get(id) ?? 0;
  const onRun = run.onRun;
  const depth = Math.max(laid.inputs.length, laid.outputs.length, 1);
  const emphasis = data.problem
    ? "channel-flow-node--problem"
    : selected
      ? "channel-flow-node--selected"
      : "";
  const className = [
    "channel-flow-node",
    mutable && !frame ? "nopan channel-flow-node--movable" : "",
    frame ? "channel-flow-node--frame" : "",
    emphasis,
    phase ? `channel-flow-node--${phase}` : "",
    entering ? "channel-flow-node--entering" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const family = spec?.family ?? "";
  const TypeIcon = nodeTypeIcon(data.nodeType, family);
  return (
    <div
      ref={rootRef}
      className={className}
      style={frame || depth <= 1 ? undefined : { minHeight: 24 + depth * 28 }}
      onMouseEnter={showAdd}
      onMouseLeave={scheduleHideAdd}
    >
      {badges.has(id) ? <span className="channel-branch-rank">{badges.get(id)}</span> : null}
      {editing ? (
        <NodeToolbar className="channel-node-toolbar" offset={8}>
          <NodeToolButton
            label={t("channels.node.settings")}
            className="channel-flow-node__settings"
            onClick={() => openNode(id)}
          >
            <AdjustmentsIcon size={14} />
          </NodeToolButton>
          <NodeToolButton
            label={t("channels.node.run")}
            className="channel-flow-node__run"
            disabled={!mutable}
            onClick={() => onRun(id)}
          >
            <PlayIcon size={14} />
          </NodeToolButton>
          <NodeToolButton
            label={t("channels.canvas.duplicate")}
            className="channel-flow-node__duplicate"
            disabled={!mutable}
            onClick={() => duplicateNode(id)}
          >
            <DuplicateIcon size={14} />
          </NodeToolButton>
          <NodeToolButton
            label={t("channels.node.delete")}
            className="channel-flow-node__delete"
            disabled={!mutable}
            onClick={() => {
              remove(id);
            }}
          >
            <CloseIcon size={14} />
          </NodeToolButton>
        </NodeToolbar>
      ) : null}
      <PortHandles ports={laid.inputs} nodeName={data.name} kind="target" />
      <span
        className={`channel-flow-node__icon channel-flow-node__icon--${familyTint(family)}`}
        aria-hidden
      >
        <TypeIcon />
      </span>
      <div className="channel-flow-node__body">
        <Text size="xs" c="dimmed">
          {spec ? nodeTypeLabel(t, spec) : data.nodeType}
        </Text>
        <Text size="sm" fw={600} className="channel-flow-node__name" title={data.name}>
          {data.name}
        </Text>
        {count > 1 ? (
          <Text size="xs" c="dimmed" className="channel-flow-node__count">
            {t("channels.run.executions", { count })}
          </Text>
        ) : null}
      </div>
      {phaseStatus && phase && isNodeRunPhase(phase) ? (
        <NodePhaseMark
          phase={phase}
          tone={phaseStatus.tone}
          label={t(phaseStatus.labelKey)}
          pop={pop}
          onPopEnd={() => setPop(false)}
        />
      ) : null}
      <PortHandles
        ports={laid.outputs}
        nodeName={data.name}
        kind="source"
        addable={editing && mutable && (hovered || Boolean(selected))}
        onAddEnter={showAdd}
        onAddLeave={scheduleHideAdd}
        onAdd={(port, point) =>
          openPickerAt(point, { kind: "afterPort", sourceId: id, sourceHandle: port })
        }
        notes={errorIdle ? { error: t("channels.canvas.errorPortIdle") } : undefined}
      />
    </div>
  );
}

const PHASE_ICON: Record<NodeRunPhase, typeof CheckIcon> = {
  waiting: ClockIcon,
  running: LoaderIcon,
  succeeded: CheckIcon,
  failed: ErrorIcon,
  cancelled: CloseIcon,
  dead: CircleDashedIcon,
};

function isNodeRunPhase(phase: string): phase is NodeRunPhase {
  return Object.hasOwn(PHASE_ICON, phase);
}

function NodePhaseMark({
  phase,
  tone,
  label,
  pop,
  onPopEnd,
}: {
  phase: NodeRunPhase;
  tone: Tone;
  label: string;
  pop: boolean;
  onPopEnd: () => void;
}) {
  const Icon = PHASE_ICON[phase];
  const markRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const node = markRef.current;
    if (!node || !pop) return;
    const onEnd = (event: Event) => {
      if (event.target !== node) return;
      if (!("animationName" in event) || event.animationName !== "channel-flow-status-pop") return;
      onPopEnd();
    };
    node.addEventListener("animationend", onEnd);
    return () => node.removeEventListener("animationend", onEnd);
  }, [pop, onPopEnd]);
  return (
    <Tooltip label={label} openDelay={200} withinPortal={false}>
      <span
        ref={markRef}
        className={
          pop
            ? "channel-flow-node__status channel-flow-node__status--pop nodrag nopan"
            : "channel-flow-node__status nodrag nopan"
        }
        role="img"
        aria-label={label}
      >
        <Icon size={14} color={toneVariable(tone)} />
      </span>
    </Tooltip>
  );
}

function FlowPlusButton({
  className,
  label,
  edgeId,
  style,
  onMouseEnter,
  onMouseLeave,
  onClick,
}: {
  className?: string;
  label: string;
  edgeId?: string;
  style?: { top: string; left: string | number };
  onMouseEnter?: () => void;
  onMouseLeave?: (event: { relatedTarget: EventTarget | null }) => void;
  onClick: (point: { x: number; y: number }) => void;
}) {
  return (
    <button
      type="button"
      className={["channel-flow-plus nodrag nopan", className].filter(Boolean).join(" ")}
      style={style}
      data-edge-id={edgeId}
      aria-label={label}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation();
        onClick({ x: event.clientX, y: event.clientY });
      }}
    >
      <CanvasPlusIcon />
    </button>
  );
}

function PortHandles({
  ports,
  nodeName,
  kind,
  addable = false,
  onAdd,
  onAddEnter,
  onAddLeave,
  notes,
}: {
  ports: readonly PortPlacement[];
  nodeName: string;
  kind: "target" | "source";
  addable?: boolean;
  onAdd?: (port: string, point: { x: number; y: number }) => void;
  onAddEnter?: () => void;
  onAddLeave?: (event: { relatedTarget: EventTarget | null }) => void;
  notes?: Readonly<Record<string, string>>;
}) {
  const t = useTranslate();
  return (
    <>
      {ports.map((port) => {
        const name = portLabel(t, port.port);
        const showAdd = kind === "source" && addable && !notes?.[port.port] && onAdd != null;
        const note = notes?.[port.port];
        return (
          <Fragment key={`${kind}-${port.port}`}>
            <Handle
              type={kind}
              position={flowPosition(port.position)}
              id={port.port}
              className={port.inset ? "channel-flow-handle--inset" : undefined}
              style={{ top: port.top }}
              aria-label={t("channels.canvas.handle", {
                node: nodeName,
                port: name,
                side: t(kind === "target" ? "channels.canvas.input" : "channels.canvas.output"),
              })}
              aria-description={note}
              title={note}
              role="button"
            />
            {showAdd ? (
              <FlowPlusButton
                className={
                  port.inset
                    ? "channel-flow-port-add"
                    : "channel-flow-port-add channel-flow-port-add--outside"
                }
                style={
                  port.inset
                    ? { top: port.top, left: EACH_INSET + 16 }
                    : { top: port.top, left: "calc(100% + 16px)" }
                }
                label={t("channels.canvas.addFromPort", { port: name })}
                onMouseEnter={onAddEnter}
                onMouseLeave={onAddLeave}
                onClick={(point) => onAdd(port.port, point)}
              />
            ) : null}
            {port.labelled ? (
              <span
                className={`channel-flow-port channel-flow-port--${port.inset ? "inset" : port.position}`}
                style={{ top: port.top }}
              >
                {name}
              </span>
            ) : null}
          </Fragment>
        );
      })}
    </>
  );
}

function flowPosition(side: HandleSide): Position {
  return side === "left" ? Position.Left : Position.Right;
}

function portLabel(
  t: (key: string, options?: Record<string, unknown>) => string,
  port: string,
): string {
  const key = `channels.canvas.ports.${port}`;
  const text = t(key, { defaultValue: "" });
  if (!text || text === key) return port;
  return text;
}
