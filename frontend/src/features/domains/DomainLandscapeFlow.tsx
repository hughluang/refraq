"use client";

import "@xyflow/react/dist/style.css";

import {
  ActionIcon,
  Badge,
  Box,
  Button,
  Group,
  Stack,
  Text,
  ThemeIcon,
  Tooltip,
  useComputedColorScheme,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import {
  Background,
  BaseEdge,
  getBezierPath,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from "@xyflow/react";
import ELK from "elkjs/lib/elk.bundled.js";
import { type CSSProperties, useEffect, useMemo, useRef, useState } from "react";

import {
  FitViewIcon,
  PlusIcon,
  RouteIcon,
  SitemapIcon,
  TableIcon,
} from "@/components/icons";
import {
  type DomainColorTone,
  resolveDomainVisual,
} from "@/features/domains/domainVisuals";
import styles from "@/features/domains/DomainsVisual.module.css";
import type { DomainTreeNode } from "@/features/domains/types";

const ROOT_NODE_ID = "__enterprise_root__";
const ROOT_WIDTH = 240;
const ROOT_HEIGHT = 92;
const DOMAIN_WIDTH = 244;
const DOMAIN_HEIGHT = 82;

const elk = new ELK();

export type DomainLandscapeFlowProps = {
  domains: DomainTreeNode[];
  totalEntities: number;
  totalChannels: number;
  onOpenDomain: (id: string) => void;
  onCreateSubdomain: (parentId: string) => void;
  canEdit: boolean;
};

type RootHubData = {
  title: string;
  totalChannels: number;
  totalEntities: number;
  dimmed: boolean;
  onHoverChange: (id: string | null) => void;
};

type DomainNodeData = {
  id: string;
  name: string;
  depth: number;
  channelCount: number;
  entityCount: number;
  color: DomainColorTone;
  cssAccentVar: string;
  isArchived: boolean;
  Icon: ReturnType<typeof resolveDomainVisual>["Icon"];
  dimmed: boolean;
  canEdit: boolean;
  onOpenDomain: (id: string) => void;
  onCreateSubdomain: (parentId: string) => void;
  onHoverChange: (id: string | null) => void;
};

type LandscapeEdgeData = {
  activeFlow: boolean;
  dimmed: boolean;
};

type RootHubNode = Node<RootHubData, "rootHub">;
type DomainFlowNode = Node<DomainNodeData, "domainNode">;
type LandscapeNode = RootHubNode | DomainFlowNode;
type LandscapeEdge = Edge<LandscapeEdgeData, "landscapeEdge">;

function RootHubNodeView({ data }: NodeProps<RootHubNode>) {
  return (
    <div
      className={`${styles.flowNode} ${styles.flowNodeRoot}`}
      style={{
        width: ROOT_WIDTH,
        opacity: data.dimmed ? 0.28 : 1,
        transition: "opacity 150ms ease",
      }}
      onMouseEnter={() => data.onHoverChange(ROOT_NODE_ID)}
      onMouseLeave={() => data.onHoverChange(null)}
    >
      <Handle
        type="source"
        position={Position.Right}
        style={{ opacity: 0, pointerEvents: "none" }}
      />
      <Stack gap={6}>
        <Group gap="xs" wrap="nowrap">
          <ThemeIcon size="md" radius="md" variant="light" color="blue">
            <SitemapIcon size={16} />
          </ThemeIcon>
          <Text size="sm" fw={700} truncate="end">
            {data.title}
          </Text>
        </Group>
        <Group gap="xs" wrap="nowrap">
          <Badge
            size="xs"
            variant="light"
            color="teal"
            leftSection={<RouteIcon size={11} />}
            tt="none"
          >
            {data.totalChannels}
          </Badge>
          <Badge
            size="xs"
            variant="light"
            color="blue"
            leftSection={<TableIcon size={11} />}
            tt="none"
          >
            {data.totalEntities}
          </Badge>
        </Group>
      </Stack>
    </div>
  );
}

function DomainNodeView({ data }: NodeProps<DomainFlowNode>) {
  const t = useTranslate();
  const isFlowing = data.channelCount > 0 && !data.isArchived;
  const Icon = data.Icon;

  return (
    <div
      role="button"
      tabIndex={0}
      className={`${styles.flowNode} ${styles.flowNodeDomain}`}
      style={
        {
          width: DOMAIN_WIDTH,
          cursor: "pointer",
          opacity: data.dimmed ? 0.28 : 1,
          transition: "opacity 150ms ease, border-color 150ms ease, box-shadow 150ms ease",
          "--domain-accent": data.cssAccentVar,
        } as CSSProperties
      }
      onClick={() => data.onOpenDomain(data.id)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          data.onOpenDomain(data.id);
        }
      }}
      onMouseEnter={() => data.onHoverChange(data.id)}
      onMouseLeave={() => data.onHoverChange(null)}
    >
      <Handle
        type="target"
        position={Position.Left}
        style={{ opacity: 0, pointerEvents: "none" }}
      />
      <Handle
        type="source"
        position={Position.Right}
        style={{ opacity: 0, pointerEvents: "none" }}
      />
      <Stack gap={6}>
        <Group justify="space-between" wrap="nowrap" gap={6}>
          <Group gap={8} wrap="nowrap" style={{ minWidth: 0 }}>
            <ThemeIcon
              size="sm"
              radius="sm"
              variant="light"
              color={data.color}
              style={{ flexShrink: 0 }}
            >
              <Icon size={14} />
            </ThemeIcon>
            <Text size="xs" fw={700} truncate="end">
              {data.name}
            </Text>
          </Group>
          <Group gap={4} wrap="nowrap" style={{ flexShrink: 0 }}>
            <span
              className={isFlowing ? styles.vitalDotHealthy : styles.vitalDotIdle}
              aria-hidden="true"
            />
            {data.canEdit && data.depth < 3 && (
              <Tooltip label={t("domains.visual.createSubdomain")} withinPortal>
                <ActionIcon
                  size="xs"
                  variant="subtle"
                  color={data.color}
                  aria-label={t("domains.visual.createSubdomain")}
                  onClick={(e) => {
                    e.stopPropagation();
                    data.onCreateSubdomain(data.id);
                  }}
                >
                  <PlusIcon size={12} />
                </ActionIcon>
              </Tooltip>
            )}
          </Group>
        </Group>
        <Group gap={6} wrap="nowrap">
          <Group gap={3} wrap="nowrap">
            <RouteIcon size={12} />
            <Text size="xs" fw={600} c={data.channelCount > 0 ? "teal" : "dimmed"}>
              {data.channelCount}
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            →
          </Text>
          <Group gap={3} wrap="nowrap">
            <TableIcon size={12} />
            <Text size="xs" fw={600} c={data.entityCount > 0 ? "blue" : "dimmed"}>
              {data.entityCount}
            </Text>
          </Group>
        </Group>
      </Stack>
    </div>
  );
}

