"use client";

import {
  Anchor,
  Badge,
  Breadcrumbs,
  Button,
  Card,
  Divider,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Switch,
  Text,
  ThemeIcon,
} from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PencilIcon, PlusIcon, VersionsIcon } from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { familyTint, nodeTypeIcon } from "@/features/channels/nodeVisual";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainPanorama } from "@/features/domains/api";
import type {
  DomainPanorama,
  PanoramaChannel,
  PanoramaEntity,
} from "@/features/domains/types";

type Props = {
  domainId: string;
};

export function DomainPanoramaWorkbench({ domainId }: Props) {
  const t = useTranslate();
  const { push } = useConsoleNavigation();

  const { data: canEditDomain } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.edit,
  });
  const { data: canCreateEntity } = useCan({
    resource: ModuleId.entities,
    action: ModuleAction.create,
  });
  const { data: canCreateChannel } = useCan({
    resource: ModuleId.channels,
    action: ModuleAction.create,
  });

  const [includeSubdomains, setIncludeSubdomains] = useState(true);
  const [panorama, setPanorama] = useState<DomainPanorama | null>(null);
  const [loading, setLoading] = useState(true);

  const [hoveredEntityId, setHoveredEntityId] = useState<string | null>(null);
  const [hoveredChannelId, setHoveredChannelId] = useState<string | null>(null);
  const [pinnedEntityId, setPinnedEntityId] = useState<string | null>(null);
  const [pinnedChannelId, setPinnedChannelId] = useState<string | null>(null);

  const activeEntityId =
    hoveredEntityId ?? (hoveredChannelId ? null : pinnedEntityId);
  const activeChannelId =
    hoveredChannelId ?? (hoveredEntityId ? null : pinnedChannelId);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const res = await fetchDomainPanorama(domainId, {
          includeSubdomains,
          signal,
        });
        if (!signal?.aborted) setPanorama(res);
      } catch (err) {
        if (!signal?.aborted) {
          presentProblemNotification(t, err);
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [domainId, includeSubdomains, t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const { entityRolesByChannel, channelRolesByEntity } = useMemo(() => {
    const eByC = new Map<string, Map<string, Set<"write" | "read">>>();
    const cByE = new Map<string, Map<string, Set<"write" | "read">>>();
    for (const edge of panorama?.edges ?? []) {
      let cMap = eByC.get(edge.channel_id);
      if (!cMap) {
        cMap = new Map();
        eByC.set(edge.channel_id, cMap);
      }
      let cRoles = cMap.get(edge.entity_id);
      if (!cRoles) {
        cRoles = new Set();
        cMap.set(edge.entity_id, cRoles);
      }
      cRoles.add(edge.role);

      let eMap = cByE.get(edge.entity_id);
      if (!eMap) {
        eMap = new Map();
        cByE.set(edge.entity_id, eMap);
      }
      let eRoles = eMap.get(edge.channel_id);
      if (!eRoles) {
        eRoles = new Set();
        eMap.set(edge.channel_id, eRoles);
      }
      eRoles.add(edge.role);
    }
    return { entityRolesByChannel: eByC, channelRolesByEntity: cByE };
  }, [panorama?.edges]);

  const inDomainChannels = useMemo(
    () => (panorama?.channels ?? []).filter((c) => c.in_domain),
    [panorama?.channels],
  );
  const crossDomainChannels = useMemo(
    () => (panorama?.channels ?? []).filter((c) => !c.in_domain),
    [panorama?.channels],
  );

  const hasHighlight = activeEntityId !== null || activeChannelId !== null;

  function renderEntityCard(entity: PanoramaEntity) {
    const isSelected = activeEntityId === entity.id;
    const rolesForActiveChannel = activeChannelId
      ? entityRolesByChannel.get(activeChannelId)?.get(entity.id)
      : undefined;
    const highlighted = isSelected || Boolean(rolesForActiveChannel);
    const dimmed = hasHighlight && !highlighted;
    const linkedCount = channelRolesByEntity.get(entity.id)?.size ?? 0;

    return (
      <Card
        key={entity.id}
        withBorder
        radius="md"
        p="sm"
        style={{
          opacity: dimmed ? 0.38 : 1,
          transition: "opacity 120ms ease",
          cursor: "pointer",
        }}
        onMouseEnter={() => setHoveredEntityId(entity.id)}
        onMouseLeave={() => setHoveredEntityId(null)}
        onClick={() => {
          setPinnedChannelId(null);
          setPinnedEntityId((prev) => (prev === entity.id ? null : entity.id));
        }}
      >
        <Group justify="space-between" wrap="nowrap" align="flex-start">
          <Stack gap={2} style={{ minWidth: 0 }}>
            <Group gap="xs" wrap="nowrap">
              <Anchor
                href={`/console/entities/${entity.id}`}
                fw={600}
                size="sm"
                onClick={(e) => e.stopPropagation()}
              >
                {entity.name}
              </Anchor>
              <Text size="xs" c="dimmed" ff="monospace">
                {entity.table_name}
              </Text>
            </Group>
            {entity.description && (
              <Text size="xs" c="dimmed" lineClamp={1}>
                {entity.description}
              </Text>
            )}
          </Stack>
          <Group gap={6} wrap="nowrap">
            {rolesForActiveChannel?.has("write") && (
              <Badge size="xs" variant="light" color="teal" tt="none">
                {t("domains.panorama.writtenBy")}
              </Badge>
            )}
            {rolesForActiveChannel?.has("read") && (
              <Badge size="xs" variant="light" color="blue" tt="none">
                {t("domains.panorama.readBy")}
              </Badge>
            )}
            <StatusBadge
              tone={
                entity.status === "serving"
                  ? "success"
                  : entity.status === "deprecated"
                    ? "danger"
                    : "neutral"
              }
              labelKey={
                entity.status === "serving"
                  ? "entities.status.serving"
                  : entity.status === "deprecated"
                    ? "entities.status.deprecated"
                    : "entities.status.notServing"
              }
            />
            <Badge size="xs" variant="outline" color="gray" tt="none">
              {t("entities.attrsCount", { count: entity.attribute_count })}
            </Badge>
            {linkedCount > 0 && (
              <Badge size="xs" variant="light" color="gray" tt="none">
                {linkedCount}
              </Badge>
            )}
          </Group>
        </Group>
      </Card>
    );
  }

  function renderChannelCard(channel: PanoramaChannel) {
    const isSelected = activeChannelId === channel.id;
    const rolesForActiveEntity = activeEntityId
      ? channelRolesByEntity.get(activeEntityId)?.get(channel.id)
      : undefined;
    const highlighted = isSelected || Boolean(rolesForActiveEntity);
    const dimmed = hasHighlight && !highlighted;
    const effTrigger = channel.effective_trigger_type ?? "";
    const TriggerIcon = nodeTypeIcon(effTrigger, "trigger");

    return (
      <Card
        key={channel.id}
        withBorder
        radius="md"
        p="sm"
        style={{
          opacity: dimmed ? 0.38 : 1,
          transition: "opacity 120ms ease",
          cursor: "pointer",
        }}
        onMouseEnter={() => setHoveredChannelId(channel.id)}
        onMouseLeave={() => setHoveredChannelId(null)}
        onClick={() => {
          setPinnedEntityId(null);
          setPinnedChannelId((prev) =>
            prev === channel.id ? null : channel.id,
          );
        }}
      >
        <Group justify="space-between" wrap="nowrap" align="flex-start">
          <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
            <ThemeIcon
              size="md"
              radius="md"
              variant="light"
              color={effTrigger ? familyTint("trigger") : "gray"}
            >
              <TriggerIcon size={15} />
            </ThemeIcon>
            <Stack gap={2} style={{ minWidth: 0 }}>
              <Anchor
                href={`/console/channels/${channel.id}`}
                fw={600}
                size="sm"
                onClick={(e) => e.stopPropagation()}
              >
                {channel.name}
              </Anchor>
              {channel.description && (
                <Text size="xs" c="dimmed" lineClamp={1}>
                  {channel.description}
                </Text>
              )}
            </Stack>
          </Group>
          <Group gap={6} wrap="nowrap">
            {rolesForActiveEntity?.has("write") && (
              <Badge size="xs" variant="light" color="teal" tt="none">
                {t("domains.panorama.writesTarget")}
              </Badge>
            )}
            {rolesForActiveEntity?.has("read") && (
              <Badge size="xs" variant="light" color="blue" tt="none">
                {t("domains.panorama.readsTarget")}
              </Badge>
            )}
            <StatusBadge
              tone={channel.active ? "success" : "neutral"}
              labelKey={
                channel.active
                  ? "channels.status.active"
                  : "channels.status.inactive"
              }
            />
            {channel.persistently_failing && (
              <Badge size="xs" variant="light" color="red" tt="none">
                {t("channels.failingStreak", { count: channel.failure_streak })}
              </Badge>
            )}
          </Group>
        </Group>
      </Card>
    );
  }

  return (
    <PageChrome
      title={panorama?.domain.name ?? t("domains.title")}
      actions={
        <Group gap="xs">
          <Switch
            size="xs"
            label={t("domains.panorama.includeSubdomains")}
            checked={includeSubdomains}
            onChange={(e) => setIncludeSubdomains(e.currentTarget.checked)}
          />
          {canEditDomain?.can && (
            <Button
              size="xs"
              variant="default"
              leftSection={<PencilIcon size={14} />}
              onClick={() => push(`/console/domains/${domainId}/edit`)}
            >
              {t("actions.edit")}
            </Button>
          )}
        </Group>
      }
    >
      {loading && !panorama ? (
        <Text size="sm" c="dimmed">
          {t("common.loading")}
        </Text>
      ) : panorama ? (
        <Stack gap="md">
          {panorama.path.length > 1 && (
            <Breadcrumbs>
              {panorama.path.map((crumb) => (
                <Anchor
                  key={crumb.id}
                  href={`/console/domains/${crumb.id}`}
                  size="xs"
                >
                  {crumb.name}
                </Anchor>
              ))}
            </Breadcrumbs>
          )}
          {panorama.domain.description && (
            <Text size="sm" c="dimmed">
              {panorama.domain.description}
            </Text>
          )}
          {panorama.subdomains.length > 0 && (
            <Group gap="xs" wrap="wrap">
              <Text size="xs" c="dimmed">
                {t("domains.subdomains")}:
              </Text>
              {panorama.subdomains.map((sub) => (
                <Anchor key={sub.id} href={`/console/domains/${sub.id}`}>
                  <Badge
                    size="sm"
                    variant="light"
                    color="gray"
                    tt="none"
                    leftSection={<VersionsIcon size={12} />}
                  >
                    {sub.name}
                  </Badge>
                </Anchor>
              ))}
            </Group>
          )}

          <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md">
            <Paper withBorder p="sm" radius="md">
              <Stack gap="sm">
                <Group justify="space-between" wrap="nowrap">
                  <Group gap="xs">
                    <Text size="sm" fw={600}>
                      {t("domains.panorama.entitiesColumn")}
                    </Text>
                    <Badge size="xs" variant="light" color="blue">
                      {panorama.entities.length}
                    </Badge>
                  </Group>
                  {canCreateEntity?.can && (
                    <Button
                      size="xs"
                      variant="light"
                      leftSection={<PlusIcon size={13} />}
                      onClick={() =>
                        push(`/console/entities/new?domain_id=${domainId}`)
                      }
                    >
                      {t("domains.panorama.newEntity")}
                    </Button>
                  )}
                </Group>
                {panorama.entities.length === 0 ? (
                  <Text size="xs" c="dimmed" py="md" ta="center">
                    {t("domains.panorama.noEntities")}
                  </Text>
                ) : (
                  <Stack gap="xs">
                    {panorama.entities.map(renderEntityCard)}
                  </Stack>
                )}
              </Stack>
            </Paper>

            <Paper withBorder p="sm" radius="md">
              <Stack gap="sm">
                <Group justify="space-between" wrap="nowrap">
                  <Group gap="xs">
                    <Text size="sm" fw={600}>
                      {t("domains.panorama.channelsColumn")}
                    </Text>
                    <Badge size="xs" variant="light" color="teal">
                      {panorama.channels.length}
                    </Badge>
                  </Group>
                  {canCreateChannel?.can && (
                    <Button
                      size="xs"
                      variant="light"
                      leftSection={<PlusIcon size={13} />}
                      onClick={() =>
                        push(`/console/channels/new?domain_id=${domainId}`)
                      }
                    >
                      {t("domains.panorama.newChannel")}
                    </Button>
                  )}
                </Group>
                {panorama.channels.length === 0 ? (
                  <Text size="xs" c="dimmed" py="md" ta="center">
                    {t("domains.panorama.noChannels")}
                  </Text>
                ) : (
                  <Stack gap="xs">
                    {inDomainChannels.map(renderChannelCard)}
                    {crossDomainChannels.length > 0 && (
                      <>
                        <Divider
                          label={t("domains.panorama.crossDomainChannels")}
                          labelPosition="left"
                        />
                        {crossDomainChannels.map(renderChannelCard)}
                      </>
                    )}
                  </Stack>
                )}
              </Stack>
            </Paper>
          </SimpleGrid>
        </Stack>
      ) : null}
    </PageChrome>
  );
}
