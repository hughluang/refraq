"use client";

import { Button, Group, Paper, SimpleGrid, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useState } from "react";

import { DisplayField } from "@/components/display/DisplayField";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { TextField } from "@/components/form/TextField";
import { SourceCapturePrecheck } from "@/features/metadata/sources/SourceCapturePrecheck";
import { patchSource } from "@/features/metadata/sources/api/sources";
import type { SourceAccess } from "@/features/metadata/sources/types";
import { ApiError, type ApiFieldDetail } from "@/lib/api";

type Props = {
  sourceId: string;
  sourceName: string;
  access: SourceAccess | null;
  credentialSet: boolean;
  credentialUpdatedAt: string | null;
  writable: boolean;
  onSaved: () => void;
};

type CredentialErrors = {
  username?: string;
  password?: string;
};

export function SetupSourcePrecheck({
  sourceId,
  sourceName,
  access,
  credentialSet,
  credentialUpdatedAt,
  writable,
  onSaved,
}: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const [intent, setIntent] = useState<"retain" | "replace">("retain");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<CredentialErrors>({});
  const [saving, setSaving] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [checkResetKey, setCheckResetKey] = useState(0);

  function resetDraft() {
    setIntent("retain");
    setUsername("");
    setPassword("");
    setErrors({});
  }

  function validateEntered(): boolean {
    const required = t("sources.validation.required");
    const next: CredentialErrors = {};
    if (!username) next.username = required;
    if (!password) next.password = required;
    setErrors(next);
    return !next.username && !next.password;
  }

  function applyWriteError(err: unknown) {
    if (err instanceof ApiError && err.details?.length) {
      const next: CredentialErrors = {};
      const unmapped: ApiFieldDetail[] = [];
      for (const detail of err.details) {
        const field = detail.field?.trim() ?? "";
        const message = detail.message?.trim() || detail.code?.trim() || t("sources.validation.required");
        if (field === "capture_credential.username" || field === "capture_credential") {
          next.username = message;
        } else if (field === "capture_credential.password") {
          next.password = message;
        } else {
          unmapped.push(detail);
        }
      }
      if (next.username || next.password) setErrors(next);
      presentProblemNotification(t, err, unmapped.length ? { unmapped } : undefined);
      return;
    }
    presentProblemNotification(t, err);
  }

  async function saveCredential() {
    if (!validateEntered()) return;
    setSaving(true);
    try {
      await patchSource(sourceId, {
        capture_credential: { username, password },
      });
      open?.({ type: "success", message: t("mirrorSetup.precheck.saved") });
      resetDraft();
      setCheckResetKey(key => key + 1);
      onSaved();
    } catch (err) {
      applyWriteError(err);
    } finally {
      setSaving(false);
    }
  }

  async function clearCredential() {
    setSaving(true);
    try {
      await patchSource(sourceId, { capture_credential: null });
      setClearOpen(false);
      open?.({ type: "success", message: t("mirrorSetup.precheck.cleared") });
      resetDraft();
      setCheckResetKey(key => key + 1);
      onSaved();
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSaving(false);
    }
  }

  const credentialLabel = t(credentialSet ? "sources.capture.set" : "sources.capture.unset");

  return (
    <Stack gap="md">
      <Paper withBorder p="md" radius="sm" role="region" aria-label={t("sources.capture.credential")}>
        <Stack gap="sm">
          <Stack gap={2}>
            <Text fw={600} size="sm">
              {t("sources.capture.credential")}
            </Text>
            <Text size="xs" c="dimmed">
              {t("mirrorSetup.credential.help")}
            </Text>
          </Stack>

          <DisplayField
            label={t("mirrorSetup.credential.status")}
            value={credentialUpdatedAt ? `${credentialLabel} · ${credentialUpdatedAt}` : credentialLabel}
            helper={t("sources.capture.helper")}
          />

          {!writable ? (
            <Text size="sm" c="dimmed" role="status">
              {t("mirrorSetup.credential.forbidden")}
            </Text>
          ) : intent === "retain" ? (
            <Group gap="xs" wrap="wrap">
              <Button
                type="button"
                size="xs"
                variant="default"
                disabled={saving}
                onClick={() => setIntent("replace")}
              >
                {t(credentialSet ? "sources.capture.replace" : "sources.workflow.setCredential")}
              </Button>
              {credentialSet && (
                <Button
                  type="button"
                  size="xs"
                  variant="light"
                  color="red"
                  disabled={saving}
                  onClick={() => setClearOpen(true)}
                >
                  {t("sources.capture.clear")}
                </Button>
              )}
            </Group>
          ) : (
            <Stack gap="sm">
              <SimpleGrid cols={{ base: 1, sm: 2 }}>
                <TextField
                  editable
                  required
                  label={t("sources.capture.username")}
                  autoComplete="off"
                  value={username}
                  error={errors.username}
                  onChange={event => {
                    setUsername(event.currentTarget.value);
                    if (errors.username) setErrors(current => ({ ...current, username: undefined }));
                  }}
                />
                <TextField
                  editable
                  required
                  type="password"
                  label={t("sources.capture.password")}
                  autoComplete="new-password"
                  value={password}
                  error={errors.password}
                  onChange={event => {
                    setPassword(event.currentTarget.value);
                    if (errors.password) setErrors(current => ({ ...current, password: undefined }));
                  }}
                />
              </SimpleGrid>
              <Group gap="xs" wrap="wrap">
                <Button
                  type="button"
                  size="xs"
                  variant="default"
                  loading={saving}
                  onClick={() => void saveCredential()}
                >
                  {t("mirrorSetup.precheck.saveCredential")}
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="subtle"
                  disabled={saving}
                  onClick={resetDraft}
                >
                  {t("sources.workflow.undoCredential")}
                </Button>
              </Group>
            </Stack>
          )}
        </Stack>
      </Paper>

      <Paper withBorder p="md" radius="sm" role="region" aria-label={t("mirrorSetup.precheck.title")}>
        <Stack gap="sm">
          <Stack gap={2}>
            <Text fw={600} size="sm">{t("mirrorSetup.precheck.title")}</Text>
            <Text size="xs" c="dimmed">{t("mirrorSetup.precheck.help")}</Text>
          </Stack>
          {writable ? (
            <SourceCapturePrecheck
              key={checkResetKey}
              sourceId={sourceId}
              sourceName={sourceName}
              endpointAccess={access}
              draft={intent === "replace" ? { credential: { username, password }, validate: validateEntered } : undefined}
              disabled={saving}
            />
          ) : (
            <Text size="sm" c="dimmed" role="status">
              {t("mirrorSetup.precheck.forbidden")}
            </Text>
          )}
        </Stack>
      </Paper>

      <ConfirmActionModal
        opened={clearOpen}
        onClose={() => setClearOpen(false)}
        title={t("sources.capture.clear")}
        body={t("mirrorSetup.precheck.clearConfirm")}
        confirmLabel={t("sources.capture.clear")}
        confirmColor="red"
        loading={saving}
        onConfirm={() => void clearCredential()}
      />
    </Stack>
  );
}
