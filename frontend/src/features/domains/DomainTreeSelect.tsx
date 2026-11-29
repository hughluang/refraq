"use client";

import {
  Badge,
  Button,
  Group,
  Popover,
  ScrollArea,
  Stack,
  Text,
  TextInput,
  UnstyledButton,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useMemo, useState } from "react";

import {
  CheckIcon,
  ChevronDownIcon,
  EmptyIcon,
  SearchIcon,
  VersionsIcon,
} from "@/components/icons";
import {
  flattenDomainTree,
  type DomainTreeNode,
} from "@/features/domains/types";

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

  const flat = useMemo(
    () => flattenDomainTree(tree, excludeSubtreeId),
    [tree, excludeSubtreeId],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return flat;
    return flat.filter(
      (item) =>
        item.name.toLowerCase().includes(q) ||
        item.pathLabel.toLowerCase().includes(q),
    );
  }, [flat, query]);

  const selected = flat.find((item) => item.id === value);

  let buttonLabel = placeholder ?? t("domains.filterAll");
  if (uncategorized) {
    buttonLabel = t("domains.uncategorized");
  } else if (selected) {
    buttonLabel = selected.pathLabel;
  }

  const active = uncategorized || selected !== undefined;

  return (
    <Popover
      opened={opened}
      onChange={setOpened}
      position="bottom-start"
      width={300}
      shadow="md"
    >
      <Popover.Target>
        <Button
          size={size}
          variant={active ? "light" : "default"}
          color={active ? "blue" : "gray"}
          leftSection={<VersionsIcon size={14} />}
          rightSection={<ChevronDownIcon size={14} />}
          onClick={() => setOpened((prev) => !prev)}
        >
          {buttonLabel}
        </Button>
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
          <ScrollArea.Autosize mah={280}>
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
                      <VersionsIcon size={14} />
                      <Text size="xs" fw={!uncategorized && !value ? 600 : 400}>
                        {t("domains.filterAll")}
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
              {filtered.length === 0 ? (
                <Text size="xs" c="dimmed" ta="center" py="sm">
                  {t("domains.emptyMatch")}
                </Text>
              ) : (
                filtered.map((item) => {
                  const isSelected = !uncategorized && value === item.id;
                  const count =
                    countKind === "channel"
                      ? item.channel_count
                      : item.entity_count;
                  return (
                    <UnstyledButton
                      key={item.id}
                      px="xs"
                      py={6}
                      pl={(item.depth - 1) * 14 + 8}
                      style={{ borderRadius: "var(--mantine-radius-sm)" }}
                      onClick={() => {
                        onChange({ domainId: item.id, uncategorized: false });
                        setOpened(false);
                      }}
                    >
                      <Group justify="space-between" wrap="nowrap">
                        <Text
                          size="xs"
                          fw={isSelected ? 600 : 400}
                          truncate="end"
                        >
                          {item.name}
                        </Text>
                        <Group gap={4} wrap="nowrap">
                          <Badge size="xs" variant="light" color="gray">
                            {count}
                          </Badge>
                          {isSelected && <CheckIcon size={13} />}
                        </Group>
                      </Group>
                    </UnstyledButton>
                  );
                })
              )}
            </Stack>
          </ScrollArea.Autosize>
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}
