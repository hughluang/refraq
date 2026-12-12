"use client";

import { Badge, Group, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { EntityStatusBadge } from "@/features/entities/definitions/EntityStatusBadge";
import { isPublishing } from "@/features/entities/definitions/publishStatus";
import type { BusinessEntity } from "@/features/entities/definitions/types";

type Props = {
  entity: BusinessEntity;
};

function lifecycleSignals(entity: BusinessEntity) {
  const current = entity.current_version;
  const publishing = isPublishing(entity);
  const hasDraft =
    current?.publish_status === "unpublished" && entity.ever_published;
  return { current, publishing, hasDraft };
}

export function EntityLifecycleStatus({ entity }: Props) {
  const t = useTranslate();
  const { publishing } = lifecycleSignals(entity);

  return (
    <Group gap={6} wrap="nowrap">
      <EntityStatusBadge entity={entity} />
      {publishing && (
        <Badge size="xs" variant="light" color="cyan" tt="none">
          {t("entities.lifecycle.publishing")}
        </Badge>
      )}
    </Group>
  );
}

export function EntityLifecycleVersion({ entity }: Props) {
  const t = useTranslate();
  const { current, publishing, hasDraft } = lifecycleSignals(entity);

  if (!current) {
    return (
      <Text size="xs" c="dimmed">
        —
      </Text>
    );
  }

  return (
    <Group gap={6} wrap="nowrap">
      <Text size="xs" c="dimmed" ff="monospace">
        v{current.version}
      </Text>
      {hasDraft && !publishing && (
        <Badge size="xs" variant="outline" color="gray" tt="none">
          {t("entities.lifecycle.draftAhead", { version: current.version })}
        </Badge>
      )}
    </Group>
  );
}

export function EntityLifecycleCell({ entity }: Props) {
  return (
    <Group gap={6} wrap="nowrap">
      <EntityLifecycleStatus entity={entity} />
      <EntityLifecycleVersion entity={entity} />
    </Group>
  );
}
