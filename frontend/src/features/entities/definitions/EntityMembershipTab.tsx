"use client";

import { Button, Checkbox, Group, Select, Stack, Table, Text } from "@mantine/core";
import { useNotification, usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useState } from "react";

import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { EmptyState } from "@/components/feedback/EmptyState";
import { FormDialog } from "@/components/form/FormDialog";
import { RecordPicker } from "@/components/form/RecordPicker";
import {
  roleRecordAdapter,
  userGroupRecordAdapter,
  userRecordAdapter,
} from "@/components/form/recordPickerAdapters";
import {
  createEntityMembership,
  deleteEntityMembership,
  listEntityMemberships,
  patchEntityMembership,
  type EntityMembership,
} from "@/features/entities/definitions/membershipApi";
import { problemMessage } from "@/lib/problem";

type Props = {
  entityId: string;
  entityName: string;
  canManage: boolean;
};

type Draft = {
  type: "user" | "role" | "group";
  id: string | null;
  definition: boolean;
  access_policy: boolean;
};

const EMPTY_DRAFT: Draft = {
  type: "user",
  id: null,
  definition: true,
  access_policy: false,
};

export function EntityMembershipTab({ entityId, entityName, canManage }: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const { data: permissions } = usePermissions<string[]>({});
  const held = Array.isArray(permissions) ? permissions : [];
  const [items, setItems] = useState<EntityMembership[]>([]);
  const [loading, setLoading] = useState(true);
  const [dialog, setDialog] = useState<"create" | EntityMembership | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [removing, setRemoving] = useState<EntityMembership | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const body = await listEntityMemberships(entityId);
      setItems(body.items);
    } catch (err) {
      open?.({
        type: "error",
        message: problemMessage(t, err, t("entities.memberships.loadFailed")),
      });
    } finally {
      setLoading(false);
    }
  }, [entityId, open, t]);

  useEffect(() => {
    void load();
  }, [load]);

  const catalogHint =
    (draft.type === "user" || draft.type === "group") && !held.includes("users:read")
      ? t("entities.memberships.needUsersRead")
      : draft.type === "role" && !held.includes("roles:read")
        ? t("entities.memberships.needRolesRead")
        : null;

  const adapter =
    draft.type === "user"
      ? userRecordAdapter()
      : draft.type === "group"
        ? userGroupRecordAdapter()
        : roleRecordAdapter();

  const capabilities = [
    ...(draft.definition ? (["definition"] as const) : []),
    ...(draft.access_policy ? (["access_policy"] as const) : []),
  ];

  async function submit() {
    if (!draft.id || capabilities.length === 0) return;
    setBusy(true);
    try {
      if (dialog === "create") {
        await createEntityMembership(entityId, {
          subject: { type: draft.type, id: draft.id },
          capabilities,
        });
      } else if (dialog) {
        await patchEntityMembership(entityId, dialog.id, capabilities);
      }
      setDialog(null);
      await load();
    } catch (err) {
      open?.({
        type: "error",
        message: problemMessage(t, err, t("entities.memberships.saveFailed")),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack gap="sm">
      {canManage ? (
        <Group>
          <Button
            size="sm"
            onClick={() => {
              setDraft(EMPTY_DRAFT);
              setDialog("create");
            }}
          >
            {t("entities.memberships.add")}
          </Button>
        </Group>
      ) : (
        <Text size="sm" c="dimmed">
          {t("entities.memberships.readOnly")}
        </Text>
      )}
      {loading ? (
        <Text size="sm">{t("common.loading")}</Text>
      ) : items.length === 0 ? (
        <EmptyState message={t("entities.memberships.empty")} />
      ) : (
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>{t("entities.memberships.subject")}</Table.Th>
              <Table.Th>{t("entities.memberships.type")}</Table.Th>
              <Table.Th>{t("entities.memberships.definition")}</Table.Th>
              <Table.Th>{t("entities.memberships.accessPolicy")}</Table.Th>
              {canManage ? <Table.Th>{t("entities.memberships.actions")}</Table.Th> : null}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {items.map((item) => (
              <Table.Tr key={item.id}>
                <Table.Td>
                  {item.subject.display_name ?? item.subject.id}
                  {item.subject.missing ? ` (${t("entities.memberships.missing")})` : ""}
                </Table.Td>
                <Table.Td>{t(`entities.memberships.subjectType.${item.subject.type}`)}</Table.Td>
                <Table.Td>
                  {item.capabilities.includes("definition") ? "✓" : "—"}
                </Table.Td>
                <Table.Td>
                  {item.capabilities.includes("access_policy") ? "✓" : "—"}
                </Table.Td>
                {canManage ? (
                  <Table.Td>
                    <Group gap="xs">
                      <Button
                        size="xs"
                        variant="default"
                        onClick={() => {
                          setDraft({
                            type: item.subject.type,
                            id: item.subject.id,
                            definition: item.capabilities.includes("definition"),
                            access_policy: item.capabilities.includes("access_policy"),
                          });
                          setDialog(item);
                        }}
                      >
                        {t("actions.edit")}
                      </Button>
                      <Button
                        size="xs"
                        color="red"
                        variant="light"
                        onClick={() => setRemoving(item)}
                      >
                        {t("actions.delete")}
                      </Button>
                    </Group>
                  </Table.Td>
                ) : null}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      <FormDialog
        opened={dialog != null}
        onClose={() => setDialog(null)}
        title={
          dialog === "create"
            ? t("entities.memberships.add")
            : t("entities.memberships.edit")
        }
        submitLabel={dialog === "create" ? t("actions.create") : t("actions.save")}
        submitting={busy}
        submitDisabled={!draft.id || capabilities.length === 0 || Boolean(catalogHint)}
        onSubmit={() => void submit()}
      >
        <Stack gap="sm">
          <Select
            label={t("entities.memberships.type")}
            data={[
              { value: "user", label: t("entities.memberships.subjectType.user") },
              { value: "group", label: t("entities.memberships.subjectType.group") },
              { value: "role", label: t("entities.memberships.subjectType.role") },
            ]}
            value={draft.type}
            disabled={dialog !== "create"}
            onChange={(value) =>
              setDraft((current) => ({
                ...current,
                type: (value as Draft["type"]) ?? "user",
                id: null,
              }))
            }
          />
          {catalogHint ? (
            <Text size="sm" c="dimmed">
              {catalogHint}
            </Text>
          ) : (
            <RecordPicker
              editable={dialog === "create"}
              label={t("entities.memberships.subject")}
              adapter={adapter}
              value={draft.id}
              onChange={(value) => setDraft((current) => ({ ...current, id: value }))}
            />
          )}
          <Checkbox
            label={t("entities.memberships.definition")}
            checked={draft.definition}
            onChange={(event) => {
              const checked = event.currentTarget.checked;
              setDraft((current) => ({
                ...current,
                definition: checked,
              }));
            }}
          />
          <Checkbox
            label={t("entities.memberships.accessPolicy")}
            checked={draft.access_policy}
            onChange={(event) => {
              const checked = event.currentTarget.checked;
              setDraft((current) => ({
                ...current,
                access_policy: checked,
              }));
            }}
          />
        </Stack>
      </FormDialog>
      <ConfirmActionModal
        opened={removing != null}
        onClose={() => setRemoving(null)}
        title={t("entities.memberships.removeTitle")}
        body={t("entities.memberships.removeBody", {
          subject: removing?.subject.display_name ?? removing?.subject.id ?? "",
          entity: entityName,
        })}
        confirmLabel={t("actions.delete")}
        confirmColor="red"
        loading={busy}
        onConfirm={() => {
          if (!removing) return;
          setBusy(true);
          void deleteEntityMembership(entityId, removing.id)
            .then(async () => {
              setRemoving(null);
              await load();
            })
            .catch((err: unknown) => {
              open?.({
                type: "error",
                message: problemMessage(t, err, t("entities.memberships.saveFailed")),
              });
            })
            .finally(() => setBusy(false));
        }}
      />
    </Stack>
  );
}
