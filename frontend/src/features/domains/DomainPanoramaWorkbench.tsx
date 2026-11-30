"use client";

import { Anchor, Breadcrumbs, Button, Menu, Stack, Text } from "@mantine/core";
import { useCan, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ChevronDownIcon, PencilIcon, PlusIcon } from "@/components/icons";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainPanorama } from "@/features/domains/api";
import { DomainRelationGraph } from "@/features/domains/DomainRelationGraph";
import type { DomainPanorama } from "@/features/domains/types";

export function DomainPanoramaWorkbench({ domainId }: { domainId: string }) {
  const t = useTranslate();
  const { push } = useConsoleNavigation();
  const { data: canEditDomain } = useCan({ resource: ModuleId.domains, action: ModuleAction.edit });
  const { data: canCreateEntity } = useCan({ resource: ModuleId.entities, action: ModuleAction.create });
  const { data: canCreateChannel } = useCan({ resource: ModuleId.channels, action: ModuleAction.create });

  const [panorama, setPanorama] = useState<DomainPanorama | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const res = await fetchDomainPanorama(domainId, { signal });
        if (!signal?.aborted) setPanorama(res);
      } catch (err) {
        if (!signal?.aborted) presentProblemNotification(t, err);
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [domainId, t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const canNewEntity = Boolean(canCreateEntity?.can);
  const canNewChannel = Boolean(canCreateChannel?.can);
  const canAddSubdomain = Boolean(canEditDomain?.can && panorama && panorama.path.length < 3);
  const canEdit = Boolean(canEditDomain?.can);

  const manageMenu =
    canNewEntity || canNewChannel || canAddSubdomain || canEdit ? (
      <Menu position="bottom-end">
        <Menu.Target>
          <Button variant="default" rightSection={<ChevronDownIcon size={14} />}>
            {t("domains.graph.manage")}
          </Button>
        </Menu.Target>
        <Menu.Dropdown>
          {canNewEntity ? (
            <Menu.Item leftSection={<PlusIcon size={14} />} onClick={() => push(`/console/entities/new?domain_id=${domainId}`)}>
              {t("domains.panorama.newEntity")}
            </Menu.Item>
          ) : null}
          {canNewChannel ? (
            <Menu.Item leftSection={<PlusIcon size={14} />} onClick={() => push(`/console/channels/new?domain_id=${domainId}`)}>
              {t("domains.panorama.newChannel")}
            </Menu.Item>
          ) : null}
          {canAddSubdomain ? (
            <Menu.Item leftSection={<PlusIcon size={14} />} onClick={() => push(`/console/domains/new?parent_id=${domainId}`)}>
              {t("domains.visual.createSubdomain")}
            </Menu.Item>
          ) : null}
          {canEdit ? (
            <Menu.Item leftSection={<PencilIcon size={14} />} onClick={() => push(`/console/domains/${domainId}/edit`)}>
              {t("actions.edit")}
            </Menu.Item>
          ) : null}
        </Menu.Dropdown>
      </Menu>
    ) : undefined;

  return (
    <PageChrome
      title={panorama?.domain.name ?? t("domains.title")}
      description={panorama?.domain.description ?? undefined}
      actions={manageMenu}
      fill
      status={loading && !panorama ? "loading" : undefined}
    >
      {panorama ? (
        <Stack gap="sm" flex={1} mih={0}>
          {panorama.path.length > 1 ? (
            <Breadcrumbs>
              {panorama.path.map((crumb, index) =>
                index === panorama.path.length - 1 ? (
                  <Text key={crumb.id} size="xs" c="dimmed">{crumb.name}</Text>
                ) : (
                  <Anchor key={crumb.id} component={ConsoleLink} href={`/console/domains/${crumb.id}`} size="xs">
                    {crumb.name}
                  </Anchor>
                ),
              )}
            </Breadcrumbs>
          ) : null}
          <DomainRelationGraph
            panorama={panorama}
            canCreateEntity={canNewEntity}
            onOpenDomain={(id) => push(`/console/domains/${id}`)}
            onOpenEntity={(id) => push(`/console/entities/${id}`)}
            onOpenChannel={(id) => push(`/console/channels/${id}`)}
            onCreateEntity={() => push(`/console/entities/new?domain_id=${domainId}`)}
          />
        </Stack>
      ) : null}
    </PageChrome>
  );
}
