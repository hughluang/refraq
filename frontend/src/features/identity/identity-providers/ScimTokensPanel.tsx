"use client";

import {
  Button,
  Code,
  Group,
  Paper,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
} from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useState } from "react";

import { DisplayField } from "@/components/display/DisplayField";
import { ListTable } from "@/components/display/ListTable";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  createScimToken,
  listScimTokens,
  revokeScimToken,
} from "@/features/identity/identity-providers/api";
import type {
  IdentityProvider,
  ScimToken,
} from "@/features/identity/identity-providers/types";
import {
  CopyableValue,
  OneTimeCredentialModal,
} from "@/features/identity/oauth-clients/CopyableValue";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { usePagedList } from "@/hooks/usePagedList";

const PAGE_SIZE = 20;

export function ScimTokensPanel({
  provider,
  onEditMatchRule,
  onTokensChanged,
}: {
  provider: IdentityProvider;
  onEditMatchRule?: () => void;
  onTokensChanged?: () => void;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const showInstant = useShowInstant();
  const { data: canWrite } = useCan({
    resource: ModuleId.identityProviders,
    action: ModuleAction.edit,
  });
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [revoking, setRevoking] = useState(false);
  const revokeConfirm = useConfirmAction<ScimToken>();

  const fetchTokens = useCallback(
    async ({ limit, offset }: { limit: number; offset: number }) => {
      const res = await listScimTokens(provider.id);
      return {
        items: res.items.slice(offset, offset + limit),
        total: res.items.length,
        limit,
        offset,
      };
    },
    [provider.id],
  );

  const list = usePagedList<ScimToken>({
    pageSize: PAGE_SIZE,
    fetch: fetchTokens,
    resetDeps: [provider.id],
  });

  async function handleCreate() {
    if (!name.trim() || creating) return;
    setCreating(true);
    try {
      const res = await createScimToken(provider.id, name.trim());
      setRevealedToken(res.token);
      setName("");
      await list.reload();
      onTokensChanged?.();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setCreating(false);
    }
  }

  async function handleConfirmRevoke() {
    const target = revokeConfirm.pending;
    if (!target) return;
    setRevoking(true);
    try {
      await revokeScimToken(provider.id, target.id);
      open?.({ type: "success", message: t("identityProviders.scim.revoked") });
      revokeConfirm.close();
      await list.reload();
      onTokensChanged?.();
    } catch (err: unknown) {
      presentProblemNotification(t, err);
    } finally {
      setRevoking(false);
    }
  }

  const scimEndpoint =
    typeof window !== "undefined"
      ? `${window.location.origin}/api/scim/v2`
      : "/api/scim/v2";

  const editable = Boolean(canWrite?.can);
  const subjectMatchLabel =
    provider.scim_subject_source === "external_id"
      ? t("identityProviders.scimSubjectSources.externalId")
      : t("identityProviders.scimSubjectSources.userName");

  return (
    <Stack gap="lg">
      <Paper withBorder p="md">
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
          <Stack gap="xs">
            <CopyableValue
              label={t("identityProviders.scim.endpoint")}
              value={scimEndpoint}
            />
            <Text size="xs" c="dimmed">
              {t("identityProviders.scim.endpointHint")}
            </Text>
          </Stack>
          <DisplayField
            label={t("identityProviders.fields.scimSubjectSource")}
            helper={t("identityProviders.fields.scimSubjectSourceHint")}
            value={
              <Group gap="xs" align="center" wrap="wrap">
                <Text size="sm">{subjectMatchLabel}</Text>
                {onEditMatchRule ? (
                  <Button
                    type="button"
                    size="xs"
                    variant="subtle"
                    onClick={onEditMatchRule}
                  >
                    {t("identityProviders.scim.changeMatchRule")}
                  </Button>
                ) : null}
              </Group>
            }
          />
        </SimpleGrid>
      </Paper>

      <Stack gap="sm">
        <SectionHeader
          order={4}
          title={t("identityProviders.scim.tokensHeading")}
        />

        {editable ? (
          <Group align="flex-end" wrap="wrap">
            <TextInput
              style={{ flex: "1 1 16rem" }}
              label={t("identityProviders.scim.tokenName")}
              placeholder="Okta SCIM"
              value={name}
              onChange={(e) => setName(e.currentTarget.value)}
            />
            <Button
              loading={creating}
              disabled={!name.trim()}
              onClick={() => void handleCreate()}
            >
              {t("identityProviders.scim.mint")}
            </Button>
          </Group>
        ) : null}

        <ListTable
          embedded
          list={list}
          columnCount={editable ? 4 : 3}
          emptyMessage={t("identityProviders.scim.empty")}
          head={
            <Table.Tr>
              <Table.Th>{t("identityProviders.scim.tokenName")}</Table.Th>
              <Table.Th>{t("identityProviders.scim.prefix")}</Table.Th>
              <Table.Th>{t("identityProviders.scim.lastUsed")}</Table.Th>
              {editable ? (
                <Table.Th>{t("identityProviders.fields.actions")}</Table.Th>
              ) : null}
            </Table.Tr>
          }
        >
          {list.items.map((item) => (
            <Table.Tr key={item.id}>
              <Table.Td>{item.name}</Table.Td>
              <Table.Td>
                <Code>{item.prefix}…</Code>
              </Table.Td>
              <Table.Td>{showInstant(item.last_used_at)}</Table.Td>
              {editable ? (
                <Table.Td>
                  <Button
                    size="xs"
                    color="red"
                    variant="light"
                    onClick={() => revokeConfirm.open(item)}
                  >
                    {t("actions.revoke")}
                  </Button>
                </Table.Td>
              ) : null}
            </Table.Tr>
          ))}
        </ListTable>
      </Stack>

      <OneTimeCredentialModal
        opened={revealedToken !== null}
        title={t("identityProviders.scim.tokenOnceTitle")}
        warning={t("identityProviders.scim.tokenOnceTitle")}
        hint={t("identityProviders.scim.tokenOnceHint")}
        fields={
          revealedToken
            ? [
                {
                  label: t("identityProviders.scim.endpoint"),
                  value: scimEndpoint,
                },
                {
                  label: t("identityProviders.scim.bearerToken"),
                  value: revealedToken,
                  isSecret: true,
                },
              ]
            : []
        }
        doneLabel={t("actions.done")}
        onClose={() => setRevealedToken(null)}
      />

      <ConfirmActionModal
        opened={revokeConfirm.opened}
        onClose={revokeConfirm.close}
        title={t("identityProviders.scim.revokeConfirmTitle")}
        body={
          revokeConfirm.pending
            ? t("identityProviders.scim.revokeConfirmBody", {
                name: revokeConfirm.pending.name,
              })
            : null
        }
        confirmLabel={t("actions.revoke")}
        confirmColor="red"
        loading={revoking}
        onConfirm={() => void handleConfirmRevoke()}
      />
    </Stack>
  );
}
