"use client";

import { Badge, Group, Select, Table, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useState } from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { RowActions, type RowActionVerb } from "@/components/display/RowActions";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentIdentityProviderEnabled } from "@/components/display/statusTone";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { listIdentityProviders } from "@/features/identity-providers/api";
import type { IdentityProvider } from "@/features/identity-providers/types";
import {
  deleteOAuthClient,
  listOAuthClients,
} from "@/features/oauth-clients/api";
import type { OAuthClient } from "@/features/oauth-clients/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;

export function OAuthClientList() {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const showInstant = useShowInstant();
  const { data: canEdit } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.edit,
  });
  const { data: canDelete } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.delete,
  });

  const [providers, setProviders] = useState<IdentityProvider[]>([]);
  const [providerFilter, setProviderFilter] = useState<string>("all");
  const [enabledFilter, setEnabledFilter] = useState<string>("all");
  const [deleting, setDeleting] = useState(false);
  const deleteConfirm = useConfirmAction<OAuthClient>();

  useEffect(() => {
    let active = true;
    listIdentityProviders({ limit: 200, offset: 0 })
      .then((res) => {
        if (active) setProviders(res.items);
      })
      .catch((err) => {
        if (active) presentProblemNotification(t, err);
      });
    return () => {
      active = false;
    };
  }, [t]);

  const query = useListQuery();
  const enabledParam =
    enabledFilter === "enabled"
      ? true
      : enabledFilter === "disabled"
        ? false
        : undefined;

  const fetchPage = useCallback(
    (page: PageQuery) =>
      listOAuthClients({
        ...page,
        q: query.search || undefined,
        provider_id: providerFilter !== "all" ? providerFilter : undefined,
        enabled: enabledParam,
      }),
    [query.search, providerFilter, enabledParam],
  );

  const list = useConsolePagedList({
    pageSize: PAGE_SIZE,
    fetch: fetchPage,
    resetDeps: [query.search, providerFilter, enabledFilter],
    filtered:
      query.isFiltered || providerFilter !== "all" || enabledFilter !== "all",
    page: query.page,
    onPageChange: query.setPage,
  });

  const showActions = Boolean(canEdit?.can || canDelete?.can);

  async function handleConfirmDelete() {
    const target = deleteConfirm.pending;
    if (!target || deleting) return;
    setDeleting(true);
    try {
      await deleteOAuthClient(target.id);
      open?.({ type: "success", message: t("oauthClients.deleted") });
      deleteConfirm.close();
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setDeleting(false);
    }
  }

  const createAction = (
    <CreateListAction
      resource={ModuleId.oauthClients}
      href="/console/oauth-clients/new"
    >
      {t("oauthClients.create")}
    </CreateListAction>
  );

  return (
    <PageChrome
      title={t("oauthClients.title")}
      description={t("oauthClients.description")}
      actions={createAction}
      toolbar={
        <ListToolbar
          query={query}
          searchPlaceholder={t("oauthClients.search")}
          extra={
            <Group gap="xs">
              <Select
                aria-label={t("oauthClients.fields.provider")}
                value={providerFilter}
                onChange={(val) => {
                  setProviderFilter(val ?? "all");
                  query.setPage(1);
                }}
                data={[
                  {
                    value: "all",
                    label: t("oauthClients.filters.allProviders"),
                  },
                  ...providers.map((p) => ({
                    value: p.id,
                    label: p.display_name,
                  })),
                ]}
                w={200}
              />
              <Select
                aria-label={t("oauthClients.fields.status")}
                value={enabledFilter}
                onChange={(val) => {
                  setEnabledFilter(val ?? "all");
                  query.setPage(1);
                }}
                data={[
                  { value: "all", label: t("oauthClients.filters.all") },
                  {
                    value: "enabled",
                    label: t("oauthClients.filters.enabled"),
                  },
                  {
                    value: "disabled",
                    label: t("oauthClients.filters.disabled"),
                  },
                ]}
                w={140}
              />
            </Group>
          }
        />
      }
    >
      <ListTable
        list={list}
        columnCount={showActions ? 7 : 6}
        emptyMessage={t("oauthClients.empty")}
        emptyAction={createAction}
        noMatchMessage={t("oauthClients.noMatch")}
        onClearFilters={() => {
          setProviderFilter("all");
          setEnabledFilter("all");
          query.clear();
        }}
        head={
          <Table.Tr>
            <Table.Th>{t("oauthClients.fields.name")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.provider")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.surfaces")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.authMethod")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.lastUsed")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.status")}</Table.Th>
            {showActions ? (
              <Table.Th>{t("oauthClients.fields.actions")}</Table.Th>
            ) : null}
          </Table.Tr>
        }
      >
        {list.items.map((item) => {
          const verbs: RowActionVerb[] = [];
          if (canEdit?.can) {
            verbs.push({
              key: "edit",
              label: t("actions.edit"),
              safety: "immediate",
              onClick: () => nav.push(`/console/oauth-clients/${item.id}/edit`),
            });
          }
          if (canDelete?.can) {
            verbs.push({
              key: "delete",
              label: t("actions.delete"),
              color: "red",
              safety: "immediate",
              onClick: () => deleteConfirm.open(item),
            });
          }
          return (
            <Table.Tr key={item.id}>
              <Table.Td>
                <RecordReference
                  name={item.name}
                  recordKey={item.client_id}
                  href={`/console/oauth-clients/${item.id}`}
                />
              </Table.Td>
              <Table.Td>
                <ConsoleLink
                  href={`/console/identity-providers/${item.provider_id}`}
                >
                  {item.provider_name || item.provider_id}
                </ConsoleLink>
              </Table.Td>
              <Table.Td>
                <Group gap={4}>
                  {item.allowed_surfaces.map((surface) => (
                    <Badge key={surface} variant="light" size="sm">
                      {t(`oauthClients.surfaces.${surface}`, surface)}
                    </Badge>
                  ))}
                </Group>
              </Table.Td>
              <Table.Td>
                <Text size="sm">
                  {t(
                    `oauthClients.authMethods.${item.token_endpoint_auth_method}`,
                    item.token_endpoint_auth_method,
                  )}
                </Text>
              </Table.Td>
              <Table.Td>{showInstant(item.last_used_at)}</Table.Td>
              <Table.Td>
                <StatusBadge {...presentIdentityProviderEnabled(item.enabled)} />
              </Table.Td>
              {showActions ? (
                <Table.Td>
                  <RowActions recordName={item.name} verbs={verbs} />
                </Table.Td>
              ) : null}
            </Table.Tr>
          );
        })}
      </ListTable>

      <ConfirmActionModal
        opened={deleteConfirm.opened}
        onClose={deleteConfirm.close}
        title={t("oauthClients.deleteConfirmTitle")}
        body={
          deleteConfirm.pending
            ? t("oauthClients.deleteConfirmBody", {
                name: deleteConfirm.pending.name,
              })
            : null
        }
        confirmLabel={t("actions.delete")}
        confirmColor="red"
        loading={deleting}
        onConfirm={() => void handleConfirmDelete()}
      />
    </PageChrome>
  );
}
