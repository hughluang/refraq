"use client";

import { Badge, Checkbox, Group, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import type { ConsoleMutationController } from "@/components/feedback/useConsoleMutation";
import { FormDialog } from "@/components/form/FormDialog";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { createDomain, patchDomain, transferDomain } from "@/features/domains/api";
import { findDomainInTree } from "./treeUtils";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeNode } from "@/features/domains/types";
import { ApiError } from "@/lib/api";

export type DomainDialogMode =
  | { kind: "closed" }
  | { kind: "create"; parent: DomainTreeNode | null }
  | { kind: "edit"; domain: DomainTreeNode }
  | { kind: "move"; domain: DomainTreeNode }
  | { kind: "transfer"; domain: DomainTreeNode };

type FormValues = {
  name: string;
  description: string;
};

export function DomainFormDialog({
  mode,
  mutation,
  onClose,
  onSaved,
}: {
  mode: Extract<DomainDialogMode, { kind: "create" | "edit" }> | null;
  mutation: ConsoleMutationController;
  onClose: () => void;
  onSaved: (savedId: string, isCreate: boolean) => Promise<void> | void;
}) {
  const t = useTranslate();
  const isEdit = mode?.kind === "edit";
  const parent = mode?.kind === "create" ? mode.parent : null;

  const form = useConsoleForm<FormValues>({
    initialValues: {
      name: mode?.kind === "edit" ? mode.domain.name : "",
      description: mode?.kind === "edit" ? (mode.domain.description ?? "") : "",
    },
    validate: {
      name: (val) => (val.trim().length === 0 ? t("problems.DOMAIN_NAME_INVALID") : null),
      description: (val) =>
        val.trim().length > 2000 ? t("problems.DOMAIN_DESCRIPTION_INVALID") : null,
    },
  });

  useEffect(() => {
    if (!mode) return;
    const next: FormValues =
      mode.kind === "edit"
        ? {
            name: mode.domain.name,
            description: mode.domain.description ?? "",
          }
        : { name: "", description: "" };
    form.setValues(next);
    form.resetDirty(next);
    form.clearErrors();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const title = isEdit
    ? t("domains.dialogs.editTitle")
    : parent
      ? t("domains.dialogs.createSubdomainTitle", { parent: parent.name })
      : t("domains.dialogs.createTitle");

  const handleSubmit = form.onSubmit((values) => {
    if (!mode) return;
    const trimmedName = values.name.trim();
    const trimmedDesc = values.description.trim();
    const description = trimmedDesc.length > 0 ? trimmedDesc : null;

    if (mode.kind === "create") {
      mutation.run({
        key: "domain-create",
        safety: "immediate",
        outcome: t("domains.created"),
        recordName: trimmedName,
        applyApiError: form.applyApiError,
        execute: async () => {
          const res = await createDomain({
            name: trimmedName,
            description,
            parent_id: mode.parent?.id ?? null,
          });
          form.markSaved();
          onClose();
          await onSaved(res.domain.id, true);
        },
      });
    } else {
      const targetId = mode.domain.id;
      mutation.run({
        key: `domain-edit-${targetId}`,
        safety: "immediate",
        outcome: t("domains.updated"),
        recordName: trimmedName,
        applyApiError: form.applyApiError,
        execute: async () => {
          await patchDomain(targetId, {
            name: trimmedName,
            description,
          });
          form.markSaved();
          onClose();
          await onSaved(targetId, false);
        },
      });
    }
  });

  return (
    <FormDialog
      opened={mode !== null}
      onClose={onClose}
      title={title}
      dirty={mode !== null && form.dirty}
      submitting={mutation.submitting}
      submitLabel={isEdit ? t("common.save") : t("actions.create")}
      onSubmit={() => {
        void handleSubmit();
      }}
    >
      <Stack gap="sm">
        <TextInput
          label={t("domains.fields.name")}
          required
          maxLength={64}
          {...form.fieldProps("name")}
        />
        <Textarea
          label={t("domains.fields.description")}
          autosize
          minRows={2}
          maxRows={5}
          maxLength={2000}
          {...form.fieldProps("description")}
        />
      </Stack>
    </FormDialog>
  );
}

export function MoveDomainDialog({
  domain,
  tree,
  mutation,
  onClose,
  onMoved,
}: {
  domain: DomainTreeNode | null;
  tree: DomainTreeNode[];
  mutation: ConsoleMutationController;
  onClose: () => void;
  onMoved: () => Promise<void> | void;
}) {
  const t = useTranslate();
  const [targetParentId, setTargetParentId] = useState<string | null>(null);

  useEffect(() => {
    if (domain) {
      setTargetParentId(domain.parent_id);
    }
  }, [domain]);

  const dirty = Boolean(domain && targetParentId !== domain.parent_id);

  return (
    <FormDialog
      opened={domain !== null}
      onClose={onClose}
      title={t("domains.dialogs.moveTitle")}
      dirty={dirty}
      submitting={mutation.submitting}
      submitLabel={t("common.save")}
      submitDisabled={!dirty}
      onSubmit={() => {
        if (!domain) return;
        const targetId = domain.id;
        mutation.run({
          key: `domain-move-${targetId}`,
          safety: "immediate",
          outcome: t("domains.moved"),
          recordName: domain.name,
          execute: async () => {
            await patchDomain(targetId, { parent_id: targetParentId });
            onClose();
            await onMoved();
          },
        });
      }}
    >
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          {domain ? t("domains.dialogs.moveHint", { name: domain.name }) : null}
        </Text>
        <DomainTreeSelect
          tree={tree}
          value={targetParentId}
          uncategorized={false}
          allowAll
          allowUncategorized={false}
          excludeSubtreeId={domain?.id}
          placeholder={t("domains.rootLevel")}
          size="sm"
          onChange={(next) => setTargetParentId(next.domainId)}
        />
      </Stack>
    </FormDialog>
  );
}

export function TransferDomainDialog({
  domain,
  tree,
  mutation,
  onClose,
  onTransferred,
}: {
  domain: DomainTreeNode | null;
  tree: DomainTreeNode[];
  mutation: ConsoleMutationController;
  onClose: () => void;
  onTransferred: (result: {
    deleted: boolean;
    targetDomainId: string | null;
    sourceDomainId: string;
  }) => Promise<void> | void;
}) {
  const t = useTranslate();
  const [targetDomainId, setTargetDomainId] = useState<string | null>();
  const targetUncategorized = targetDomainId === null;
  const [moveSubdomains, setMoveSubdomains] = useState(false);
  const [moveEntities, setMoveEntities] = useState(false);
  const [moveChannels, setMoveChannels] = useState(false);
  const [deleteSource, setDeleteSource] = useState(false);
  const [conflictNames, setConflictNames] = useState<string[]>([]);

  useEffect(() => {
    if (!domain) return;
    setTargetDomainId(undefined);
    setMoveSubdomains(false);
    setMoveEntities(false);
    setMoveChannels(false);
    setDeleteSource(false);
    setConflictNames([]);
  }, [domain]);

  const nothingSelected = !moveSubdomains && !moveEntities && !moveChannels;
  const target = targetDomainId ? findDomainInTree(tree, targetDomainId) : null;
  const invalidTarget =
    !targetUncategorized &&
    (!target ||
      target.id === domain?.id ||
      (moveSubdomains && target.path.some((p) => p.id === domain?.id)));
  const dirty = !nothingSelected || deleteSource || targetDomainId !== undefined;
  const summary = [
    moveSubdomains && t("domains.transfer.moveSubdomains", { count: domain?.children.length }),
    moveEntities && t("domains.transfer.moveEntities", { count: domain?.direct_entity_count }),
    moveChannels && t("domains.transfer.moveChannels", { count: domain?.direct_channel_count }),
    deleteSource && t("domains.transfer.deleteSource"),
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <FormDialog
      opened={domain !== null}
      onClose={onClose}
      title={t("domains.dialogs.transferTitle")}
      dirty={domain !== null && dirty}
      submitting={mutation.submitting}
      submitLabel={t("domains.transfer.submit")}
      submitDisabled={nothingSelected || invalidTarget}
      onSubmit={() => {
        if (!domain || nothingSelected || targetDomainId === undefined || invalidTarget) return;
        const sourceId = domain.id;
        setConflictNames([]);
        mutation.run({
          key: `domain-transfer-${sourceId}`,
          safety: "confirm",
          title: t("domains.dialogs.transferTitle"),
          consequence: [
            domain.path.map((p) => p.name).join(" / ") +
              " → " +
              (target?.path.map((p) => p.name).join(" / ") ??
                t("domains.transfer.targetUncategorized")),
            summary,
            t("domains.transfer.scopeHint"),
            targetUncategorized && t("domains.transfer.uncategorizedHint"),
          ]
            .filter(Boolean)
            .join(" · "),
          confirmLabel: t("domains.transfer.confirm"),
          confirmColor: deleteSource ? "red" : "blue",
          outcome: t("domains.transfer.succeeded", { name: domain.name }),
          recordName: domain.name,
          execute: async () => {
            try {
              const res = await transferDomain(sourceId, {
                target_domain_id: targetDomainId,
                move_subdomains: moveSubdomains,
                move_entities: moveEntities,
                move_channels: moveChannels,
                delete_source: deleteSource,
              });
              onClose();
              await onTransferred({
                deleted: res.deleted,
                targetDomainId,
                sourceDomainId: sourceId,
              });
            } catch (err) {
              if (
                err instanceof ApiError &&
                err.code === "DOMAIN_NAME_CONFLICT" &&
                Array.isArray(err.extensions.conflicting_names)
              ) {
                setConflictNames(
                  err.extensions.conflicting_names.filter(
                    (item): item is string => typeof item === "string",
                  ),
                );
              }
              throw err;
            }
          },
        });
      }}
    >
      <Stack gap="sm">
        {domain && (
          <Group gap="xs" wrap="wrap">
            <Text size="sm" c="dimmed">
              {t("domains.transfer.sourceSummary", {
                name: domain.name,
                subdomains: domain.children.length,
                entities: domain.direct_entity_count,
                channels: domain.direct_channel_count,
              })}
            </Text>
          </Group>
        )}

        <Stack gap={4}>
          <Text size="xs" fw={500}>
            {t("domains.transfer.targetLabel")}
          </Text>
          <DomainTreeSelect
            tree={tree}
            value={targetDomainId ?? null}
            uncategorized={targetUncategorized}
            allowAll={false}
            allowUncategorized
            excludeSubtreeId={moveSubdomains ? domain?.id : undefined}
            placeholder={t("domains.selectPlaceholder")}
            size="sm"
            onChange={(next) => {
              setTargetDomainId(next.domainId);
              setConflictNames([]);
            }}
          />
          {targetUncategorized && <Text size="xs">{t("domains.transfer.uncategorizedHint")}</Text>}
          {targetDomainId && invalidTarget && (
            <Text size="xs" c="red">
              {t("problems.DOMAIN_CYCLE_INVALID")}
            </Text>
          )}
          {conflictNames.length > 0 && (
            <Stack gap={4} mt={2} data-testid="transfer-conflict-names">
              <Text size="xs" c="red">
                {t("domains.transfer.conflictNames", {
                  names: conflictNames.join(", "),
                })}
              </Text>
              <Group gap={4} wrap="wrap">
                {conflictNames.map((name) => (
                  <Badge key={name} size="xs" color="red" variant="light" tt="none">
                    {name}
                  </Badge>
                ))}
              </Group>
            </Stack>
          )}
        </Stack>

        <Stack gap="xs">
          <Checkbox
            label={t("domains.transfer.moveSubdomains", {
              count: domain?.children.length ?? 0,
            })}
            checked={moveSubdomains}
            onChange={(e) => {
              setMoveSubdomains(e.currentTarget.checked);
              setConflictNames([]);
            }}
          />
          <Checkbox
            label={t("domains.transfer.moveEntities", {
              count: domain?.direct_entity_count ?? 0,
            })}
            checked={moveEntities}
            onChange={(e) => setMoveEntities(e.currentTarget.checked)}
          />
          <Checkbox
            label={t("domains.transfer.moveChannels", {
              count: domain?.direct_channel_count ?? 0,
            })}
            checked={moveChannels}
            onChange={(e) => setMoveChannels(e.currentTarget.checked)}
          />
          <Checkbox
            label={t("domains.transfer.deleteSource")}
            checked={deleteSource}
            onChange={(e) => setDeleteSource(e.currentTarget.checked)}
          />
        </Stack>

        <Text size="xs" c="dimmed">
          {t("domains.transfer.scopeHint")}
        </Text>
        {nothingSelected && (
          <Text size="xs" c="dimmed">
            {t("domains.transfer.nothingSelected")}
          </Text>
        )}
      </Stack>
    </FormDialog>
  );
}
