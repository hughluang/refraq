"use client";

import { Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState, type ReactNode } from "react";
import { apiClient, ApiError } from "@/lib/api";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PemInput } from "./ConnectionFields";
import { SetupSourcePrecheck } from "./SetupSourcePrecheck";
import { CapturePreparation } from "./CapturePreparation";
import type { Setup } from "./setupModel";

type Props = {
  sid: string;
  tables?: string[];
  readyAction?: ReactNode;
};

export function SourceConnection({ sid, tables, readyAction }: Props) {
  const t = useTranslate();
  const [saved, setSaved] = useState<Setup>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [ca, setCa] = useState("");
  const [busy, setBusy] = useState(false);
  const [editingLogin, setEditingLogin] = useState(false);
  const url = "/sources/" + encodeURIComponent(sid) + "/mirror-setup";
  useEffect(() => {
    const controller = new AbortController();
    apiClient<Setup>(url, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setSaved(data); })
      .catch(e => { if (!controller.signal.aborted) setError(e instanceof ApiError && [403, 404].includes(e.status)
        ? "mirrorSetup.precheck.forbidden" : "mirrorConfig.loadFailed"); });
    return () => controller.abort();
  }, [url, attempt]);

  function reload() {
    setError("");
    setSaved(undefined);
    setEditingLogin(false);
    setCa("");
    setAttempt(n => n + 1);
  }
  async function saveCa() {
    if (!saved || !ca || ca === "pending") return;
    setBusy(true);
    try {
      const next = await apiClient<Setup>(url, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: saved.revision, identities: { source: { ca } } }),
      });
      setCa("");
      setSaved(next);
    } catch (e) { presentProblemNotification(t, e); }
    finally { setBusy(false); }
  }
  if (error) return <Group><Text role="alert">{t(error)}</Text>
    <Button variant="default" onClick={reload}>{t("common.retry")}</Button></Group>;
  if (!saved) return <Text>{t("common.loading")}</Text>;
  return <Stack gap="md">
    <Text fw={600}>{saved.name} · {saved.engine}</Text>
    <SetupSourcePrecheck sourceId={sid} sourceName={saved.name} access={saved.access}
      credentialSet={saved.capture_credential_set} credentialUpdatedAt={saved.capture_credential_updated_at}
      onSaved={reload} onEditing={setEditingLogin} autoCheck={Boolean(tables?.length)} />
    <Paper withBorder p="sm">
      <details>
        <summary>{t("mirrorConfig.source")} · {t(saved.identities.source?.ca ? "mirrorConfig.set" : "cdc.systemTrust")}</summary>
        <Stack gap="sm" mt="sm">
          <Text size="sm">{t("cdc.sourceCa")}</Text>
          <PemInput key={saved.revision} label={t("mirrorConfig.ca")} caOnly onValue={setCa} />
          <Button w="fit-content" loading={busy} size="sm" variant="default" disabled={!ca || ca === "pending"}
            onClick={() => void saveCa()}>{t("cdc.saveCa")}</Button>
        </Stack>
      </details>
    </Paper>
    {tables?.length && (editingLogin || ca) ? <Text size="sm">{t("cdc.finishEditing")}</Text>
      : tables?.length ? <CapturePreparation key={saved.revision} sid={sid} tables={tables} onApplied={reload}
        hasCredential={saved.capture_credential_set} readyAction={readyAction} /> : null}
  </Stack>;
}
