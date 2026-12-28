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
  syncing?: boolean;
  credentialUpdatedAt: string | null;
  onSaved: () => void;
  onEditing: (editing: boolean) => void;
  autoCheck?: boolean;
  onReady?: (ready: boolean) => void;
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
  syncing,
  credentialUpdatedAt,
  onSaved,
  onEditing,
  autoCheck,
  onReady,
}: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const [intent, setIntent] = useState<"retain" | "replace">("retain");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<CredentialErrors>({});
  const [saving, setSaving] = useState(false);
  const [replaceOpen, setReplaceOpen] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [checkResetKey, setCheckResetKey] = useState(0);

  function resetDraft() {
    setIntent("retain");
    onEditing(false);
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
  const loginHint = intent === "replace"
    ? "mirrorSetup.precheck.draft"
    : credentialSet ? "mirrorSetup.precheck.stored" : "mirrorSetup.precheck.access";

  return (
    <>
      <Paper withBorder p="md" radius="sm" role="region" aria-label={t("mirrorSetup.precheck.title")}>
        <Stack gap="sm">
          <Stack gap={2}>
            <Text fw={600} size="sm">{t("mirrorSetup.precheck.title")}</Text>
            <Text size="xs" c="dimmed">{t("mirrorSetup.precheck.help")}</Text>
            <Text size="xs" c="dimmed">{t("cdc.precheckScope")}</Text>
          </Stack>

          <Group gap="md" role="group" aria-label={t("sources.capture.credential")}>
            <DisplayField
              label={t("sources.capture.credential")}
              value={credentialUpdatedAt ? `${credentialLabel} · ${credentialUpdatedAt}` : credentialLabel}
            />
            {intent === "retain" && (
              <Group gap="xs">
                <Button
                  type="button"
                  size="xs"
                  variant="default"
                  disabled={saving}
                  onClick={() => { setIntent("replace"); onEditing(true); }}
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
            )}
          </Group>

          {(!autoCheck || intent === "replace") && <Text size="sm">{t(loginHint)}</Text>}
          {intent === "replace" && (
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
          )}
          <SourceCapturePrecheck
            key={checkResetKey}
            autoCheck={autoCheck}
            onReady={onReady}
            sourceId={sourceId}
            sourceName={sourceName}
            endpointAccess={access}
            draft={intent === "replace" ? { credential: { username, password }, validate: validateEntered } : undefined}
            credentialActions={intent === "replace" && (
              <Group gap="xs" wrap="wrap">
                <Button
                  type="button"
                  size="xs"
                  variant="default"
                  loading={saving}
                  onClick={() => {
                    if (!syncing) void saveCredential();
                    else if (validateEntered()) setReplaceOpen(true);
                  }}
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
            )}
            disabled={saving}
          />
        </Stack>
      </Paper>

      <ConfirmActionModal opened={replaceOpen} title={t("cdc.applyTitle")}
        body={t("cdc.applySource", { name: sourceName })} onClose={() => setReplaceOpen(false)}
        onConfirm={() => { setReplaceOpen(false); void saveCredential(); }} />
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
    </>
  );
}
