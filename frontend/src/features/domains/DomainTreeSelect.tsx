"use client";

import {
  ActionIcon,
  Badge,
  Box,
  Button,
  Group,
  Popover,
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
  CheckIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  EmptyIcon,
  NavExpandIcon,
  SearchIcon,
} from "@/components/icons";
import { DomainIcon } from "@/features/domains/DomainIcon";
import {
  buildTreeData,
  cappedTreeIndentPx,
  filterDomainTree,
  findDomainInTree,
  indexDomainTree,
  truncateMiddlePath,
} from "@/features/domains/treeUtils";
import type { DomainTreeNode } from "@/features/domains/types";

type Props = {
  tree: DomainTreeNode[];
  value: string | null;
  uncategorized?: boolean;
  uncategorizedCount?: number;
  countKind?: "entity" | "channel";
  allowUncategorized?: boolean;
  allowAll?: boolean;
  excludeSubtreeId?: string;
  placeholder?: string;
  size?: "xs" | "sm";
  onChange: (next: { domainId: string | null; uncategorized: boolean }) => void;
};

export function DomainTreeSelect({
  tree,
  value,
  uncategorized = false,
  uncategorizedCount = 0,
  countKind = "entity",
  allowUncategorized = true,
  allowAll = true,
  excludeSubtreeId,
  placeholder,
  size = "xs",
  onChange,
}: Props) {
  const t = useTranslate();
  const [opened, setOpened] = useState(false);
  const [query, setQuery] = useState("");

  const nodeIndex = useMemo(() => indexDomainTree(tree), [tree]);

  const { filtered, matchedAncestorIds } = useMemo(
    () => filterDomainTree(tree, query),
    [tree, query],
  );

  const treeData = useMemo(
    () => buildTreeData(filtered, excludeSubtreeId),
    [filtered, excludeSubtreeId],
  );

  const initialExpandedState = useMemo(() => {
    const state: Record<string, boolean> = {};
    if (value) {
      const node = findDomainInTree(tree, value);
      if (node) {
        for (const crumb of node.path) {
          if (crumb.id !== value) {
            state[crumb.id] = true;
          }
        }
      }
    }
    return state;
  }, [tree, value]);

  const treeController = useTree({
    initialSelectedState: value ? [value] : [],
    initialExpandedState,
  });

  useEffect(() => {
    if (value) {
      treeController.setSelectedState([value]);
      const node = findDomainInTree(tree, value);
      if (node) {
        const nextExpanded: Record<string, boolean> = {
          ...treeController.expandedState,
        };
        for (const crumb of node.path) {
          if (crumb.id !== value) {
            nextExpanded[crumb.id] = true;
          }
        }
        treeController.setExpandedState(nextExpanded);
      }
    } else {
      treeController.clearSelected();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, value, tree]);

  useEffect(() => {
    if (query.trim().length === 0) return;
    for (const id of matchedAncestorIds) {
      treeController.expand(id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, matchedAncestorIds]);

  const selectedNode = value ? nodeIndex.get(value) : undefined;
  const fullPathLabel = selectedNode
    ? selectedNode.path.map((p) => p.name).join(" / ")
    : null;

  let buttonLabel = placeholder ?? t("domains.filterAll");
  if (uncategorized) {
    buttonLabel = t("domains.uncategorized");
  } else if (fullPathLabel) {
    buttonLabel = truncateMiddlePath(fullPathLabel);
  }

  const active = uncategorized || selectedNode !== undefined;

  const triggerButton = (
    <Button
      size={size}
      variant={active ? "light" : "default"}
      color={active ? "blue" : "gray"}
      leftSection={<DomainIcon size={14} />}
      rightSection={
        opened ? <ChevronUpIcon size={14} /> : <ChevronDownIcon size={14} />
      }
      onClick={() => setOpened((prev) => !prev)}
      aria-label={fullPathLabel ?? buttonLabel}
    >
      <Text size={size} truncate="end" span>
        {buttonLabel}
      </Text>
    </Button>
  );

  return (
    <Popover
      opened={opened}
      onChange={setOpened}
      position="bottom-start"
      width={320}
      shadow="md"
    >
      <Popover.Target>
        {fullPathLabel && fullPathLabel !== buttonLabel ? (
          <Tooltip label={fullPathLabel} withinPortal>
            {triggerButton}
          </Tooltip>
        ) : (
          triggerButton
        )}
      </Popover.Target>
      <Popover.Dropdown p="xs">
        <Stack gap="xs">
          <TextInput
            size="xs"
            value={query}
            onChange={(e) => setQuery(e.currentTarget.value)}
            placeholder={t("domains.searchPlaceholder")}
            leftSection={<SearchIcon size={13} />}
          />
          <ScrollArea.Autosize mah={300}>
            <Stack gap={2}>
              {allowAll && (
                <UnstyledButton
                  px="xs"
                  py={6}
                  style={{ borderRadius: "var(--mantine-radius-sm)" }}
                  onClick={() => {
                    onChange({ domainId: null, uncategorized: false });
                    setOpened(false);
                  }}
                >
                  <Group justify="space-between" wrap="nowrap">
                    <Group gap="xs" wrap="nowrap">
                      <DomainIcon size={14} />
                      <Text size="xs" fw={!uncategorized && !value ? 600 : 400}>
                        {placeholder ?? t("domains.filterAll")}
                      </Text>
                    </Group>
                    {!uncategorized && !value && <CheckIcon size={13} />}
                  </Group>
                </UnstyledButton>
              )}
              {allowUncategorized && (
                <UnstyledButton
                  px="xs"
                  py={6}
                  style={{ borderRadius: "var(--mantine-radius-sm)" }}
                  onClick={() => {
                    onChange({ domainId: null, uncategorized: true });
                    setOpened(false);
                  }}
                >
                  <Group justify="space-between" wrap="nowrap">
                    <Group gap="xs" wrap="nowrap">
                      <EmptyIcon size={14} />
                      <Text size="xs" fw={uncategorized ? 600 : 400}>
                        {t("domains.uncategorized")}
                      </Text>
                    </Group>
                    <Group gap={4} wrap="nowrap">
                      <Badge size="xs" variant="light" color="gray">
                        {uncategorizedCount}
                      </Badge>
                      {uncategorized && <CheckIcon size={13} />}
                    </Group>
                  </Group>
                </UnstyledButton>
              )}
              {treeData.length === 0 ? (
                <Text size="xs" c="dimmed" ta="center" py="sm">
                  {t("domains.emptyMatch")}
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
                    const isSelected = !uncategorized && value === node.value;
                    const count = domain
                      ? countKind === "channel"
                        ? domain.channel_count
                        : domain.entity_count
                      : 0;
                    const indentPx = cappedTreeIndentPx(level);
                    return (
                      <Box
                        {...elementProps}
                        data-domain-tree-option={node.value}
                        data-indent-px={indentPx}
                        style={{
                          ...elementProps.style,
                          paddingLeft: indentPx + 4,
                          paddingRight: 6,
                          paddingTop: 4,
                          paddingBottom: 4,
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
                                  treeController.toggleExpanded(node.value);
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
                              style={{ minWidth: 0, flex: 1 }}
                              onClick={() => {
                                onChange({
                                  domainId: node.value,
                                  uncategorized: false,
                                });
                                setOpened(false);
                              }}
                            >
                              <Text
                                size="xs"
                                fw={isSelected ? 600 : 400}
                                truncate="end"
                              >
                                {node.label}
                              </Text>
                            </UnstyledButton>
                          </Group>
                          <Group gap={4} wrap="nowrap" style={{ flexShrink: 0 }}>
                            <Badge size="xs" variant="light" color="gray">
                              {count}
                            </Badge>
                            {isSelected && <CheckIcon size={13} />}
                          </Group>
                        </Group>
                      </Box>
                    );
                  }}
                />
              )}
            </Stack>
          </ScrollArea.Autosize>
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}
