"use client";

import { Badge, Group, Table, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useState } from "react";

import { CreateListAction } from "@/components/access/CreateListAction";
import { ListTable } from "@/components/display/ListTable";
import { ListToolbar } from "@/components/display/ListToolbar";
import { RecordReference } from "@/components/display/RecordReference";
import { RowActions, type RowActionVerb } from "@/components/display/RowActions";
import { StatusBadge } from "@/components/display/StatusBadge";
import { presentOAuthClientEnabled } from "@/components/display/statusTone";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { listIdentityProviders } from "@/features/identity/identity-providers/api";
import type { IdentityProvider } from "@/features/identity/identity-providers/types";
import {
  deleteOAuthClient,
  listOAuthClients,
  patchOAuthClient,
  rotateOAuthClientSecret,
} from "@/features/identity/oauth-clients/api";
import { OneTimeCredentialModal } from "@/features/identity/oauth-clients/CopyableValue";
import type { OAuthClient } from "@/features/identity/oauth-clients/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;
const GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange";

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
  const [mutating, setMutating] = useState(false);
  const [revealed, setRevealed] = useState<{
    clientId: string;
    secret: string;
  } | null>(null);
  const deleteConfirm = useConfirmAction<OAuthClient>();
  const rotateConfirm = useConfirmAction<OAuthClient>();
  const disableConfirm = useConfirmAction<OAuthClient>();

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

  const query = useListQuery({
    filters: [
      { key: "provider", type: "select", defaultValue: "" },
      { key: "status", type: "select", defaultValue: "" },
    ],
  });
  const providerFilter = query.select("provider");
  const statusFilter = query.select("status");
  const enabledParam =
    statusFilter === "enabled"
      ? true
      : statusFilter === "disabled"
        ? false
        : undefined;

  const fetchPage = useCallback(
    (page: PageQuery) =>
      listOAuthClients({
        ...page,
        q: query.search || undefined,
        provider_id: providerFilter || undefined,
        enabled: enabledParam,
      }),
    [query.search, providerFilter, enabledParam],
  );

  const list = useConsolePagedList({
    pageSize: PAGE_SIZE,
    fetch: fetchPage,
    resetDeps: [query.search, providerFilter, statusFilter],
    filtered: query.isFiltered,
    page: query.page,
    onPageChange: query.setPage,
  });

  const showActions = Boolean(canEdit?.can || canDelete?.can);

  async function handleEnable(item: OAuthClient) {
    try {
      await patchOAuthClient(item.id, { enabled: true });
      open?.({ type: "success", message: t("oauthClients.enabledNotice") });
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    }
  }

  async function handleConfirmDisable() {
    const target = disableConfirm.pending;
    if (!target || mutating) return;
    setMutating(true);
    try {
      await patchOAuthClient(target.id, { enabled: false });
      open?.({ type: "success", message: t("oauthClients.disabledNotice") });
      disableConfirm.close();
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmRotate() {
    const target = rotateConfirm.pending;
    if (!target || mutating) return;
    setMutating(true);
    try {
      const res = await rotateOAuthClientSecret(target.id);
      rotateConfirm.close();
      setRevealed({
        clientId: res.oauth_client.client_id,
        secret: res.client_secret,
      });
      open?.({ type: "success", message: t("oauthClients.secretRotated") });
      await list.reload();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmDelete() {
    const target = deleteConfirm.pending;
    if (!target || mutating) return;
    setMutating(true);
    try {
      await deleteOAuthClient(target.id);
      open?.({ type: "success", message: t("oauthClients.deleted") });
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
          filters={[
            {
              key: "provider",
              label: t("oauthClients.fields.provider"),
              options: providers.map((p) => ({
                value: p.id,
                label: p.display_name,
              })),
            },
            {
              key: "status",
              label: t("oauthClients.fields.status"),
              options: [
                {
                  value: "enabled",
                  label: t("oauthClients.filters.enabled"),
                },
                {
                  value: "disabled",
                  label: t("oauthClients.filters.disabled"),
                },
              ],
            },
          ]}
        />
      }
    >
      <ListTable
        list={list}
        columnCount={showActions ? 7 : 6}
        emptyMessage={t("oauthClients.empty")}
        emptyAction={createAction}
        noMatchMessage={t("oauthClients.noMatch")}
        onClearFilters={query.clear}
        head={
          <Table.Tr>
            <Table.Th>{t("oauthClients.fields.name")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.provider")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.surfaces")}</Table.Th>
            <Table.Th>{t("oauthClients.fields.authAndGrants")}</Table.Th>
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
            if (item.token_endpoint_auth_method !== "private_key_jwt") {
              verbs.push({
                key: "rotate",
                label: t("oauthClients.rotateSecret"),
                safety: "confirm",
                onClick: () => rotateConfirm.open(item),
              });
            }
            verbs.push({
              key: "toggle",
              label: item.enabled
                ? t("oauthClients.disable")
                : t("oauthClients.enable"),
              safety: item.enabled ? "confirm" : "immediate",
              onClick: () => {
                if (item.enabled) {
                  disableConfirm.open(item);
                } else {
                  void handleEnable(item);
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
                <Group gap={4} wrap="wrap">
                  {item.allowed_surfaces.map((surface) => (
                    <Badge key={surface} variant="light" size="sm">
                      {t(`oauthClients.surfaces.${surface}.short`, surface)}
                    </Badge>
                  ))}
                  <Text size="xs" c="dimmed">
                    {t("oauthClients.scopeCount", {
                      count: item.allowed_scopes.length,
                    })}
                  </Text>
                </Group>
              </Table.Td>
              <Table.Td>
                <Group gap={4} wrap="wrap">
                  <Badge variant="outline" color="gray" size="sm">
                    {item.token_endpoint_auth_method === "private_key_jwt"
                      ? t("oauthClients.authBadges.jwks")
                      : t("oauthClients.authBadges.secret")}
                  </Badge>
                  {item.allowed_grant_types.map((grant) => (
                    <Badge key={grant} variant="light" color="blue" size="sm">
                      {grant === GRANT_TOKEN_EXCHANGE
                        ? t("oauthClients.grantBadges.tokenExchange")
                        : t("oauthClients.grantBadges.idJag")}
                    </Badge>
                  ))}
                </Group>
              </Table.Td>
              <Table.Td>{showInstant(item.last_used_at)}</Table.Td>
              <Table.Td>
                <StatusBadge {...presentOAuthClientEnabled(item.enabled)} />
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

      <OneTimeCredentialModal
        opened={revealed !== null}
        title={t("oauthClients.secretOnceTitle")}
        warning={t("oauthClients.secretOnceWarning")}
        hint={t("oauthClients.secretOnceHint")}
        fields={
          revealed
            ? [
                {
                  label: t("oauthClients.fields.clientId"),
                  value: revealed.clientId,
                },
                {
                  label: t("oauthClients.fields.clientSecret"),
                  value: revealed.secret,
                  isSecret: true,
                },
              ]
            : []
        }
        doneLabel={t("actions.done")}
        onClose={() => setRevealed(null)}
      />

      <ConfirmActionModal
        opened={rotateConfirm.opened}
        onClose={rotateConfirm.close}
        title={t("oauthClients.rotateConfirmTitle")}
        body={
          rotateConfirm.pending
            ? t("oauthClients.rotateConfirmBody", {
                name: rotateConfirm.pending.name,
              })
            : null
        }
        confirmLabel={t("oauthClients.rotateSecret")}
        confirmColor="orange"
        loading={mutating}
        onConfirm={() => void handleConfirmRotate()}
      />

      <ConfirmActionModal
        opened={disableConfirm.opened}
        onClose={disableConfirm.close}
        title={t("oauthClients.disableConfirmTitle")}
        body={
          disableConfirm.pending
            ? t("oauthClients.disableConfirmBody", {
                name: disableConfirm.pending.name,
              })
            : null
        }
        confirmLabel={t("oauthClients.disable")}
        confirmColor="orange"
        loading={mutating}
        onConfirm={() => void handleConfirmDisable()}
      />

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
        loading={mutating}
        onConfirm={() => void handleConfirmDelete()}
      />
    </PageChrome>
  );
}
