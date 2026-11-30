"use client";

import {
  Badge,
  Box,
  Button,
  Group,
  NumberInput,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Text,
  Textarea,
  TextInput,
  ThemeIcon,
  UnstyledButton,
} from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { type CSSProperties, useEffect, useMemo, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  ArrowRightIcon,
  LayersLinkedIcon,
  RouteIcon,
  SitemapIcon,
  SparklesIcon,
  TableIcon,
  TopologyIcon,
} from "@/components/icons";
import {
  HeaderAction,
  HeaderActions,
} from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import {
  createDomain,
  fetchDomainTree,
  getDomain,
  patchDomain,
} from "@/features/domains/api";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import {
  DOMAIN_STARTER_PRESETS,
  resolveDomainVisual,
} from "@/features/domains/domainVisuals";
import classes from "@/features/domains/DomainsVisual.module.css";
import type { DomainTreeNode } from "@/features/domains/types";

const DOMAIN_MAX_DEPTH = 3;

type PriorityPreset = "core" | "standard" | "secondary" | "custom";

type Props = {
  mode: "create" | "edit";
  domainId?: string;
  initialParentId?: string | null;
};

function priorityPresetFromSortOrder(value: number): PriorityPreset {
  if (value === 0) return "core";
  if (value === 10) return "standard";
  if (value === 50) return "secondary";
  return "custom";
}

function findTreeNode(
  nodes: readonly DomainTreeNode[],
  id: string,
): DomainTreeNode | null {
  for (const node of nodes) {
    if (node.id === id) return node;
    const found = findTreeNode(node.children, id);
    if (found) return found;
  }
  return null;
}

function getSubtreeHeight(node: DomainTreeNode): number {
  if (node.children.length === 0) return 1;
  let maxChild = 0;
  for (const child of node.children) {
    const childHeight = getSubtreeHeight(child);
    if (childHeight > maxChild) maxChild = childHeight;
  }
  return 1 + maxChild;
}

function pruneTreeForParentSelection(
  nodes: readonly DomainTreeNode[],
  maxParentDepth: number,
  excludeSubtreeId?: string,
): DomainTreeNode[] {
  if (maxParentDepth < 1) return [];
  const result: DomainTreeNode[] = [];
  for (const node of nodes) {
    if (excludeSubtreeId && node.id === excludeSubtreeId) continue;
    if (node.depth > maxParentDepth) continue;
    result.push({
      ...node,
      children:
        node.depth < maxParentDepth
          ? pruneTreeForParentSelection(
              node.children,
              maxParentDepth,
              excludeSubtreeId,
            )
          : [],
    });
  }
  return result;
}

type PreviewHierarchyNode =
  | { kind: "sibling"; id: string; name: string; sortOrder: number }
  | { kind: "active"; id: string; name: string; sortOrder: number };

