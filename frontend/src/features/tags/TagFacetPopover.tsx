"use client";

import {
  Badge,
  Button,
  Checkbox,
  Divider,
  Group,
  Popover,
  ScrollArea,
  SegmentedControl,
  Stack,
  Text,
  TextInput,
  UnstyledButton,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useMemo, useState } from "react";

import { ChevronDownIcon, SearchIcon, TagIcon } from "@/components/icons";
import { TagNameBadge } from "@/features/tags/TagNameBadge";

export type FacetTagItem = {
  id: string;
  name: string;
  count: number;
};

type Props = {
  facetTags: FacetTagItem[];
  selectedTagIds: string[];
  tagMatch: "all" | "any";
  untagged: boolean;
  untaggedCount?: number;
  onChangeTags: (tagIds: string[]) => void;
  onChangeMatch: (match: "all" | "any") => void;
  onChangeUntagged: (untagged: boolean) => void;
};

export function TagFacetPopover({
  facetTags,
  selectedTagIds,
  tagMatch,
  untagged,
  untaggedCount = 0,
  onChangeTags,
  onChangeMatch,
  onChangeUntagged,
}: Props) {
  const t = useTranslate();
  const [opened, setOpened] = useState(false);
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return facetTags;
    return facetTags.filter((item) => item.name.toLowerCase().includes(q));
  }, [facetTags, query]);

  const active = untagged || selectedTagIds.length > 0;
  let buttonLabel = t("tags.filterTitle");
  if (untagged) {
    buttonLabel = t("tags.untagged");
  } else if (selectedTagIds.length === 1) {
    const one = facetTags.find((item) => item.id === selectedTagIds[0]);
    buttonLabel = one ? one.name : t("tags.filterSelected", { count: 1 });
  } else if (selectedTagIds.length > 1) {
    buttonLabel = t("tags.filterSelected", { count: selectedTagIds.length });
  }

  function toggleTag(id: string) {
    if (untagged) {
      onChangeUntagged(false);
    }
    if (selectedTagIds.includes(id)) {
      onChangeTags(selectedTagIds.filter((item) => item !== id));
    } else {
      onChangeTags([...selectedTagIds, id]);
    }
  }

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
          size="xs"
          variant={active ? "light" : "default"}
          color={active ? "blue" : "gray"}
          leftSection={<TagIcon size={14} />}
          rightSection={<ChevronDownIcon size={14} />}
          onClick={() => setOpened((prev) => !prev)}
        >
          {buttonLabel}
        </Button>
      </Popover.Target>
      <Popover.Dropdown p="xs">
        <Stack gap="xs">
          <Group justify="space-between" wrap="nowrap">
            <Text size="xs" fw={600}>
              {t("tags.matchModeLabel")}
            </Text>
            <SegmentedControl
              size="xs"
              value={tagMatch}
              onChange={(val) => onChangeMatch(val === "any" ? "any" : "all")}
              data={[
                { value: "all", label: t("tags.matchAll") },
                { value: "any", label: t("tags.matchAny") },
              ]}
            />
          </Group>
          <TextInput
            size="xs"
            value={query}
            onChange={(e) => setQuery(e.currentTarget.value)}
            placeholder={t("tags.searchPlaceholder")}
            leftSection={<SearchIcon size={13} />}
          />
          <UnstyledButton
            px="xs"
            py={4}
            style={{ borderRadius: "var(--mantine-radius-sm)" }}
            onClick={() => {
              const next = !untagged;
              onChangeUntagged(next);
              if (next && selectedTagIds.length > 0) {
                onChangeTags([]);
              }
            }}
          >
            <Group justify="space-between" wrap="nowrap">
              <Group gap="xs" wrap="nowrap">
                <Checkbox
                  size="xs"
                  checked={untagged}
                  onChange={() => {}}
                  tabIndex={-1}
                />
                <Text size="xs" fw={untagged ? 600 : 400}>
                  {t("tags.untagged")}
                </Text>
              </Group>
              <Badge size="xs" variant="light" color="gray">
                {untaggedCount}
              </Badge>
            </Group>
          </UnstyledButton>
          <Divider />
          <ScrollArea.Autosize mah={240}>
            <Stack gap={2}>
              {filtered.length === 0 ? (
                <Text size="xs" c="dimmed" ta="center" py="sm">
                  {t("tags.emptyFacet")}
                </Text>
              ) : (
                filtered.map((tag) => {
                  const checked =
                    !untagged && selectedTagIds.includes(tag.id);
                  return (
                    <UnstyledButton
                      key={tag.id}
                      px="xs"
                      py={4}
                      style={{ borderRadius: "var(--mantine-radius-sm)" }}
                      onClick={() => toggleTag(tag.id)}
                    >
                      <Group justify="space-between" wrap="nowrap">
                        <Group gap="xs" wrap="nowrap">
                          <Checkbox
                            size="xs"
                            checked={checked}
                            onChange={() => {}}
                            tabIndex={-1}
                          />
                          <TagNameBadge name={tag.name} />
                        </Group>
                        <Badge size="xs" variant="light" color="gray">
                          {tag.count}
                        </Badge>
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
