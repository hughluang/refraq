"use client";

import { Badge, Group, Table, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useState } from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { RowActions, type RowActionVerb } from "@/components/display/RowActions";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentIdentityProviderEnabled } from "@/components/display/statusTone";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  deleteIdentityProvider,
  listIdentityProviders,
  patchIdentityProvider,
  testIdentityProvider,
} from "@/features/identity/identity-providers/api";
import { ProviderCascadeModal } from "@/features/identity/identity-providers/ProviderCascadeModal";
import type { IdentityProvider } from "@/features/identity/identity-providers/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;

export function IdentityProviderList() {
  const t = useTranslate();
  const { open } = useNotification();
  const nav = useConsoleNavigation();
  const { data: canEdit } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.edit,
  });
  const { data: canDelete } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.delete,
  });
  const { data: canCreateClient } = useCan({
    resource: ModuleId.oauthClients,
    action: ModuleAction.create,
  });

  const [mutating, setMutating] = useState(false);
  const deleteConfirm = useConfirmAction<IdentityProvider>();
  const disableConfirm = useConfirmAction<IdentityProvider>();

  const query = useListQuery({
    filters: [{ key: "status", type: "select", defaultValue: "" }],
  });
  const statusFilter = query.select("status");
  const enabledParam =
    statusFilter === "enabled"
      ? true
      : statusFilter === "disabled"
        ? false
        : undefined;

  const fetchPage = useCallback(
    (page: PageQuery) =>
      listIdentityProviders({
        ...page,
        q: query.search || undefined,
        enabled: enabledParam,
      }),
    [query.search, enabledParam],
  );

  const list = useConsolePagedList({
    pageSize: PAGE_SIZE,
    fetch: fetchPage,
    resetDeps: [query.search, statusFilter],
    filtered: query.isFiltered,
    page: query.page,
    onPageChange: query.setPage,
  });

  const showActions = Boolean(
    canEdit?.can || canDelete?.can || canCreateClient?.can,
  );

  async function handleTest(provider: IdentityProvider) {
    try {
      const res = await testIdentityProvider(provider.id);
      open?.({
        type: "success",
        message: `${t("identityProviders.testOk")}: ${res.issuer}`,
      });
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    }
  }

  async function handleEnable(provider: IdentityProvider) {
    try {
      await patchIdentityProvider(provider.id, { enabled: true });
      open?.({ type: "success", message: t("identityProviders.enabledNotice") });
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    }
  }

  async function handleConfirmDisable(disableBoundUsers: boolean) {
    const target = disableConfirm.pending;
    if (!target || mutating) return;
    setMutating(true);
    try {
      await patchIdentityProvider(
        target.id,
        { enabled: false },
        { disableBoundUsers },
      );
      open?.({ type: "success", message: t("identityProviders.disabledNotice") });
      disableConfirm.close();
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmDelete(disableBoundUsers: boolean) {
    const target = deleteConfirm.pending;
    if (!target || mutating) return;
    setMutating(true);
    try {
      await deleteIdentityProvider(target.id, { disableBoundUsers });
      open?.({ type: "success", message: t("identityProviders.deleted") });
      deleteConfirm.close();
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  const createAction = (
    <CreateListAction
      resource={ModuleId.identityProviders}
      href="/console/identity-providers/new"
    >
      {t("identityProviders.create")}
    </CreateListAction>
  );

  return (
    <PageChrome
      title={t("identityProviders.title")}
      description={t("identityProviders.description")}
      actions={createAction}
      toolbar={
        <ListToolbar
          query={query}
          searchPlaceholder={t("identityProviders.search")}
          filters={[
            {
              key: "status",
              label: t("identityProviders.fields.status"),
              options: [
                {
                  value: "enabled",
                  label: t("identityProviders.filters.enabled"),
                },
                {
                  value: "disabled",
                  label: t("identityProviders.filters.disabled"),
                },
              ],
            },
          ]}
        />
      }
    >
      <ListTable
        list={list}
        columnCount={showActions ? 6 : 5}
        emptyMessage={t("identityProviders.empty")}
        emptyAction={createAction}
        noMatchMessage={t("identityProviders.noMatch")}
        onClearFilters={query.clear}
        head={
          <Table.Tr>
            <Table.Th>{t("identityProviders.fields.displayName")}</Table.Th>
            <Table.Th>{t("identityProviders.fields.capabilities")}</Table.Th>
            <Table.Th>{t("identityProviders.fields.boundUsers")}</Table.Th>
            <Table.Th>{t("identityProviders.fields.oauthClients")}</Table.Th>
            <Table.Th>{t("identityProviders.fields.status")}</Table.Th>
            {showActions ? (
              <Table.Th>{t("identityProviders.fields.actions")}</Table.Th>
            ) : null}
          </Table.Tr>
        }
      >
        {list.items.map((row) => {
          const verbs: RowActionVerb[] = [];
          if (canEdit?.can) {
            verbs.push({
              key: "edit",
              label: t("actions.edit"),
              safety: "immediate",
              onClick: () =>
                nav.push(`/console/identity-providers/${row.id}/edit`),
            });
            verbs.push({
              key: "test",
              label: t("identityProviders.test"),
              safety: "immediate",
              onClick: () => void handleTest(row),
            });
            verbs.push({
              key: "scim",
              label: t("identityProviders.tabs.scim"),
              safety: "immediate",
              onClick: () =>
                nav.push(`/console/identity-providers/${row.id}?tab=scim`),
            });
          }
          if (canCreateClient?.can) {
            verbs.push({
              key: "newClient",
              label: t("identityProviders.createAssociatedClient"),
              safety: "immediate",
              onClick: () =>
                nav.push(
                  `/console/oauth-clients/new?provider_id=${encodeURIComponent(row.id)}`,
                ),
            });
          }
          if (canEdit?.can) {
            verbs.push({
              key: "toggle",
              label: row.enabled
                ? t("identityProviders.disable")
                : t("identityProviders.enable"),
              safety: row.enabled ? "confirm" : "immediate",
              onClick: () => {
                if (row.enabled) {
                  disableConfirm.open(row);
                } else {
                  void handleEnable(row);
                }
              },
            });
          }
          if (canDelete?.can) {
            verbs.push({
              key: "delete",
              label: t("actions.delete"),
              color: "red",
              safety: "confirm",
              disabledReason:
                row.oauth_client_count > 0
                  ? t("identityProviders.deleteInUseHint", {
                      count: row.oauth_client_count,
                    })
                  : undefined,
              onClick: () => deleteConfirm.open(row),
            });
          }
          return (
            <Table.Tr key={row.id}>
              <Table.Td>
                <RecordReference
                  name={row.display_name}
                  recordKey={row.issuer}
                  href={`/console/identity-providers/${row.id}`}
                />
              </Table.Td>
              <Table.Td>
                <Group gap={6}>
                  {row.console_sso_enabled ? (
                    <Badge variant="light" color="blue" size="sm">
                      {t("identityProviders.capabilities.sso")}
                    </Badge>
                  ) : null}
                  {row.admission_mode === "auto_all" ? (
                    <Badge variant="light" color="teal" size="sm">
                      {t("identityProviders.capabilities.autoAll")}
                    </Badge>
                  ) : null}
                  {row.admission_mode === "auto_groups" ? (
                    <Badge variant="light" color="teal" size="sm">
                      {t("identityProviders.capabilities.autoGroups")}
                    </Badge>
                  ) : null}
                  {row.active_scim_token_count > 0 ? (
                    <ConsoleLink
                      href={`/console/identity-providers/${row.id}?tab=scim`}
                    >
                      <Badge
                        variant="light"
                        color="grape"
                        size="sm"
                        style={{ cursor: "pointer" }}
                      >
                        {t("identityProviders.capabilities.scimCount", {
                          count: row.active_scim_token_count,
                        })}
                      </Badge>
                    </ConsoleLink>
                  ) : null}
                  {!row.console_sso_enabled &&
                  row.admission_mode === "manual" &&
                  row.active_scim_token_count === 0 ? (
                    <Text size="xs" c="dimmed">
                      {t("identityProviders.capabilities.trustOnly")}
                    </Text>
                  ) : null}
                </Group>
              </Table.Td>
              <Table.Td>{row.bound_user_count}</Table.Td>
              <Table.Td>
                {row.oauth_client_count > 0 ? (
                  <ConsoleLink
                    href={`/console/identity-providers/${row.id}?tab=clients`}
                  >
                    {row.oauth_client_count}
                  </ConsoleLink>
                ) : (
                  <Text size="sm" c="dimmed">
                    0
                  </Text>
                )}
              </Table.Td>
              <Table.Td>
                <StatusBadge {...presentIdentityProviderEnabled(row.enabled)} />
              </Table.Td>
              {showActions ? (
                <Table.Td>
                  <RowActions recordName={row.display_name} verbs={verbs} />
                </Table.Td>
              ) : null}
            </Table.Tr>
          );
        })}
      </ListTable>

      <ProviderCascadeModal
        mode="disable"
        provider={disableConfirm.pending}
        opened={disableConfirm.opened}
        loading={mutating}
        onClose={disableConfirm.close}
        onConfirm={(disableBoundUsers) =>
          void handleConfirmDisable(disableBoundUsers)
        }
      />

      <ProviderCascadeModal
        mode="delete"
        provider={deleteConfirm.pending}
        opened={deleteConfirm.opened}
        loading={mutating}
        onClose={deleteConfirm.close}
        onConfirm={(disableBoundUsers) =>
          void handleConfirmDelete(disableBoundUsers)
        }
      />
    </PageChrome>
  );
}