function LandscapeEdgeView({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
}: EdgeProps<LandscapeEdge>) {
  const [edgePath] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const dimmed = data?.dimmed ?? false;
  const activeFlow = data?.activeFlow ?? false;

  if (activeFlow) {
    return (
      <g style={{ opacity: dimmed ? 0.28 : 1, transition: "opacity 150ms ease" }}>
        <BaseEdge
          id={id}
          path={edgePath}
          style={{
            stroke: "var(--refraq-tone-neutral-border)",
            strokeWidth: 1.5,
            opacity: 0.65,
          }}
        />
        <path d={edgePath} className={styles.edgePathFlowing} />
        <circle
          r={3}
          fill="var(--refraq-tone-running)"
          color="var(--refraq-tone-running)"
          className={styles.flowParticle}
        >
          <animateMotion
            dur="2.4s"
            repeatCount="indefinite"
            path={edgePath}
          />
        </circle>
      </g>
    );
  }

  return (
    <path
      id={id}
      d={edgePath}
      className={styles.edgePathPaused}
      style={{
        opacity: dimmed ? 0.28 : 0.7,
        transition: "opacity 150ms ease",
      }}
    />
  );
}

const nodeTypes = {
  rootHub: RootHubNodeView,
  domainNode: DomainNodeView,
};

const edgeTypes = {
  landscapeEdge: LandscapeEdgeView,
};

