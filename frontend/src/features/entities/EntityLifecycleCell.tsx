"use client";

import { Badge, Group, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { EntityStatusBadge } from "@/features/entities/EntityStatusBadge";
import { isPublishing } from "@/features/entities/publishStatus";
import type { BusinessEntity } from "@/features/entities/types";

type Props = {
  entity: BusinessEntity;
};

export function EntityLifecycleCell({ entity }: Props) {
  const t = useTranslate();
  const current = entity.current_version;
  const publishing = isPublishing(entity);
  const hasDraft =
    current?.publish_status === "unpublished" && entity.ever_published;

  return (
    <Group gap={6} wrap="nowrap">
      <EntityStatusBadge entity={entity} />
      {current && (
        <Text size="xs" c="dimmed" ff="monospace">
          v{current.version}
        </Text>
      )}
      {publishing && (
        <Badge size="xs" variant="light" color="cyan" tt="none">
          {t("entities.lifecycle.publishing")}
        </Badge>
      )}
      {hasDraft && !publishing && (
        <Badge size="xs" variant="outline" color="gray" tt="none">
          {t("entities.lifecycle.draftAhead", { version: current.version })}
        </Badge>
      )}
    </Group>
  );
}
