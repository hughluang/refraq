"use client";

import {
  ActionIcon,
  Badge,
  Box,
  Button,
  Divider,
  Group,
  Menu,
  Paper,
  ScrollArea,
  Stack,
  Text,
  TextInput,
  Tooltip,
  Tree,
  UnstyledButton,
  useTree,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useMemo, useState } from "react";

import {
  ChevronDownIcon,
  DotsIcon,
  EmptyIcon,
  NavCollapseIcon,
  NavExpandIcon,
  PencilIcon,
  PlusIcon,
  RouteIcon,
  SearchIcon,
  SortAscIcon,
  SortDescIcon,
  TrashIcon,
} from "@/components/icons";
import { DomainIcon } from "@/features/domains/DomainIcon";
import {
  buildTreeData,
  cappedTreeIndentPx,
  filterDomainTree,
  findDomainInTree,
  findSiblingsInTree,
  indexDomainTree,
} from "@/features/domains/treeUtils";
import type { DomainTreeNode } from "@/features/domains/types";

export type DomainTreeRailProps = {
  tree: DomainTreeNode[];
  activeDomainId: string | null;
  isUncategorized: boolean;
  uncategorizedCount: number;
  canWrite: boolean;
  open: boolean;
  onToggleOpen: () => void;
  onSelectOverview: () => void;
  onSelectUncategorized: () => void;
  onSelectDomain: (domainId: string) => void;
  onCreateSubdomain: (parent: DomainTreeNode) => void;
  onEditDomain: (domain: DomainTreeNode) => void;
  onMoveDomain: (domain: DomainTreeNode) => void;
  onReorderDomain: (domain: DomainTreeNode, direction: "up" | "down") => void;
  onTransferDomain: (domain: DomainTreeNode) => void;
  onDeleteDomain: (domain: DomainTreeNode) => void;
};