export function DomainRecord({ mode, domainId, initialParentId }: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const { push } = useConsoleNavigation();

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [parentId, setParentId] = useState<string | null>(() =>
    mode === "create" ? (initialParentId ?? null) : null,
  );
  const [wantsChild, setWantsChild] = useState<boolean>(
    () => mode === "create" && Boolean(initialParentId),
  );
  const [sortOrder, setSortOrder] = useState<number>(0);
  const [priorityPreset, setPriorityPreset] = useState<PriorityPreset>("core");
  const [tree, setTree] = useState<DomainTreeNode[]>([]);
  const [loading, setLoading] = useState(mode === "edit");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (mode === "create") {
      setParentId(initialParentId ?? null);
      setWantsChild(Boolean(initialParentId));
    }
  }, [mode, initialParentId]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchDomainTree({ signal: controller.signal })
      .then((res) => setTree(res.domains))
      .catch((err) => {
        if (!controller.signal.aborted) {
          presentProblemNotification(t, err);
        }
      });
    if (mode === "edit" && domainId) {
      setLoading(true);
      void getDomain(domainId, { signal: controller.signal })
        .then((res) => {
          setName(res.domain.name);
          setDescription(res.domain.description ?? "");
          setParentId(res.domain.parent_id);
          setWantsChild(res.domain.parent_id !== null);
          setSortOrder(res.domain.sort_order);
          setPriorityPreset(priorityPresetFromSortOrder(res.domain.sort_order));
        })
        .catch((err) => {
          if (!controller.signal.aborted) {
            presentProblemNotification(t, err);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setLoading(false);
          }
        });
    }
    return () => controller.abort();
  }, [mode, domainId, t]);

  const currentEditNode = useMemo(
    () => (mode === "edit" && domainId ? findTreeNode(tree, domainId) : null),
    [mode, domainId, tree],
  );

  const subtreeHeight = useMemo(
    () => (currentEditNode ? getSubtreeHeight(currentEditNode) : 1),
    [currentEditNode],
  );

  const maxParentDepth = DOMAIN_MAX_DEPTH - subtreeHeight;
  const canNestUnderParent = maxParentDepth >= 1;

  const selectableParentTree = useMemo(
    () => pruneTreeForParentSelection(tree, maxParentDepth, domainId),
    [tree, maxParentDepth, domainId],
  );

  const selectedParent = useMemo(
    () => (parentId ? findTreeNode(tree, parentId) : null),
    [tree, parentId],
  );

  const targetDepth = selectedParent
    ? Math.min(DOMAIN_MAX_DEPTH, selectedParent.depth + 1)
    : 1;

  const parentPathNames = useMemo(
    () => (selectedParent ? selectedParent.path.map((p) => p.name) : undefined),
    [selectedParent],
  );

  const liveVisual = useMemo(
    () =>
      resolveDomainVisual({
        name: name.trim(),
        description: description.trim() || null,
        pathNames: parentPathNames,
      }),
    [name, description, parentPathNames],
  );

  const siblings = useMemo(() => {
    const levelNodes = selectedParent ? selectedParent.children : tree;
    return levelNodes.filter((node) => node.id !== domainId);
  }, [selectedParent, tree, domainId]);

  const previewHierarchyWindow = useMemo(() => {
    const activeTitle = name.trim() || t("domains.studio.previewUntitled");
    const combined: PreviewHierarchyNode[] = [
      ...siblings.map((sib) => ({
        kind: "sibling" as const,
        id: sib.id,
        name: sib.name,
        sortOrder: sib.sort_order,
      })),
      {
        kind: "active" as const,
        id: domainId ?? "__preview__",
        name: activeTitle,
        sortOrder,
      },
    ];
    combined.sort(
      (a, b) => a.sortOrder - b.sortOrder || a.name.localeCompare(b.name),
    );
    if (combined.length <= 5) return combined;
    const activeIndex = combined.findIndex((item) => item.kind === "active");
    const start = Math.max(0, Math.min(activeIndex - 2, combined.length - 5));
    return combined.slice(start, start + 5);
  }, [siblings, name, domainId, sortOrder, t]);

  const priorityBadgeLabel = useMemo(() => {
    if (priorityPreset === "core") return t("domains.studio.priorityCore");
    if (priorityPreset === "standard") {
      return t("domains.studio.priorityStandard");
    }
    if (priorityPreset === "secondary") {
      return t("domains.studio.prioritySecondary");
    }
    return String(sortOrder);
  }, [priorityPreset, sortOrder, t]);

  const handleSubmit = async () => {
    const trimmed = name.trim();
    if (!trimmed) return;
    setSaving(true);
    try {
      const effectiveParentId = wantsChild ? parentId : null;
      if (mode === "create") {
        const res = await createDomain({
          name: trimmed,
          description: description.trim() || null,
          parent_id: effectiveParentId,
          sort_order: sortOrder,
        });
        open?.({ type: "success", message: t("domains.created") });
        push(`/console/domains/${res.domain.id}`);
      } else if (domainId) {
        await patchDomain(domainId, {
          name: trimmed,
          description: description.trim() || null,
          parent_id: effectiveParentId,
          sort_order: sortOrder,
        });
        open?.({ type: "success", message: t("domains.updated") });
        push(`/console/domains/${domainId}`);
      }
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSaving(false);
    }
  };

  const depthSteps = [
    { level: 1, label: t("domains.studio.depthLevel1") },
    { level: 2, label: t("domains.studio.depthLevel2") },
    { level: 3, label: t("domains.studio.depthLevel3") },
  ];

  const isRootSelected = !wantsChild || !canNestUnderParent;

  return (
    <PageChrome
      title={mode === "create" ? t("domains.create") : t("domains.editTitle")}
      recordTitle={mode === "edit" && name.trim() ? name.trim() : undefined}
      description={
        mode === "create"
          ? t("domains.studio.studioSubtitleCreate")
          : t("domains.studio.studioSubtitleEdit")
      }
      status={loading ? "loading" : "ready"}
      actions={
        <HeaderActions
          standard={
            <>
              <Button
                variant="default"
                onClick={() =>
                  push(
                    mode === "edit" && domainId
                      ? `/console/domains/${domainId}`
                      : "/console/domains",
                  )
                }
              >
                {t("actions.cancel")}
              </Button>
              <HeaderAction primary>
                <Button
                  loading={saving}
                  disabled={loading || name.trim() === ""}
                  onClick={() => void handleSubmit()}
                >
                  {t("actions.save")}
                </Button>
              </HeaderAction>
            </>
          }
        />
      }
    >
      <Box className={classes.studioGrid}>
        {/* Left Column — Direct-Manipulation WYSIWYG Blueprint Editor */}
        <Stack gap="md">
          {/* 1. WYSIWYG Territory Hero Card Editor */}
          <Box
            className={classes.territoryIsland}
            style={{ "--domain-accent": liveVisual.cssAccentVar } as CSSProperties}
          >
            <Stack gap="md">
              {mode === "create" && (
                <Group gap={6} wrap="wrap" align="center">
                  <Text size="xs" fw={600} c="dimmed">
                    {t("domains.studio.starterPresetsLabel")}
                  </Text>
                  {DOMAIN_STARTER_PRESETS.map((preset) => {
                    const presetName = t(preset.labelKey);
                    const presetDesc = t(preset.descKey);
                    const isSelected = name.trim() === presetName;
                    return (
                      <Button
                        key={preset.key}
                        type="button"
                        size="compact-xs"
                        radius="xl"
                        variant={isSelected ? "filled" : "light"}
                        color={preset.color}
                        leftSection={<preset.Icon size={13} />}
                        onClick={() => {
                          setName(presetName);
                          setDescription(presetDesc);
                        }}
                      >
                        {presetName}
                      </Button>
                    );
                  })}
                </Group>
              )}

              <Group gap="md" align="flex-start" wrap="nowrap">
                <ThemeIcon
                  size={48}
                  radius="md"
                  variant="light"
                  color={liveVisual.color}
                  style={{ flexShrink: 0, marginTop: 22 }}
                >
                  <liveVisual.Icon size={26} />
                </ThemeIcon>

                <Stack gap="sm" style={{ flex: 1, minWidth: 0 }}>
                  <TextInput
                    label={t("domains.fields.name")}
                    placeholder={t("domains.studio.namePlaceholder")}
                    required
                    value={name}
                    onChange={(e) => setName(e.currentTarget.value)}
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        name.trim() !== "" &&
                        !saving &&
                        !loading
                      ) {
                        e.preventDefault();
                        void handleSubmit();
                      }
                    }}
                  />

                  <Stack gap={4}>
                    <Textarea
                      label={t("domains.fields.description")}
                      placeholder={t("domains.studio.descPlaceholder")}
                      value={description}
                      onChange={(e) => setDescription(e.currentTarget.value)}
                      maxLength={200}
                      autosize
                      minRows={2}
                    />
                    <Group justify="flex-end">
                      <Badge size="xs" variant="light" color="gray">
                        {`${description.length} / 200`}
                      </Badge>
                    </Group>
                  </Stack>
                </Stack>
              </Group>

              {/* Visual Display Priority */}
              <Group justify="space-between" align="center" wrap="wrap" gap="xs">
                <Text size="xs" fw={600} c="dimmed">
                  {t("domains.studio.priorityLabel")}
                </Text>
                <SegmentedControl
                  size="xs"
                  value={priorityPreset}
                  onChange={(val) => {
                    const next = val as PriorityPreset;
                    setPriorityPreset(next);
                    if (next === "core") setSortOrder(0);
                    else if (next === "standard") setSortOrder(10);
                    else if (next === "secondary") setSortOrder(50);
                  }}
                  data={[
                    { value: "core", label: t("domains.studio.priorityCore") },
                    {
                      value: "standard",
                      label: t("domains.studio.priorityStandard"),
                    },
                    {
                      value: "secondary",
                      label: t("domains.studio.prioritySecondary"),
                    },
                    {
                      value: "custom",
                      label: t("domains.studio.priorityCustom"),
                    },
                  ]}
                />
              </Group>

              {priorityPreset === "custom" && (
                <NumberInput
                  label={t("domains.fields.sortOrder")}
                  value={sortOrder}
                  onChange={(val) =>
                    setSortOrder(typeof val === "number" ? val : 0)
                  }
                  maw={180}
                />
              )}
            </Stack>
          </Box>

          {/* 2. Visual Spatial Hierarchy Placement Selector */}
          <Paper withBorder p="md" radius="md">
            <Stack gap="sm">
              <Group justify="space-between" align="center" wrap="wrap" gap="xs">
                <Text size="sm" fw={600}>
                  {t("domains.studio.levelChoiceLabel")}
                </Text>
                <Text size="xs" c="dimmed">
                  {t("domains.studio.depthIndicator", { level: targetDepth })}
                </Text>
              </Group>

              <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
                <UnstyledButton
                  type="button"
                  onClick={() => {
                    setWantsChild(false);
                    setParentId(null);
                  }}
                  style={{
                    padding: "var(--mantine-spacing-sm)",
                    borderRadius: "var(--mantine-radius-md)",
                    border: isRootSelected
                      ? "2px solid var(--mantine-color-blue-6)"
                      : "1px solid var(--refraq-tone-neutral-border)",
                    background: isRootSelected
                      ? "color-mix(in srgb, var(--mantine-color-blue-6) 7%, var(--mantine-color-body))"
                      : "var(--mantine-color-body)",
                  }}
                >
                  <Group gap="sm" align="flex-start" wrap="nowrap">
                    <ThemeIcon
                      size="md"
                      radius="md"
                      variant={isRootSelected ? "filled" : "light"}
                      color="blue"
                    >
                      <LayersLinkedIcon size={16} />
                    </ThemeIcon>
                    <Stack gap={2} style={{ minWidth: 0 }}>
                      <Text size="sm" fw={600}>
                        {t("domains.studio.levelRootTitle")}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {t("domains.studio.levelRootDesc")}
                      </Text>
                    </Stack>
                  </Group>
                </UnstyledButton>

                <UnstyledButton
                  type="button"
                  disabled={!canNestUnderParent}
                  onClick={() => {
                    if (!canNestUnderParent) return;
                    setWantsChild(true);
                  }}
                  style={{
                    padding: "var(--mantine-spacing-sm)",
                    borderRadius: "var(--mantine-radius-md)",
                    border: !isRootSelected
                      ? "2px solid var(--mantine-color-teal-6)"
                      : "1px solid var(--refraq-tone-neutral-border)",
                    background: !isRootSelected
                      ? "color-mix(in srgb, var(--mantine-color-teal-6) 7%, var(--mantine-color-body))"
                      : "var(--mantine-color-body)",
                    opacity: canNestUnderParent ? 1 : 0.5,
                    cursor: canNestUnderParent ? "pointer" : "not-allowed",
                  }}
                >
                  <Group gap="sm" align="flex-start" wrap="nowrap">
                    <ThemeIcon
                      size="md"
                      radius="md"
                      variant={!isRootSelected ? "filled" : "light"}
                      color="teal"
                    >
                      <SitemapIcon size={16} />
                    </ThemeIcon>
                    <Stack gap={2} style={{ minWidth: 0 }}>
                      <Text size="sm" fw={600}>
                        {t("domains.studio.levelChildTitle")}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {t("domains.studio.levelChildDesc")}
                      </Text>
                    </Stack>
                  </Group>
                </UnstyledButton>
              </SimpleGrid>

              {!isRootSelected && (
                <Stack gap="xs">
                  {selectableParentTree.length > 0 && (
                    <SimpleGrid cols={{ base: 2, sm: 3 }} spacing="xs">
                      {selectableParentTree.map((rootNode) => {
                        const nodeVisual = resolveDomainVisual({
                          name: rootNode.name,
                          description: rootNode.description,
                        });
                        const NodeIcon = nodeVisual.Icon;
                        const active = parentId === rootNode.id;
                        return (
                          <UnstyledButton
                            key={rootNode.id}
                            type="button"
                            className={`${classes.spatialParentCard} ${
                              active ? classes.spatialParentCardActive : ""
                            }`}
                            style={
                              {
                                "--domain-accent": nodeVisual.cssAccentVar,
                              } as CSSProperties
                            }
                            onClick={() => setParentId(rootNode.id)}
                          >
                            <ThemeIcon
                              size="sm"
                              radius="sm"
                              variant={active ? "filled" : "light"}
                              color={nodeVisual.color}
                              style={{ flexShrink: 0 }}
                            >
                              <NodeIcon size={14} />
                            </ThemeIcon>
                            <Text size="xs" fw={600} truncate="end">
                              {rootNode.name}
                            </Text>
                          </UnstyledButton>
                        );
                      })}
                    </SimpleGrid>
                  )}

                  <Stack gap={4}>
                    <Text size="xs" fw={500} c="dimmed">
                      {t("domains.fields.parent")}
                    </Text>
                    <DomainTreeSelect
                      tree={selectableParentTree}
                      value={parentId}
                      uncategorized={false}
                      allowUncategorized={false}
                      allowAll={false}
                      excludeSubtreeId={domainId}
                      placeholder={t("domains.fields.rootParent")}
                      size="sm"
                      onChange={(next) => setParentId(next.domainId)}
                    />
                  </Stack>
                </Stack>
              )}

              {/* Visual 3-Step Depth Gauge */}
              <Group gap="xs" wrap="wrap" align="center" pt={4}>
                {depthSteps.map((step, index) => {
                  const isActive = step.level === targetDepth;
                  return (
                    <Group key={step.level} gap="xs" wrap="nowrap">
                      {index > 0 && (
                        <ArrowRightIcon
                          size={12}
                          style={{ color: "var(--mantine-color-dimmed)" }}
                        />
                      )}
                      <Badge
                        size="sm"
                        radius="xl"
                        variant={isActive ? "filled" : "light"}
                        color={isActive ? liveVisual.color : "gray"}
                      >
                        {`${step.level}: ${step.label}`}
                      </Badge>
                    </Group>
                  );
                })}
              </Group>
            </Stack>
          </Paper>
        </Stack>

        {/* Right Column — Live Interactive Blueprint Preview */}
        <Box
          className={classes.previewStage}
          style={{ "--domain-accent": liveVisual.cssAccentVar } as CSSProperties}
        >
          <Stack gap="md">
            <Group gap="xs" wrap="nowrap">
              <SparklesIcon
                size={16}
                style={{ color: liveVisual.cssAccentVar }}
              />
              <Text size="sm" fw={600}>
                {t("domains.studio.previewTitle")}
              </Text>
            </Group>

            {/* 1. Live Territory Card Preview */}
            <Stack gap="xs">
              <Text size="xs" fw={600} c="dimmed" tt="uppercase">
                {t("domains.studio.previewCardLabel")}
              </Text>
              <Box
                className={classes.territoryIsland}
                style={
                  { "--domain-accent": liveVisual.cssAccentVar } as CSSProperties
                }
              >
                <Box className={classes.territoryHeader}>
                  <Group gap="sm" wrap="nowrap" align="flex-start">
                    <ThemeIcon
                      size={38}
                      radius="md"
                      variant="light"
                      color={liveVisual.color}
                    >
                      <liveVisual.Icon size={22} />
                    </ThemeIcon>
                    <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
                      {selectedParent && (
                        <Text size="xs" c="dimmed" truncate="end">
                          {selectedParent.path.map((p) => p.name).join(" / ")}
                        </Text>
                      )}
                      <Group gap="xs" wrap="nowrap">
                        <span className={classes.vitalDotHealthy} />
                        <Text size="sm" fw={600} truncate="end">
                          {name.trim() || t("domains.studio.previewUntitled")}
                        </Text>
                      </Group>
                      <Text size="xs" c="dimmed" lineClamp={2}>
                        {description.trim() || t("domains.studio.previewNoDesc")}
                      </Text>
                    </Stack>
                  </Group>
                </Box>

                <Group gap="xs" mt="sm" wrap="wrap" align="center">
                  <Badge
                    size="xs"
                    variant="light"
                    color="teal"
                    leftSection={<RouteIcon size={11} />}
                  >
                    {t("domains.panorama.channelsColumn")}
                  </Badge>
                  <ArrowRightIcon
                    size={12}
                    style={{ color: "var(--mantine-color-dimmed)" }}
                  />
                  <Badge
                    size="xs"
                    variant="light"
                    color="blue"
                    leftSection={<TableIcon size={11} />}
                  >
                    {t("domains.panorama.entitiesColumn")}
                  </Badge>
                </Group>
              </Box>
            </Stack>

            {/* 2. Live Hierarchy Placement Diagram */}
            <Stack gap="xs">
              <Group justify="space-between" align="center" wrap="wrap">
                <Text size="xs" fw={600} c="dimmed" tt="uppercase">
                  {t("domains.studio.previewHierarchyLabel")}
                </Text>
                <Text size="xs" c="dimmed">
                  {t("domains.studio.siblingCount", { count: siblings.length })}
                </Text>
              </Group>

              <Stack gap="xs">
                {selectedParent && (
                  <Group gap="xs" wrap="wrap">
                    {selectedParent.path.map((crumb, idx) => (
                      <Group key={crumb.id} gap="xs" wrap="nowrap">
                        {idx > 0 && (
                          <ArrowRightIcon
                            size={11}
                            style={{ color: "var(--mantine-color-dimmed)" }}
                          />
                        )}
                        <Badge size="xs" variant="light" color="gray">
                          {crumb.name}
                        </Badge>
                      </Group>
                    ))}
                  </Group>
                )}

                <Box className={classes.treePreviewBranch}>
                  {previewHierarchyWindow.map((item) =>
                    item.kind === "active" ? (
                      <Box key={item.id} className={classes.treePreviewActiveNode}>
                        <Group justify="space-between" wrap="nowrap" gap="xs">
                          <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                            <SparklesIcon
                              size={14}
                              style={{
                                color: liveVisual.cssAccentVar,
                                flexShrink: 0,
                              }}
                            />
                            <Text size="xs" fw={600} truncate="end">
                              {item.name}
                            </Text>
                          </Group>
                          <Badge
                            size="xs"
                            variant="light"
                            color={liveVisual.color}
                          >
                            {priorityBadgeLabel}
                          </Badge>
                        </Group>
                      </Box>
                    ) : (
                      <Paper
                        key={item.id}
                        withBorder
                        px="xs"
                        py={5}
                        radius="sm"
                      >
                        <Group justify="space-between" wrap="nowrap" gap="xs">
                          <Text size="xs" c="dimmed" truncate="end">
                            {item.name}
                          </Text>
                          <Badge size="xs" variant="subtle" color="gray">
                            {item.sortOrder}
                          </Badge>
                        </Group>
                      </Paper>
                    ),
                  )}
                </Box>
              </Stack>
            </Stack>

            {/* 3. Visual Post-Save Workflow */}
            <Stack gap="xs">
              <Text size="xs" fw={600} c="dimmed" tt="uppercase">
                {t("domains.studio.nextStepsTitle")}
              </Text>
              <Box className={classes.workflowSteps}>
                <Group gap="xs" wrap="nowrap">
                  <ThemeIcon size="xs" variant="light" color={liveVisual.color}>
                    <TopologyIcon size={12} />
                  </ThemeIcon>
                  <Text size="xs">{t("domains.studio.nextStep1")}</Text>
                </Group>
                <Group gap="xs" wrap="nowrap">
                  <ThemeIcon size="xs" variant="light" color="blue">
                    <TableIcon size={12} />
                  </ThemeIcon>
                  <Text size="xs">{t("domains.studio.nextStep2")}</Text>
                </Group>
                <Group gap="xs" wrap="nowrap">
                  <ThemeIcon size="xs" variant="light" color="teal">
                    <SitemapIcon size={12} />
                  </ThemeIcon>
                  <Text size="xs">{t("domains.studio.nextStep3")}</Text>
                </Group>
              </Box>
            </Stack>
          </Stack>
        </Box>
      </Box>
    </PageChrome>
  );
}
