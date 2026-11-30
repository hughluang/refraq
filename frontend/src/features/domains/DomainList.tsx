"use client";

import {
  ActionIcon,
  Anchor,
  Badge,
  Box,
  Button,
  Group,
  Menu,
  Paper,
  SegmentedControl,
  Stack,
  Switch,
  Text,
  TextInput,
  ThemeIcon,
  Tooltip,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import {
  type CSSProperties,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  ArchiveIcon,
  ArrowRightIcon,
  CheckIcon,
  CloseIcon,
  DotsIcon,
  LayersLinkedIcon,
  LayoutGridIcon,
  PencilIcon,
  PlusIcon,
  RouteIcon,
  SearchIcon,
  SparklesIcon,
  TableIcon,
  TopologyIcon,
  TrashIcon,
} from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { deleteDomain, fetchDomainTree } from "@/features/domains/api";
import { DomainLandscapeFlow } from "@/features/domains/DomainLandscapeFlow";
import {
  filterDomainTree,
  humanizeTechnicalText,
  resolveDomainVisual,
  summarizeEcosystemStats,
} from "@/features/domains/domainVisuals";
import styles from "@/features/domains/DomainsVisual.module.css";
import type {
  DomainTreeNode,
  DomainTreeResponse,
} from "@/features/domains/types";

type ViewMode = "territories" | "topology";

function PipelineConnector() {
  return (
    <Box className={styles.pipelineConnector} visibleFrom="md" aria-hidden="true">
      <svg className={styles.pipelineFlowSvg} viewBox="0 0 56 24">
        <line
          x1="4"
          y1="12"
          x2="44"
          y2="12"
          stroke="var(--refraq-tone-neutral-border)"
          strokeWidth="2"
        />
        <path className={styles.pipelineFlowPath} d="M 4 12 H 44" />
        <circle
          r={3}
          fill="var(--refraq-tone-running)"
          color="var(--refraq-tone-running)"
          className={styles.flowParticle}
        >
          <animateMotion dur="2s" repeatCount="indefinite" path="M 4 12 H 44" />
        </circle>
        <polygon points="42,7 52,12 42,17" fill="var(--refraq-tone-running)" />
      </svg>
    </Box>
  );
}

function ZeroDomainBlueprintSvg() {
  return (
    <svg
      width="320"
      height="112"
      viewBox="0 0 320 112"
      fill="none"
      aria-hidden="true"
    >
      <rect
        x="8"
        y="28"
        width="76"
        height="56"
        rx="10"
        stroke="var(--mantine-color-teal-6)"
        strokeWidth="1.5"
        strokeDasharray="5 4"
        fill="var(--mantine-color-body)"
      />
      <rect
        x="122"
        y="16"
        width="76"
        height="80"
        rx="10"
        stroke="var(--mantine-color-blue-6)"
        strokeWidth="1.5"
        strokeDasharray="5 4"
        fill="var(--mantine-color-body)"
      />
      <rect
        x="236"
        y="28"
        width="76"
        height="56"
        rx="10"
        stroke="var(--mantine-color-indigo-6)"
        strokeWidth="1.5"
        strokeDasharray="5 4"
        fill="var(--mantine-color-body)"
      />
      <path
        d="M 84 56 C 102 56, 104 56, 122 56"
        className={styles.pipelineFlowPath}
      />
      <path
        d="M 198 56 C 216 56, 218 56, 236 56"
        className={styles.pipelineFlowPath}
      />
      <circle cx="46" cy="56" r="8" fill="var(--mantine-color-teal-light)" />
      <circle cx="160" cy="48" r="10" fill="var(--mantine-color-blue-light)" />
      <circle cx="160" cy="72" r="5" fill="var(--refraq-tone-neutral-muted)" />
      <circle cx="274" cy="56" r="8" fill="var(--mantine-color-indigo-light)" />
    </svg>
  );
}

function CapacityMeter({
  channelCount,
  entityCount,
  maxVolume,
  directLabel,
  totalLabel,
}: {
  channelCount: number;
  entityCount: number;
  maxVolume: number;
  directLabel: string;
  totalLabel: string;
}) {
  const safeMax = Math.max(maxVolume, 1);
  const channelPct = Math.min(100, Math.round((channelCount / safeMax) * 100));
  const entityPct = Math.min(
    100 - channelPct,
    Math.round((entityCount / safeMax) * 100),
  );

  return (
    <Tooltip
      label={
        <Stack gap={2}>
          <Text size="xs">{directLabel}</Text>
          <Text size="xs">{totalLabel}</Text>
        </Stack>
      }
      withinPortal
    >
      <Stack gap={4} style={{ minWidth: 112 }}>
        <Group gap={6} justify="flex-end" wrap="nowrap">
          <Group gap={3} wrap="nowrap">
            <RouteIcon size={12} />
            <Text size="xs" fw={600} c={channelCount > 0 ? "teal" : "dimmed"}>
              {channelCount}
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            →
          </Text>
          <Group gap={3} wrap="nowrap">
            <TableIcon size={12} />
            <Text size="xs" fw={600} c={entityCount > 0 ? "blue" : "dimmed"}>
              {entityCount}
            </Text>
          </Group>
        </Group>
        <div className={styles.capacityBar}>
          {channelPct > 0 && (
            <div
              className={styles.capacitySegmentChannel}
              style={{ width: `${channelPct}%` }}
            />
          )}
          {entityPct > 0 && (
            <div
              className={styles.capacitySegmentEntity}
              style={{ width: `${entityPct}%` }}
            />
          )}
        </div>
      </Stack>
    </Tooltip>
  );
}

export function DomainList() {
  const t = useTranslate();
  const { open } = useNotification();
  const { push } = useConsoleNavigation();
  const { data: canWrite } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.edit,
  });
  const canEdit = Boolean(canWrite?.can);

  const [data, setData] = useState<DomainTreeResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleteTarget, setDeleteTarget] = useState<{
    id: string;
    name: string;
  } | null>(null);
  const [deleting, setDeleting] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [viewMode, setViewMode] = useState<ViewMode>("territories");
  const [showArchived, setShowArchived] = useState(false);
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const res = await fetchDomainTree({ signal });
        if (!signal?.aborted) setData(res);
      } catch (err) {
        if (!signal?.aborted) {
          presentProblemNotification(t, err);
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      const active = document.activeElement;
      if (
        active instanceof HTMLElement &&
        (active.tagName === "INPUT" ||
          active.tagName === "TEXTAREA" ||
          active.tagName === "SELECT" ||
          active.isContentEditable)
      ) {
        return;
      }
      event.preventDefault();
      searchInputRef.current?.focus();
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  const stats = useMemo(
    () =>
      summarizeEcosystemStats(
        data ?? {
          domains: [],
          uncategorized_entity_count: 0,
          uncategorized_channel_count: 0,
        },
      ),
    [data],
  );

  const filteredActiveRoots = useMemo(
    () => filterDomainTree(stats.activeRoots, searchQuery),
    [stats.activeRoots, searchQuery],
  );

  const filteredArchivedRoots = useMemo(
    () => filterDomainTree(stats.archivedRoots, searchQuery),
    [stats.archivedRoots, searchQuery],
  );

  const hasSearchMatchInArchived =
    searchQuery.trim().length > 0 && filteredArchivedRoots.length > 0;
  const archivedVisible = showArchived || hasSearchMatchInArchived;

  const topologyDomains = useMemo(
    () =>
      archivedVisible
        ? [...filteredActiveRoots, ...filteredArchivedRoots]
        : filteredActiveRoots,
    [archivedVisible, filteredActiveRoots, filteredArchivedRoots],
  );

  const uncatEntities = stats.uncategorizedEntities;
  const uncatChannels = stats.uncategorizedChannels;

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await deleteDomain(deleteTarget.id);
      open?.({
        type: "success",
        message: t("domains.deleted", { name: deleteTarget.name }),
      });
      setDeleteTarget(null);
      void load();
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setDeleting(false);
    }
  };

  const renderTerritoryIsland = (
    root: DomainTreeNode,
    archivedSection: boolean,
  ) => {
    const visual = resolveDomainVisual({
      name: root.name,
      description: root.description,
    });
    const Icon = visual.Icon;
    const isFlowing = root.channel_count > 0 && !visual.isArchived;
    const summary = humanizeTechnicalText(root.description);

    return (
      <section
        key={root.id}
        className={`${styles.territoryIsland} ${
          archivedSection ? styles.territoryArchived : ""
        }`}
        style={{ "--domain-accent": visual.cssAccentVar } as CSSProperties}
      >
        <div className={styles.territoryHeader}>
          <Group gap="sm" align="flex-start" wrap="nowrap" style={{ flex: 1, minWidth: 240 }}>
            <ThemeIcon
              size={42}
              radius="md"
              variant="light"
              color={visual.color}
              style={{ flexShrink: 0 }}
            >
              <Icon size={22} />
            </ThemeIcon>
            <Stack gap={4} style={{ minWidth: 0, flex: 1 }}>
              <Group gap="xs" wrap="wrap" align="center">
                <Anchor
                  href={`/console/domains/${root.id}`}
                  fw={700}
                  size="lg"
                  onClick={(e) => {
                    if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
                      e.preventDefault();
                      push(`/console/domains/${root.id}`);
                    }
                  }}
                >
                  {root.name}
                </Anchor>
                {archivedSection ? (
                  <Badge size="xs" variant="light" color="gray" tt="none">
                    {t("domains.visual.archivedBadge")}
                  </Badge>
                ) : (
                  <Badge
                    size="xs"
                    variant="light"
                    color={isFlowing ? "teal" : "gray"}
                    leftSection={
                      <span
                        className={
                          isFlowing ? styles.vitalDotHealthy : styles.vitalDotIdle
                        }
                        aria-hidden="true"
                      />
                    }
                    tt="none"
                  >
                    {isFlowing
                      ? t("domains.visual.activeFlowing")
                      : t("domains.visual.dormantBlueprint")}
                  </Badge>
                )}
              </Group>
              {summary && (
                <Text size="xs" c="dimmed" lineClamp={2}>
                  {summary}
                </Text>
              )}
            </Stack>
          </Group>

          <Group gap="sm" wrap="wrap" align="center">
            <CapacityMeter
              channelCount={root.channel_count}
              entityCount={root.entity_count}
              maxVolume={stats.maxRootVolume}
              directLabel={t("domains.visual.directCounts", {
                entities: root.direct_entity_count,
                channels: root.direct_channel_count,
              })}
              totalLabel={t("domains.visual.totalSubtreeCounts", {
                entities: root.entity_count,
                channels: root.channel_count,
              })}
            />

            <Group gap="xs" wrap="nowrap">
              <Button
                size="xs"
                variant="light"
                color={visual.color}
                rightSection={<ArrowRightIcon size={14} />}
                onClick={() => push(`/console/domains/${root.id}`)}
              >
                {t("domains.visual.enterDomain")}
              </Button>

              {canEdit && root.depth < 3 && (
                <Tooltip label={t("domains.visual.createSubdomain")} withinPortal>
                  <Button
                    size="xs"
                    variant="subtle"
                    color={visual.color}
                    aria-label={t("domains.visual.createSubdomain")}
                    onClick={() =>
                      push(`/console/domains/new?parent_id=${root.id}`)
                    }
                  >
                    <PlusIcon size={14} />
                  </Button>
                </Tooltip>
              )}

              {canEdit && (
                <Menu position="bottom-end" withinPortal>
                  <Menu.Target>
                    <ActionIcon
                      size="sm"
                      variant="subtle"
                      color="gray"
                      aria-label={t("savedViews.actions")}
                    >
                      <DotsIcon size={15} />
                    </ActionIcon>
                  </Menu.Target>
                  <Menu.Dropdown>
                    <Menu.Item
                      leftSection={<PencilIcon size={14} />}
                      onClick={() => push(`/console/domains/${root.id}/edit`)}
                    >
                      {t("actions.edit")}
                    </Menu.Item>
                    <Menu.Item
                      color="red"
                      leftSection={<TrashIcon size={14} />}
                      onClick={() =>
                        setDeleteTarget({ id: root.id, name: root.name })
                      }
                    >
                      {t("actions.delete")}
                    </Menu.Item>
                  </Menu.Dropdown>
                </Menu>
              )}
            </Group>
          </Group>
        </div>

        {root.children.length > 0 ? (
          <div className={styles.subdomainGrid}>
            {root.children.map((child) => {
              const childVisual = resolveDomainVisual({
                name: child.name,
                description: child.description,
                pathNames: [root.name],
              });
              const ChildIcon = childVisual.Icon;
              const childSummary = humanizeTechnicalText(child.description);
              const childVolumeMax = Math.max(
                root.entity_count + root.channel_count,
                1,
              );
              const childChannelPct = Math.min(
                100,
                Math.round((child.channel_count / childVolumeMax) * 100),
              );
              const childEntityPct = Math.min(
                100 - childChannelPct,
                Math.round((child.entity_count / childVolumeMax) * 100),
              );

              const tileElement = (
                <article
                  key={child.id}
                  className={styles.subdomainTile}
                  style={
                    {
                      "--domain-accent": childVisual.cssAccentVar,
                    } as CSSProperties
                  }
                  onClick={() => push(`/console/domains/${child.id}`)}
                >
                  <Stack gap={6}>
                    <Group justify="space-between" wrap="nowrap" gap={8}>
                      <Group gap={10} wrap="nowrap" style={{ minWidth: 0 }}>
                        <ThemeIcon
                          size={34}
                          radius="md"
                          variant="light"
                          color={childVisual.color}
                          style={{ flexShrink: 0 }}
                        >
                          <ChildIcon size={18} />
                        </ThemeIcon>
                        <Anchor
                          href={`/console/domains/${child.id}`}
                          fw={700}
                          size="sm"
                          truncate="end"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (
                              !e.metaKey &&
                              !e.ctrlKey &&
                              !e.shiftKey &&
                              !e.altKey
                            ) {
                              e.preventDefault();
                              push(`/console/domains/${child.id}`);
                            }
                          }}
                        >
                          {child.name}
                        </Anchor>
                      </Group>
                      <Group gap={4} wrap="nowrap" style={{ flexShrink: 0 }}>
                        <span className={styles.tileArrow} aria-hidden="true">
                          <ArrowRightIcon size={14} />
                        </span>
                        {canEdit && (
                          <Menu position="bottom-end" withinPortal>
                            <Menu.Target>
                              <ActionIcon
                                size="xs"
                                variant="subtle"
                                color="gray"
                                aria-label={t("savedViews.actions")}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <DotsIcon size={14} />
                              </ActionIcon>
                            </Menu.Target>
                            <Menu.Dropdown onClick={(e) => e.stopPropagation()}>
                              <Menu.Item
                                leftSection={<PencilIcon size={14} />}
                                onClick={() =>
                                  push(`/console/domains/${child.id}/edit`)
                                }
                              >
                                {t("actions.edit")}
                              </Menu.Item>
                              {child.depth < 3 && (
                                <Menu.Item
                                  leftSection={<PlusIcon size={14} />}
                                  onClick={() =>
                                    push(
                                      `/console/domains/new?parent_id=${child.id}`,
                                    )
                                  }
                                >
                                  {t("domains.visual.createSubdomain")}
                                </Menu.Item>
                              )}
                              <Menu.Item
                                color="red"
                                leftSection={<TrashIcon size={14} />}
                                onClick={() =>
                                  setDeleteTarget({
                                    id: child.id,
                                    name: child.name,
                                  })
                                }
                              >
                                {t("actions.delete")}
                              </Menu.Item>
                            </Menu.Dropdown>
                          </Menu>
                        )}
                      </Group>
                    </Group>

                    {child.children.length > 0 && (
                      <Group gap={4} wrap="wrap">
                        {child.children.map((grandchild) => (
                          <Badge
                            key={grandchild.id}
                            size="xs"
                            variant="light"
                            color={childVisual.color}
                            tt="none"
                            style={{ cursor: "pointer" }}
                            onClick={(e) => {
                              e.stopPropagation();
                              push(`/console/domains/${grandchild.id}`);
                            }}
                          >
                            {grandchild.name}
                          </Badge>
                        ))}
                      </Group>
                    )}
                  </Stack>

                  <Stack gap={4} mt="xs">
                    <Group justify="space-between" wrap="nowrap">
                      <Group gap={6} wrap="nowrap">
                        <Group gap={3} wrap="nowrap">
                          <RouteIcon size={12} />
                          <Text
                            size="xs"
                            fw={600}
                            c={child.channel_count > 0 ? "teal" : "dimmed"}
                          >
                            {child.channel_count}
                          </Text>
                        </Group>
                        <Text size="xs" c="dimmed">
                          →
                        </Text>
                        <Group gap={3} wrap="nowrap">
                          <TableIcon size={12} />
                          <Text
                            size="xs"
                            fw={600}
                            c={child.entity_count > 0 ? "blue" : "dimmed"}
                          >
                            {child.entity_count}
                          </Text>
                        </Group>
                      </Group>
                      {child.children.length > 0 && (
                        <Text size="xs" c="dimmed">
                          {t("domains.subdomains")}: {child.children.length}
                        </Text>
                      )}
                    </Group>
                    <div className={styles.capacityBar}>
                      {childChannelPct > 0 && (
                        <div
                          className={styles.capacitySegmentChannel}
                          style={{ width: `${childChannelPct}%` }}
                        />
                      )}
                      {childEntityPct > 0 && (
                        <div
                          className={styles.capacitySegmentEntity}
                          style={{ width: `${childEntityPct}%` }}
                        />
                      )}
                    </div>
                  </Stack>
                </article>
              );

              return childSummary ? (
                <Tooltip
                  key={child.id}
                  label={childSummary}
                  multiline
                  maw={280}
                  withinPortal
                >
                  {tileElement}
                </Tooltip>
              ) : (
                tileElement
              );
            })}
          </div>
        ) : (
          root.entity_count === 0 &&
          root.channel_count === 0 && (
            <div className={styles.emptyBlueprintSlot}>
              <Group gap="sm" wrap="nowrap">
                <ThemeIcon size="md" variant="light" color={visual.color}>
                  <SparklesIcon size={16} />
                </ThemeIcon>
                <Stack gap={2}>
                  <Text size="xs" fw={600}>
                    {t("domains.visual.emptyBlueprintTitle")}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {t("domains.visual.emptyBlueprintSubtitle")}
                  </Text>
                </Stack>
              </Group>
              <Group gap="xs" wrap="wrap">
                {canEdit && root.depth < 3 && (
                  <Button
                    size="xs"
                    variant="light"
                    color={visual.color}
                    leftSection={<PlusIcon size={13} />}
                    onClick={() =>
                      push(`/console/domains/new?parent_id=${root.id}`)
                    }
                  >
                    {t("domains.visual.createSubdomain")}
                  </Button>
                )}
                <Button
                  size="xs"
                  variant="subtle"
                  color={visual.color}
                  onClick={() => push(`/console/domains/${root.id}`)}
                >
                  {t("domains.visual.enterDomain")}
                </Button>
              </Group>
            </div>
          )
        )}
      </section>
    );
  };

  return (
    <PageChrome
      title={t("domains.title")}
      actions={
        <CreateListAction
          resource={ModuleId.domains}
          href="/console/domains/new"
        >
          {t("domains.create")}
        </CreateListAction>
      }
    >
      <Stack gap="md">
        <Paper className={styles.ecosystemBanner} radius="lg">
          <Group
            justify="space-between"
            align="center"
            wrap="wrap"
            gap="sm"
          >
            <Group
              align="center"
              wrap="wrap"
              gap="xs"
              style={{ flex: "1 1 460px" }}
            >
              <Tooltip label={t("domains.visual.channelsSupply")} withinPortal>
                <Box className={styles.pipelineStage}>
                  <ThemeIcon color="teal" variant="light" size="md" radius="md">
                    <RouteIcon size={17} />
                  </ThemeIcon>
                  <Group gap={6} align="baseline" wrap="nowrap">
                    <Text size="lg" fw={700} lh={1.1}>
                      {stats.totalChannels}
                    </Text>
                    <Text size="xs" fw={600} c="dimmed">
                      {t("domains.panorama.channelsColumn")}
                    </Text>
                  </Group>
                </Box>
              </Tooltip>

              <PipelineConnector />

              <Tooltip label={t("domains.visual.domainsOrganize")} withinPortal>
                <Box className={styles.pipelineStage}>
                  <ThemeIcon color="blue" variant="light" size="md" radius="md">
                    <LayersLinkedIcon size={17} />
                  </ThemeIcon>
                  <Group gap={6} align="baseline" wrap="nowrap">
                    <Text size="lg" fw={700} lh={1.1}>
                      {stats.totalDomains}
                    </Text>
                    <Text size="xs" fw={600} c="dimmed">
                      {t("domains.title")}
                    </Text>
                  </Group>
                </Box>
              </Tooltip>

              <PipelineConnector />

              <Tooltip label={t("domains.visual.entitiesServe")} withinPortal>
                <Box className={styles.pipelineStage}>
                  <ThemeIcon
                    color="indigo"
                    variant="light"
                    size="md"
                    radius="md"
                  >
                    <TableIcon size={17} />
                  </ThemeIcon>
                  <Group gap={6} align="baseline" wrap="nowrap">
                    <Text size="lg" fw={700} lh={1.1}>
                      {stats.totalEntities}
                    </Text>
                    <Text size="xs" fw={600} c="dimmed">
                      {t("domains.panorama.entitiesColumn")}
                    </Text>
                  </Group>
                </Box>
              </Tooltip>
            </Group>

            {uncatEntities > 0 || uncatChannels > 0 ? (
              <div className={styles.triageDock}>
                <Group gap="sm" wrap="wrap" align="center">
                  <Group gap="xs" wrap="nowrap">
                    <span className={styles.triagePulse} aria-hidden="true" />
                    <Text size="xs" fw={600}>
                      {t("domains.inboxTitle")}
                    </Text>
                  </Group>
                  <Group gap="xs" wrap="wrap">
                    {uncatEntities > 0 && (
                      <Button
                        size="xs"
                        variant="light"
                        color="blue"
                        onClick={() =>
                          push("/console/entities?uncategorized=true")
                        }
                      >
                        {t("domains.triageEntities", { count: uncatEntities })}
                      </Button>
                    )}
                    {uncatChannels > 0 && (
                      <Button
                        size="xs"
                        variant="light"
                        color="teal"
                        onClick={() =>
                          push("/console/channels?uncategorized=true")
                        }
                      >
                        {t("domains.triageChannels", { count: uncatChannels })}
                      </Button>
                    )}
                  </Group>
                </Group>
              </div>
            ) : (
              stats.totalDomains > 0 && (
                <Tooltip label={t("domains.visual.allTriaged")} withinPortal>
                  <Badge
                    size="md"
                    variant="light"
                    color="teal"
                    leftSection={<CheckIcon size={12} />}
                    tt="none"
                  >
                    {t("domains.visual.allTriaged")}
                  </Badge>
                </Tooltip>
              )
            )}
          </Group>
        </Paper>

        {!loading && stats.totalDomains > 0 && (
          <Group justify="space-between" wrap="wrap" gap="sm">
            <TextInput
              ref={searchInputRef}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.currentTarget.value)}
              placeholder={t("domains.searchPlaceholder")}
              leftSection={<SearchIcon size={15} />}
              rightSection={
                searchQuery ? (
                  <ActionIcon
                    size="sm"
                    variant="subtle"
                    color="gray"
                    aria-label={t("domains.flow.clearSelection")}
                    onClick={() => setSearchQuery("")}
                  >
                    <CloseIcon size={14} />
                  </ActionIcon>
                ) : null
              }
              style={{ flex: "1 1 260px", maxWidth: 380 }}
            />

            <Group gap="md" wrap="wrap">
              {stats.archivedRoots.length > 0 && (
                <Switch
                  size="sm"
                  checked={archivedVisible}
                  onChange={(e) => setShowArchived(e.currentTarget.checked)}
                  label={t("domains.visual.showArchived", {
                    count: stats.archivedRoots.length,
                  })}
                />
              )}

              <SegmentedControl
                value={viewMode}
                onChange={(val) => setViewMode(val as ViewMode)}
                data={[
                  {
                    value: "territories",
                    label: (
                      <Group gap={6} wrap="nowrap">
                        <LayoutGridIcon size={14} />
                        <span>{t("domains.visual.viewTerritories")}</span>
                      </Group>
                    ),
                  },
                  {
                    value: "topology",
                    label: (
                      <Group gap={6} wrap="nowrap">
                        <TopologyIcon size={14} />
                        <span>{t("domains.visual.viewTopology")}</span>
                      </Group>
                    ),
                  },
                ]}
              />
            </Group>
          </Group>
        )}

        {loading && !data ? (
          <Text size="sm" c="dimmed">
            {t("common.loading")}
          </Text>
        ) : stats.totalDomains === 0 ? (
          <Paper withBorder p="xl" radius="lg">
            <Stack align="center" gap="sm">
              <ZeroDomainBlueprintSvg />
              <Text size="md" fw={700}>
                {t("domains.visual.emptyBlueprintTitle")}
              </Text>
              <Text size="sm" c="dimmed">
                {t("domains.empty")}
              </Text>
              <CreateListAction
                resource={ModuleId.domains}
                href="/console/domains/new"
              >
                {t("domains.create")}
              </CreateListAction>
            </Stack>
          </Paper>
        ) : filteredActiveRoots.length === 0 &&
          (!archivedVisible || filteredArchivedRoots.length === 0) ? (
          <Paper withBorder p="lg" radius="md">
            <Stack align="center" gap="xs">
              <SearchIcon size={22} />
              <Text size="sm" c="dimmed">
                {t("domains.emptyMatch")}
              </Text>
            </Stack>
          </Paper>
        ) : viewMode === "topology" ? (
          <DomainLandscapeFlow
            domains={topologyDomains}
            totalEntities={stats.totalEntities}
            totalChannels={stats.totalChannels}
            onOpenDomain={(id) => push(`/console/domains/${id}`)}
            onCreateSubdomain={(parentId) =>
              push(`/console/domains/new?parent_id=${parentId}`)
            }
            canEdit={canEdit}
          />
        ) : (
          <Stack gap="md">
            {filteredActiveRoots.map((root) =>
              renderTerritoryIsland(root, false),
            )}

            {archivedVisible && filteredArchivedRoots.length > 0 && (
              <Stack gap="sm" mt="sm">
                <Group gap="xs">
                  <ArchiveIcon size={16} />
                  <Text size="sm" fw={600} c="dimmed">
                    {t("domains.visual.archivedSectionTitle")}
                  </Text>
                </Group>
                {filteredArchivedRoots.map((root) =>
                  renderTerritoryIsland(root, true),
                )}
              </Stack>
            )}
          </Stack>
        )}
      </Stack>

      <ConfirmActionModal
        opened={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title={t("domains.deleteConfirmTitle")}
        confirmLabel={t("actions.delete")}
        confirmColor="red"
        loading={deleting}
        onConfirm={confirmDelete}
      >
        <Text size="sm">
          {t("domains.deleteConfirmBody", { name: deleteTarget?.name ?? "" })}
        </Text>
      </ConfirmActionModal>
    </PageChrome>
  );
}
