"use client";

import { Button, Group, Paper, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { CloseIcon, TagIcon } from "@/components/icons";
import { DomainIcon } from "@/features/domains/DomainIcon";

type Props = {
  selectedCount: number;
  moveLabel?: string;
  onMoveDomain?: () => void;
  onAddTags?: () => void;
  onRemoveTags?: () => void;
  onClear: () => void;
};

export function SelectionActionBar({
  selectedCount,
  moveLabel,
  onMoveDomain,
  onAddTags,
  onRemoveTags,
  onClear,
}: Props) {
  const t = useTranslate();
  if (selectedCount <= 0) return null;

  return (
    <Paper withBorder px="sm" py="xs" radius="md">
      <Group justify="space-between" wrap="wrap" gap="xs">
        <Text size="xs" fw={600}>
          {t("selection.selectedCount", { count: selectedCount })}
        </Text>
        <Group gap="xs" wrap="wrap">
          {onMoveDomain && (
            <Button
              size="xs"
              variant="light"
              color="blue"
              leftSection={<DomainIcon size={14} />}
              onClick={onMoveDomain}
            >
              {moveLabel ?? t("domains.moveToDomain")}
            </Button>
          )}
          {onAddTags && (
            <Button
              size="xs"
              variant="light"
              color="gray"
              leftSection={<TagIcon size={14} />}
              onClick={onAddTags}
            >
              {t("tags.bulkAddButton")}
            </Button>
          )}
          {onRemoveTags && (
            <Button
              size="xs"
              variant="light"
              color="gray"
              leftSection={<TagIcon size={14} />}
              onClick={onRemoveTags}
            >
              {t("tags.bulkRemoveButton")}
            </Button>
          )}
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            leftSection={<CloseIcon size={14} />}
            onClick={onClear}
          >
            {t("selection.clear")}
          </Button>
        </Group>
      </Group>
    </Paper>
  );
}