export function DomainTreeRail({
  tree,
  activeDomainId,
  isUncategorized,
  uncategorizedCount,
  canWrite,
  open,
  onToggleOpen,
  onSelectOverview,
  onSelectUncategorized,
  onSelectDomain,
  onCreateSubdomain,
  onEditDomain,
  onMoveDomain,
  onReorderDomain,
  onTransferDomain,
  onDeleteDomain,
}: DomainTreeRailProps) {
  const t = useTranslate();
  const [query, setQuery] = useState("");
  const nodeIndex = useMemo(() => indexDomainTree(tree), [tree]);

  const { filtered, matchedAncestorIds } = useMemo(
    () => filterDomainTree(tree, query),
    [tree, query],
  );

  const treeData = useMemo(() => buildTreeData(filtered), [filtered]);

  const initialExpandedState = useMemo(() => {
    const state: Record<string, boolean> = {};
    if (activeDomainId) {
      const active = findDomainInTree(tree, activeDomainId);
      if (active) {
        for (const crumb of active.path) {
          if (crumb.id !== activeDomainId) {
            state[crumb.id] = true;
          }
        }
      }
    }
    return state;
  }, [activeDomainId, tree]);

  const treeController = useTree({
    initialSelectedState: activeDomainId ? [activeDomainId] : [],
    initialExpandedState,
  });

  useEffect(() => {
    if (activeDomainId) {
      treeController.setSelectedState([activeDomainId]);
      const active = findDomainInTree(tree, activeDomainId);
      if (active) {
        const nextExpanded: Record<string, boolean> = {
          ...treeController.expandedState,
        };
        for (const crumb of active.path) {
          if (crumb.id !== activeDomainId) {
            nextExpanded[crumb.id] = true;
          }
        }
        treeController.setExpandedState(nextExpanded);
      }
    } else {
      treeController.clearSelected();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeDomainId, tree]);

  useEffect(() => {
    if (query.trim().length === 0) return;
    for (const id of matchedAncestorIds) {
      treeController.expand(id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, matchedAncestorIds]);

  if (!open) {
    return (
      <Button
        size="xs"
        variant="default"
        leftSection={<NavExpandIcon size={14} />}
        onClick={onToggleOpen}
        aria-label={t("domains.actions.expandRail")}
      >
        {t("domains.actions.expandRail")}
      </Button>
    );
  }

  const overviewActive = !activeDomainId && !isUncategorized;

  return (
    <Paper
      withBorder
      radius="md"
      p="xs"
      style={{
        display: "flex",
        flexDirection: "column",
        flex: "1 1 auto",
        minHeight: 0,
        overflow: "hidden",
      }}
      data-testid="domain-tree-rail"
    >
      <Group justify="space-between" mb="xs" px={4} wrap="nowrap">
        <Text size="xs" fw={600} c="dimmed" tt="uppercase">
          {t("domains.title")}
        </Text>
        <Tooltip label={t("domains.actions.collapseRail")} withinPortal>
          <ActionIcon
            size="xs"
            variant="subtle"
            color="gray"
            aria-label={t("domains.actions.collapseRail")}
            onClick={onToggleOpen}
          >
            <NavCollapseIcon size={14} />
          </ActionIcon>
        </Tooltip>
      </Group>

      <Stack gap={2} mb="xs">
        <UnstyledButton
          px="xs"
          py={6}
          onClick={onSelectOverview}
          aria-current={overviewActive ? "page" : undefined}
          style={{
            borderRadius: "var(--mantine-radius-sm)",
            backgroundColor: overviewActive
              ? "var(--mantine-color-blue-light)"
              : undefined,
          }}
        >
          <Group gap="xs" wrap="nowrap">
            <DomainIcon size={14} />
            <Text size="xs" fw={overviewActive ? 600 : 500}>
              {t("domains.overview")}
            </Text>
          </Group>
        </UnstyledButton>

        <UnstyledButton
          px="xs"
          py={6}
          onClick={onSelectUncategorized}
          aria-current={isUncategorized ? "page" : undefined}
          style={{
            borderRadius: "var(--mantine-radius-sm)",
            backgroundColor: isUncategorized
              ? "var(--mantine-color-blue-light)"
              : undefined,
          }}
        >
          <Group justify="space-between" wrap="nowrap">
            <Group gap="xs" wrap="nowrap">
              <EmptyIcon size={14} />
              <Text size="xs" fw={isUncategorized ? 600 : 500}>
                {t("domains.uncategorized")}
              </Text>
            </Group>
            <Badge size="xs" variant="light" color="gray">
              {uncategorizedCount}
            </Badge>
          </Group>
        </UnstyledButton>
      </Stack>

      <Divider mb="xs" />

      <TextInput
        size="xs"
        mb="xs"
        value={query}
        onChange={(e) => setQuery(e.currentTarget.value)}
        placeholder={t("domains.searchPlaceholder")}
        leftSection={<SearchIcon size={13} />}
        onKeyDown={(e) => {
          if (e.key === "Escape" && query) {
            e.stopPropagation();
            setQuery("");
          }
        }}
      />

      <ScrollArea style={{ flex: "1 1 auto", minHeight: 0 }}>
        {treeData.length === 0 ? (
          <Text size="xs" c="dimmed" ta="center" py="md">
            {query.trim() ? t("domains.emptyMatch") : t("domains.empty")}
          </Text>
        ) : (
          <Tree
            data={treeData}
            tree={treeController}
            levelOffset={0}
            expandOnClick={false}
            selectOnClick={false}
            renderNode={({
              node,
              level,
              expanded,
              hasChildren,
              elementProps,
            }) => {
              const domain = nodeIndex.get(node.value);
              if (!domain) return null;
              const isSelected = activeDomainId === domain.id;
              const assetCount = domain.entity_count + domain.channel_count;
              const siblings = findSiblingsInTree(tree, domain.parent_id);
              const siblingIndex = siblings.findIndex((s) => s.id === domain.id);
              const canMoveUp = siblingIndex > 0;
              const canMoveDown =
                siblingIndex !== -1 && siblingIndex < siblings.length - 1;
              const indentPx = cappedTreeIndentPx(level);

              return (
                <Box
                  {...elementProps}
                  data-domain-rail-node={domain.id}
                  style={{
                    ...elementProps.style,
                    paddingLeft: indentPx + 2,
                    paddingRight: 4,
                    paddingTop: 3,
                    paddingBottom: 3,
                    borderRadius: "var(--mantine-radius-sm)",
                    backgroundColor: isSelected
                      ? "var(--mantine-color-blue-light)"
                      : undefined,
                  }}
                >
                  <Group justify="space-between" wrap="nowrap" gap={4}>
                    <Group gap={4} wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
                      {hasChildren ? (
                        <ActionIcon
                          size="xs"
                          variant="subtle"
                          color="gray"
                          aria-label={expanded ? "Collapse" : "Expand"}
                          onClick={(e) => {
                            e.stopPropagation();
                            treeController.toggleExpanded(domain.id);
                          }}
                        >
                          {expanded ? (
                            <ChevronDownIcon size={12} />
                          ) : (
                            <NavExpandIcon size={12} />
                          )}
                        </ActionIcon>
                      ) : (
                        <Box w={18} style={{ flexShrink: 0 }} />
                      )}
                      <UnstyledButton
                        onClick={() => onSelectDomain(domain.id)}
                        style={{ minWidth: 0, flex: 1 }}
                        aria-current={isSelected ? "page" : undefined}
                      >
                        <Group gap={6} wrap="nowrap" style={{ minWidth: 0 }}>
                          <DomainIcon size={13} style={{ flexShrink: 0 }} />
                          <Text
                            size="xs"
                            fw={isSelected ? 600 : 400}
                            truncate="end"
                          >
                            {domain.name}
                          </Text>
                        </Group>
                      </UnstyledButton>
                    </Group>

                    <Group gap={2} wrap="nowrap" style={{ flexShrink: 0 }}>
                      <Badge size="xs" variant="light" color="gray">
                        {assetCount}
                      </Badge>
                      {canWrite && (
                        <>
                          <Tooltip
                            label={t("domains.actions.addSubdomain")}
                            withinPortal
                          >
                            <ActionIcon
                              size="xs"
                              variant="subtle"
                              color="gray"
                              aria-label={`${t("domains.actions.addSubdomain")}: ${domain.name}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                onCreateSubdomain(domain);
                              }}
                            >
                              <PlusIcon size={12} />
                            </ActionIcon>
                          </Tooltip>
                          <Menu position="bottom-end" withinPortal>
                            <Menu.Target>
                              <ActionIcon
                                size="xs"
                                variant="subtle"
                                color="gray"
                                aria-label={t("domains.actions.moreFor", {
                                  name: domain.name,
                                })}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <DotsIcon size={12} />
                              </ActionIcon>
                            </Menu.Target>
                            <Menu.Dropdown>
                              <Menu.Item
                                leftSection={<PencilIcon size={14} />}
                                onClick={() => onEditDomain(domain)}
                              >
                                {t("domains.actions.edit")}
                              </Menu.Item>
                              <Menu.Item
                                leftSection={<RouteIcon size={14} />}
                                onClick={() => onMoveDomain(domain)}
                              >
                                {t("domains.actions.move")}
                              </Menu.Item>
                              <Menu.Item
                                leftSection={<SortAscIcon size={14} />}
                                disabled={!canMoveUp}
                                onClick={() => onReorderDomain(domain, "up")}
                              >
                                {t("domains.actions.moveUp")}
                              </Menu.Item>
                              <Menu.Item
                                leftSection={<SortDescIcon size={14} />}
                                disabled={!canMoveDown}
                                onClick={() => onReorderDomain(domain, "down")}
                              >
                                {t("domains.actions.moveDown")}
                              </Menu.Item>
                              <Menu.Item
                                leftSection={<DomainIcon size={14} />}
                                onClick={() => onTransferDomain(domain)}
                              >
                                {t("domains.actions.transfer")}
                              </Menu.Item>
                              <Menu.Divider />
                              <Menu.Item
                                color="red"
                                leftSection={<TrashIcon size={14} />}
                                onClick={() => onDeleteDomain(domain)}
                              >
                                {t("domains.actions.delete")}
                              </Menu.Item>
                            </Menu.Dropdown>
                          </Menu>
                        </>
                      )}
                    </Group>
                  </Group>
                </Box>
              );
            }}
          />
        )}
      </ScrollArea>
    </Paper>
  );
}
