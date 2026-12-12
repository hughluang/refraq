"use client";

import {
  Button,
  Code,
  Group,
  Modal,
  Paper,
  Stack,
  Text,
} from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";

import { Callout } from "@/components/feedback/Callout";
import { CheckIcon, CopyIcon } from "@/components/icons";
import {
  confirmLeave,
  releaseLeaveGuardSuppression,
  useLeaveGuardRegistration,
} from "@/components/navigation/leaveGuard";
import { copyText } from "@/lib/copy-text";

export function CopyButtonWithToast({
  value,
  onCopied,
}: {
  value: string;
  onCopied?: () => void;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  async function handleCopy() {
    if (!value) return;
    try {
      await copyText(value);
      setCopied(true);
      onCopied?.();
      open?.({ type: "success", message: t("common.copy.success") });
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
      timerRef.current = window.setTimeout(() => {
        setCopied(false);
      }, 1500);
    } catch {
      open?.({ type: "error", message: t("common.copy.failed") });
    }
  }

  return (
    <Button
      type="button"
      size="xs"
      variant="default"
      disabled={!value}
      leftSection={copied ? <CheckIcon size={14} /> : <CopyIcon size={14} />}
      onClick={() => void handleCopy()}
    >
      {copied ? t("common.copied") : t("common.copy.label")}
    </Button>
  );
}

export function CopyableValue({
  label,
  value,
  onCopied,
  block = false,
}: {
  label?: string;
  value: string;
  onCopied?: () => void;
  block?: boolean;
}) {
  if (block) {
    return (
      <Stack gap={4} miw={0}>
        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
          {label ? (
            <Text size="xs" c="dimmed" fw={500}>
              {label}
            </Text>
          ) : (
            <span />
          )}
          <CopyButtonWithToast value={value} onCopied={onCopied} />
        </Group>
        <Code block style={{ maxWidth: "100%", overflowX: "auto" }}>
          {value}
        </Code>
      </Stack>
    );
  }

  return (
    <Stack gap={4} miw={0}>
      {label ? (
        <Text size="xs" c="dimmed" fw={500}>
          {label}
        </Text>
      ) : null}
      <Group justify="space-between" align="center" gap="xs" wrap="wrap">
        <Code style={{ wordBreak: "break-all", flex: "1 1 12rem" }}>{value}</Code>
        <CopyButtonWithToast value={value} onCopied={onCopied} />
      </Group>
    </Stack>
  );
}

export type CredentialRevealField = {
  label: string;
  value: string;
  isSecret?: boolean;
};

export function OneTimeCredentialModal({
  opened,
  title,
  warning,
  hint,
  fields,
  doneLabel,
  onClose,
}: {
  opened: boolean;
  title: string;
  warning: string;
  hint: string;
  fields: readonly CredentialRevealField[];
  doneLabel: string;
  onClose: () => void;
}) {
  const [copiedSecret, setCopiedSecret] = useState(false);
  const hasSecretField = fields.some((field) => field.isSecret);
  const needsGuard = opened && !copiedSecret;
  useLeaveGuardRegistration(needsGuard);

  const signature = fields.map((f) => `${f.label}:${f.value}`).join("|");
  useEffect(() => {
    setCopiedSecret(false);
  }, [opened, signature]);

  async function requestClose() {
    if (!opened) return;
    if (!copiedSecret) {
      const allowed = await confirmLeave();
      if (!allowed) return;
      releaseLeaveGuardSuppression();
    }
    onClose();
  }

  return (
    <Modal
      opened={opened}
      onClose={() => void requestClose()}
      title={title}
      size="lg"
      centered
      closeOnClickOutside={false}
      closeOnEscape
    >
      <Stack gap="md">
        <Callout tone="notice" title={warning}>
          <Text size="sm">{hint}</Text>
        </Callout>

        {fields.map((field) => (
          <Paper key={field.label} withBorder p="sm" radius="sm">
            <CopyableValue
              label={field.label}
              value={field.value}
              onCopied={() => {
                if (!hasSecretField || field.isSecret) {
                  setCopiedSecret(true);
                }
              }}
            />
          </Paper>
        ))}

        <Group justify="flex-end">
          <Button type="button" onClick={() => void requestClose()}>
            {doneLabel}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
