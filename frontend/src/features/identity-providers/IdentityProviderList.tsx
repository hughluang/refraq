"use client";

import { Badge, Group, Select, Table, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useState } from "react";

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
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  deleteIdentityProvider,
  listIdentityProviders,
  testIdentityProvider,
} from "@/features/identity-providers/api";
import type { IdentityProvider } from "@/features/identity-providers/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;

export function IdentityProviderList() {
  const t = useTranslate();
  const { open } = useNotification();
  const { data: canEdit } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.edit,
  });
  const { data: canDelete } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.delete,
  });

  const [enabledFilter, setEnabledFilter] = useState<string>("all");
  const nav = useConsoleNavigation();
  const [deleting, setDeleting] = useState(false);
  const deleteConfirm = useConfirmAction<IdentityProvider>();

  const query = useListQuery();
  const enabledParam =
    enabledFilter === "enabled"
      ? true
      : enabledFilter === "disabled"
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
    resetDeps: [query.search, enabledFilter],
    filtered: query.isFiltered || enabledFilter !== "all",
    page: query.page,
    onPageChange: query.setPage,
  });

  const showActions = Boolean(canEdit?.can || canDelete?.can);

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

  async function handleConfirmDelete() {
    const target = deleteConfirm.pending;
    if (!target || deleting) return;
    setDeleting(true);
    try {
      await deleteIdentityProvider(target.id);
      open?.({ type: "success", message: t("identityProviders.deleted") });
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
          extra={
            <Select
              aria-label={t("identityProviders.fields.status")}
              value={enabledFilter}
              onChange={(val) => {
                setEnabledFilter(val ?? "all");
                query.setPage(1);
              }}
              data={[
                { value: "all", label: t("identityProviders.filters.all") },
                {
                  value: "enabled",
                  label: t("identityProviders.filters.enabled"),
                },
                {
                  value: "disabled",
                  label: t("identityProviders.filters.disabled"),
                },
              ]}
              w={150}
            />
          }
        />
      }
    >
      <ListTable
        list={list}
        columnCount={showActions ? 6 : 5}
        emptyMessage={t("identityProviders.empty")}
        emptyAction={createAction}
        noMatchMessage={t("identityProviders.noMatch")}
        onClearFilters={() => {
          setEnabledFilter("all");
          query.clear();
        }}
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
              onClick: () => nav.push(`/console/identity-providers/${row.id}/edit`),
            });
            verbs.push({
              key: "test",
              label: t("identityProviders.test"),
              safety: "immediate",
              onClick: () => void handleTest(row),
            });
          }
          if (canDelete?.can) {
            verbs.push({
              key: "delete",
              label: t("actions.delete"),
              color: "red",
              safety: "immediate",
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
                  {row.admission_mode !== "manual" ? (
                    <Badge variant="light" color="teal" size="sm">
                      {t("identityProviders.capabilities.autoProvision")}
                    </Badge>
                  ) : null}
                  {row.active_scim_token_count > 0 ? (
                    <Badge variant="light" color="grape" size="sm">
                      {t("identityProviders.capabilities.scim")}
                    </Badge>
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
              <Table.Td>{row.oauth_client_count}</Table.Td>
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

      <ConfirmActionModal
        opened={deleteConfirm.opened}
        onClose={deleteConfirm.close}
        title={t("identityProviders.deleteConfirmTitle")}
        body={
          deleteConfirm.pending
            ? t("identityProviders.deleteConfirmBody", {
                name: deleteConfirm.pending.display_name,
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
