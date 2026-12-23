"use client";

import { Anchor, Badge, Button, Group, Stack, Text } from "@mantine/core";
import { usePermissions, useTranslate } from "@refinedev/core";
import { useEffect, useMemo, useState } from "react";

import { RecordPicker } from "@/components/form/RecordPicker";
import {
  dictionaryBindingAdapter,
  dictionaryRecordAdapter,
} from "@/components/form/recordPickerAdapters";
import { getDictionary } from "@/features/entities/dictionaries/api";
import { CreateDictionaryModal } from "@/features/entities/dictionaries/CreateDictionaryModal";
import { DictionaryStatusBadge } from "@/features/entities/dictionaries/DictionaryStatusBadge";
import type { DictionaryEntry } from "@/features/entities/dictionaries/types";

export type DictionarySelection = {
  dictionary_id: string;
  dictionary_name: string;
  dictionary_display_name: string;
  dictionary_deprecated: boolean;
  behind: boolean;
};

type Props = {
  entityId?: string;
  editable: boolean;
  value: string;
  name: string;
  displayName: string;
  deprecated: boolean;
  behind: boolean;
  error?: string;
  onChange: (next: DictionarySelection) => void;
};

export function DictionarySelect({
  editable,
  entityId,
  value,
  name,
  displayName,
  deprecated,
  behind,
  error,
  onChange,
}: Props) {
  const t = useTranslate();
  const { data: permissions } = usePermissions<string[]>({});
  const canCreateDictionary =
    Array.isArray(permissions) && permissions.includes("dictionary:write");
  const canRead = !!permissions?.includes("dictionary:read");
  const adapter = useMemo(
    () => (canRead ? dictionaryRecordAdapter() : dictionaryBindingAdapter("entity", entityId)),
    [canRead, entityId],
  );
  const [preview, setPreview] = useState<DictionaryEntry[] | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const loadFailedMessage = t("common.error.loadFailed");
  const selectedLabel = displayName.trim() || name.trim();

  useEffect(() => {
    if (!value || !canRead) {
      setPreview(null);
      setPreviewFailed(false);
      return;
    }
    let cancelled = false;
    setPreviewFailed(false);
    void getDictionary(value).then(
      (response) => {
        if (cancelled) return;
        setPreview(response.dictionary.entries ?? []);
        setPreviewFailed(false);
      },
      () => {
        if (cancelled) return;
        setPreview(null);
        setPreviewFailed(true);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [value, canRead]);

  const active = (preview ?? []).filter((entry) => entry.active);
  const inactive = (preview ?? []).filter((entry) => !entry.active);

  function selectAvailable(id: string, name: string, displayName: string) {
    onChange({
      dictionary_id: id,
      dictionary_name: name,
      dictionary_display_name: displayName,
      dictionary_deprecated: false,
      behind: false,
    });
  }

  return (
    <Stack gap="xs">
      <RecordPicker
        editable={editable}
        required
        label={t("entities.fields.dictionary")}
        description={t("entities.fields.dictionaryHint")}
        adapter={adapter}
        value={value || null}
        error={error}
        known={
          value && selectedLabel
            ? [{ id: value, name: selectedLabel, key: name.trim() }]
            : undefined
        }
        onChange={(next, option) => selectAvailable(next, option.key, option.name)}
      />
      <Group gap="sm">
        {editable && canCreateDictionary ? (
          <Button type="button" variant="default" size="xs" onClick={() => setCreateOpen(true)}>
            {t("entities.fields.createDictionary")}
          </Button>
        ) : null}
        {value && canRead ? (
          <Anchor href={`/console/dictionaries/${value}`} target="_blank" size="sm">
            {t("entities.fields.openDictionary")}
          </Anchor>
        ) : null}
        {deprecated ? <DictionaryStatusBadge deprecated /> : null}
        {behind ? (
          <Badge color="orange" variant="light">
            {t("entities.attributes.behind")}
          </Badge>
        ) : null}
      </Group>
      {value && canRead ? (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            {t("entities.fields.dictionaryPreview")}
          </Text>
          {previewFailed ? (
            <Text size="sm" c="red">
              {loadFailedMessage}
            </Text>
          ) : active.length === 0 ? (
            <Text size="sm" c="dimmed">
              {t("entities.fields.dictionaryPreviewEmpty")}
            </Text>
          ) : (
            <Text size="sm">
              {active
                .map((entry) => (entry.label ? `${entry.code} (${entry.label})` : entry.code))
                .join(", ")}
            </Text>
          )}
          {!previewFailed && inactive.length > 0 ? (
            <Text size="xs" c="dimmed">
              {t("entities.fields.dictionaryInactive", {
                codes: inactive.map((entry) => entry.code).join(", "),
              })}
            </Text>
          ) : null}
        </Stack>
      ) : null}
      <CreateDictionaryModal
        opened={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(created) => selectAvailable(created.id, created.name, created.display_name)}
      />
    </Stack>
  );
}