type FlattenedTreeItem = {
  node: DomainTreeNode;
  parentId: string;
  pathNames: string[];
};

function collectTreeItems(
  nodes: readonly DomainTreeNode[],
  parentId: string,
  pathNames: string[],
  out: FlattenedTreeItem[],
) {
  for (const node of nodes) {
    out.push({ node, parentId, pathNames });
    if (node.children.length > 0) {
      collectTreeItems(
        node.children,
        node.id,
        [...pathNames, node.name],
        out,
      );
    }
  }
}

export function DomainLandscapeFlow({
  domains,
  totalEntities,
  totalChannels,
  onOpenDomain,
  onCreateSubdomain,
  canEdit,
}: DomainLandscapeFlowProps) {
  const t = useTranslate();
  const colorMode = useComputedColorScheme("light");
  const flowRef = useRef<ReactFlowInstance<LandscapeNode, LandscapeEdge> | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [positions, setPositions] = useState<Map<string, { x: number; y: number }>>(
    () => new Map(),
  );

  const treeGraph = useMemo(() => {
    const items: FlattenedTreeItem[] = [];
    collectTreeItems(domains, ROOT_NODE_ID, [], items);

    const parentMap = new Map<string, string>();
    const childrenMap = new Map<string, string[]>();

    for (const item of items) {
      parentMap.set(item.node.id, item.parentId);
      const list = childrenMap.get(item.parentId) ?? [];
      list.push(item.node.id);
      childrenMap.set(item.parentId, list);
    }

    return { items, parentMap, childrenMap };
  }, [domains]);

  useEffect(() => {
    let cancelled = false;

    const elkNodes = [
      { id: ROOT_NODE_ID, width: ROOT_WIDTH, height: ROOT_HEIGHT },
      ...treeGraph.items.map((item) => ({
        id: item.node.id,
        width: DOMAIN_WIDTH,
        height: DOMAIN_HEIGHT,
      })),
    ];

    const elkEdges = treeGraph.items.map((item) => ({
      id: `e:${item.parentId}->${item.node.id}`,
      sources: [item.parentId],
      targets: [item.node.id],
    }));

    void elk
      .layout({
        id: "domain-landscape",
        layoutOptions: {
          "elk.algorithm": "layered",
          "elk.direction": "RIGHT",
          "elk.spacing.nodeNode": "28",
          "elk.layered.spacing.nodeNodeBetweenLayers": "100",
        },
        children: elkNodes,
        edges: elkEdges,
      })
      .then((layout) => {
        if (cancelled) return;
        const next = new Map<string, { x: number; y: number }>();
        for (const child of layout.children ?? []) {
          next.set(child.id, { x: child.x ?? 0, y: child.y ?? 0 });
        }
        setPositions(next);
        requestAnimationFrame(() => {
          void flowRef.current?.fitView({
            padding: 0.2,
            duration: 200,
            maxZoom: 1.15,
          });
        });
      });

    return () => {
      cancelled = true;
    };
  }, [treeGraph]);

  const highlightedIds = useMemo(() => {
    if (!hoveredId) return null;
    const set = new Set<string>([hoveredId]);

    // Ancestors up to root
    let cur: string | undefined = hoveredId;
    while (cur) {
      const parent = treeGraph.parentMap.get(cur);
      if (!parent || set.has(parent)) break;
      set.add(parent);
      cur = parent;
    }

    // Descendants down
    const queue = [hoveredId];
    while (queue.length > 0) {
      const id = queue.shift()!;
      for (const childId of treeGraph.childrenMap.get(id) ?? []) {
        if (!set.has(childId)) {
          set.add(childId);
          queue.push(childId);
        }
      }
    }

    return set;
  }, [hoveredId, treeGraph]);

  const nodes: LandscapeNode[] = useMemo(() => {
    const rootPos = positions.get(ROOT_NODE_ID) ?? { x: 0, y: 120 };
    const rootNode: RootHubNode = {
      id: ROOT_NODE_ID,
      type: "rootHub",
      position: rootPos,
      draggable: false,
      selectable: false,
      data: {
        title: t("domains.title"),
        totalChannels,
        totalEntities,
        dimmed: highlightedIds !== null && !highlightedIds.has(ROOT_NODE_ID),
        onHoverChange: setHoveredId,
      },
    };

    const domainNodes: DomainFlowNode[] = treeGraph.items.map((item, index) => {
      const visual = resolveDomainVisual({
        name: item.node.name,
        description: item.node.description,
        pathNames: item.pathNames,
      });
      const pos = positions.get(item.node.id) ?? {
        x: item.node.depth * 320,
        y: index * 100,
      };
      return {
        id: item.node.id,
        type: "domainNode",
        position: pos,
        draggable: false,
        selectable: false,
        data: {
          id: item.node.id,
          name: item.node.name,
          depth: item.node.depth,
          channelCount: item.node.channel_count,
          entityCount: item.node.entity_count,
          color: visual.color,
          cssAccentVar: visual.cssAccentVar,
          isArchived: visual.isArchived,
          Icon: visual.Icon,
          dimmed: highlightedIds !== null && !highlightedIds.has(item.node.id),
          canEdit,
          onOpenDomain,
          onCreateSubdomain,
          onHoverChange: setHoveredId,
        },
      };
    });

    return [rootNode, ...domainNodes];
  }, [
    canEdit,
    highlightedIds,
    onCreateSubdomain,
    onOpenDomain,
    positions,
    t,
    totalChannels,
    totalEntities,
    treeGraph.items,
  ]);

  const edges: LandscapeEdge[] = useMemo(() => {
    return treeGraph.items.map((item) => {
      const visual = resolveDomainVisual({
        name: item.node.name,
        description: item.node.description,
        pathNames: item.pathNames,
      });
      const activeFlow = item.node.channel_count > 0 && !visual.isArchived;
      const dimmed =
        highlightedIds !== null &&
        (!highlightedIds.has(item.parentId) ||
          !highlightedIds.has(item.node.id));

      return {
        id: `e:${item.parentId}->${item.node.id}`,
        source: item.parentId,
        target: item.node.id,
        type: "landscapeEdge",
        selectable: false,
        focusable: false,
        data: {
          activeFlow,
          dimmed,
        },
      };
    });
  }, [highlightedIds, treeGraph.items]);

  return (
    <Box className={styles.canvasShell} style={{ height: 560 }}>
      <div className={styles.canvasToolbar}>
        <Group gap="xs">
          <ThemeIcon size="sm" variant="light" color="blue">
            <SitemapIcon size={14} />
          </ThemeIcon>
          <Text size="sm" fw={600}>
            {t("domains.visual.viewTopology")}
          </Text>
          <Badge size="xs" variant="light" color="blue" tt="none">
            {treeGraph.items.length}
          </Badge>
        </Group>
        <Button
          size="xs"
          variant="default"
          leftSection={<FitViewIcon size={14} />}
          onClick={() =>
            void flowRef.current?.fitView({
              padding: 0.2,
              duration: 250,
              maxZoom: 1.15,
            })
          }
        >
          {t("domains.flow.fitCanvas")}
        </Button>
      </div>

      <Box style={{ flex: 1, minHeight: 0 }}>
        <ReactFlow<LandscapeNode, LandscapeEdge>
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          colorMode={colorMode}
          onInit={(instance) => {
            flowRef.current = instance;
          }}
          fitView
          fitViewOptions={{ padding: 0.2, maxZoom: 1.15 }}
          nodesConnectable={false}
          nodesDraggable={false}
          edgesReconnectable={false}
          deleteKeyCode={null}
          minZoom={0.35}
          maxZoom={1.6}
          proOptions={{ hideAttribution: true }}
        >
          <Background />
        </ReactFlow>
      </Box>

      <div className={styles.canvasLegend}>
        <Group gap={6}>
          <span className={styles.vitalDotHealthy} aria-hidden="true" />
          <Text size="xs" c="dimmed">
            {t("domains.visual.activeFlowing")}
          </Text>
        </Group>
        <Group gap={6}>
          <span className={styles.vitalDotIdle} aria-hidden="true" />
          <Text size="xs" c="dimmed">
            {t("domains.visual.dormantBlueprint")}
          </Text>
        </Group>
      </div>
    </Box>
  );
}
