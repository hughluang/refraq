"use client";

import { Button, Code, Group, Stack, Table, Text, TextInput } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useCallback, useState } from "react";

import { ListTable } from "@/components/display/ListTable";
import { Callout } from "@/components/feedback/Callout";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import {
  createScimToken,
  listScimTokens,
  revokeScimToken,
} from "@/features/identity-providers/api";
import type {
  IdentityProvider,
  ScimToken,
} from "@/features/identity-providers/types";
import { useConfirmAction } from "@/hooks/useConfirmAction";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { usePagedList } from "@/hooks/usePagedList";
import { copyText } from "@/lib/copy-text";

const PAGE_SIZE = 20;

export function ScimTokensPanel({
  provider,
}: {
  provider: IdentityProvider;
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

  return (
    <Stack gap="md">
      <Callout tone="info" title={t("identityProviders.scim.endpoint")}>
        <Stack gap="xs">
          <Text size="sm">{t("identityProviders.scim.endpointHint")}</Text>
          <Group gap="xs" wrap="wrap">
            <Code>{scimEndpoint}</Code>
            <Button
              size="xs"
              variant="default"
              onClick={() => void copyText(scimEndpoint)}
            >
              {t("common.copy.label")}
            </Button>
          </Group>
        </Stack>
      </Callout>

      {revealedToken ? (
        <Callout
          tone="notice"
          title={t("identityProviders.scim.tokenOnceTitle")}
        >
          <Stack gap="xs">
            <Text size="sm">{t("identityProviders.scim.tokenOnceHint")}</Text>
            <Group gap="xs" wrap="wrap">
              <Code>{revealedToken}</Code>
              <Button
                size="xs"
                variant="default"
                onClick={() => void copyText(revealedToken)}
              >
                {t("common.copy.label")}
              </Button>
              <Button
                size="xs"
                variant="subtle"
                onClick={() => setRevealedToken(null)}
              >
                {t("actions.done")}
              </Button>
            </Group>
          </Stack>
        </Callout>
      ) : null}

      <SectionHeader order={2} title={t("identityProviders.scim.tokensHeading")} />

      {editable ? (
        <Group align="flex-end">
          <TextInput
            style={{ flex: 1 }}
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
