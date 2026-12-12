"use client";

import { Badge, Select, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import type { AttributeDraft } from "@/features/entities/definitions/types";

type Props =
  | {
      mode: "create";
      canWrite: boolean;
      attributes: AttributeDraft[];
      value: string | null;
      onChange: (titleAttribute: string | null) => void;
    }
  | {
      mode: "record";
      canWrite: boolean;
      attributes: AttributeDraft[];
      value: string | null | undefined;
      onSave: (titleAttribute: string | null) => Promise<void>;
    };

export function EntityTitleAttributeControl(props: Props) {
  const { canWrite, attributes } = props;
  const current = props.value ?? null;
  const t = useTranslate();
  const { open } = useNotification();
  const [saving, setSaving] = useState(false);

  const candidates = attributes.filter(
    (attr) =>
      (attr.type === "string" || attr.type === "text") &&
      attr.name.trim() !== "",
  );
  const options = candidates.map((attr) => ({
    value: attr.name,
    label: attr.display_name
      ? `${attr.display_name} (${attr.name})`
      : attr.name,
  }));
  if (current && !options.some((opt) => opt.value === current)) {
    options.unshift({ value: current, label: current });
  }

  async function handleChange(next: string | null) {
    if (props.mode === "create") {
      props.onChange(next);
      return;
    }
    setSaving(true);
    try {
      await props.onSave(next);
      open?.({
        type: "success",
        message: t("entities.titleAttribute.saved"),
      });
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSaving(false);
    }
  }

  const matched = current
    ? attributes.find((attr) => attr.name === current)
    : undefined;

  return (
    <Stack gap={4}>
      <Text size="xs" fw={600} c="dimmed">
        {t("entities.fields.titleAttribute")}
      </Text>
      {canWrite ? (
        <Select
          size="xs"
          clearable
          searchable
          disabled={saving || options.length === 0}
          placeholder={t("entities.titleAttribute.none")}
          value={current}
          data={options}
          onChange={(next) => {
            if (!saving) void handleChange(next);
          }}
        />
      ) : current ? (
        <Badge size="sm" variant="light" color="gray" tt="none">
          {matched?.display_name
            ? `${matched.display_name} (${current})`
            : current}
        </Badge>
      ) : (
        <Text size="xs" c="dimmed">
          {t("entities.titleAttribute.none")}
        </Text>
      )}
    </Stack>
  );
}
