"use client";

import {
  ActionIcon,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Menu,
  Paper,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useState } from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  DotsIcon,
  EmptyIcon,
  PencilIcon,
  TrashIcon,
  VersionsIcon,
} from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { deleteDomain, fetchDomainTree } from "@/features/domains/api";
import {
  flattenDomainTree,
  type DomainTreeResponse,
} from "@/features/domains/types";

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

  const load = useCallback(async (signal?: AbortSignal) => {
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
  }, [open, t]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const flat = useMemo(
    () => flattenDomainTree(data?.domains ?? []),
    [data?.domains],
  );

  const uncatEntities = data?.uncategorized_entity_count ?? 0;
  const uncatChannels = data?.uncategorized_channel_count ?? 0;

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
        {(uncatEntities > 0 || uncatChannels > 0) && (
          <Paper withBorder p="sm" radius="md">
            <Group justify="space-between" wrap="wrap" gap="sm">
              <Group gap="sm">
                <EmptyIcon size={18} />
                <Stack gap={2}>
                  <Text size="sm" fw={600}>
                    {t("domains.inboxTitle")}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {t("domains.inboxSummary", {
                      entities: uncatEntities,
                      channels: uncatChannels,
                    })}
                  </Text>
                </Stack>
              </Group>
              <Group gap="xs">
                {uncatEntities > 0 && (
                  <Button
                    size="xs"
                    variant="light"
                    color="blue"
                    onClick={() => push("/console/entities?uncategorized=true")}
                  >
                    {t("domains.triageEntities", { count: uncatEntities })}
                  </Button>
                )}
                {uncatChannels > 0 && (
                  <Button
                    size="xs"
                    variant="light"
                    color="blue"
                    onClick={() => push("/console/channels?uncategorized=true")}
                  >
                    {t("domains.triageChannels", { count: uncatChannels })}
                  </Button>
                )}
              </Group>
            </Group>
          </Paper>
        )}

        {loading && !data ? (
          <Text size="sm" c="dimmed">
            {t("common.loading")}
          </Text>
        ) : flat.length === 0 ? (
          <Paper withBorder p="lg" radius="md">
            <Stack align="center" gap="xs">
              <VersionsIcon size={24} />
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
        ) : (
          <SimpleGrid cols={{ base: 1, md: 2, lg: 3 }} spacing="sm">
            {flat.map((item) => (
              <Card key={item.id} withBorder radius="md" p="sm">
                <Stack gap="xs">
                  <Group justify="space-between" wrap="nowrap" align="flex-start">
                    <Stack gap={2} style={{ minWidth: 0 }}>
                      <Group gap={6} wrap="nowrap">
                        <VersionsIcon size={15} />
                        <Anchor
                          href={`/console/domains/${item.id}`}
                          fw={600}
                          size="sm"
                          truncate="end"
                        >
                          {item.name}
                        </Anchor>
                      </Group>
                      {item.depth > 1 && (
                        <Text size="xs" c="dimmed" truncate="end">
                          {item.pathLabel}
                        </Text>
                      )}
                    </Stack>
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
                            onClick={() =>
                              push(`/console/domains/${item.id}/edit`)
                            }
                          >
                            {t("actions.edit")}
                          </Menu.Item>
                          <Menu.Item
                            color="red"
                            leftSection={<TrashIcon size={14} />}
                            onClick={() =>
                              setDeleteTarget({ id: item.id, name: item.name })
                            }
                          >
                            {t("actions.delete")}
                          </Menu.Item>
                        </Menu.Dropdown>
                      </Menu>
                    )}
                  </Group>
                  <Group gap="xs">
                    <Badge size="xs" variant="light" color="blue" tt="none">
                      {t("domains.entityCount", { count: item.entity_count })}
                    </Badge>
                    <Badge size="xs" variant="light" color="teal" tt="none">
                      {t("domains.channelCount", { count: item.channel_count })}
                    </Badge>
                  </Group>
                </Stack>
              </Card>
            ))}
          </SimpleGrid>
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
