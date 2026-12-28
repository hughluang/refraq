"use client";

import { Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState, type ReactNode } from "react";
import { apiClient, ApiError } from "@/lib/api";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { Instant } from "@/components/display/Instant";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { SourceServices } from "./SourceServices";
import { PemInput } from "./ConnectionFields";
import { SetupSourcePrecheck } from "./SetupSourcePrecheck";
import { CapturePreparation } from "./CapturePreparation";
import { CaptureFaultCard } from "./CaptureFaultCard";
import { isCaptureFault } from "./captureFault";
import type { Setup } from "./setupModel";

type Props = {
  sid: string;
  guided?: boolean;
  tables?: string[];
  readyAction?: ReactNode;
};

export function SourceConnection({ sid, tables, readyAction, guided }: Props) {
  const t = useTranslate();
  const [saved, setSaved] = useState<Setup>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [ca, setCa] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [servicesReady, setServicesReady] = useState(false);
  const [loginReady, setLoginReady] = useState(false);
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

  const delivery = saved?.credential_delivery;
  const monitor = Boolean(delivery && delivery.state !== "saved");
  useEffect(() => {
    if (!monitor) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function update() {
      try {
        if (document.hidden) return;
        const next = await apiClient<Setup>(url, { signal: abort.signal });
        if (!abort.signal.aborted) setSaved(prev => prev && {
          ...prev, credential_delivery: next.credential_delivery, capture_fault: next.capture_fault,
          connector_name: next.connector_name, enabled_count: next.enabled_count,
        });
      } catch (error) {
        if (abort.signal.aborted) return;
        if (error instanceof ApiError && [403, 404].includes(error.status)) {
          abort.abort();
          setSaved(undefined);
          setError("mirrorSetup.precheck.forbidden");
          return;
        }
        if (!abort.signal.aborted) setSaved(prev => prev && {
          ...prev, credential_delivery: { state: "unknown", observed_at: null, error_code: "unconfirmed" },
        });
      } finally {
        if (!abort.signal.aborted) timer = setTimeout(update, 5000);
      }
    }
    timer = setTimeout(update, 5000);
    return () => { abort.abort(); clearTimeout(timer); };
  }, [url, monitor, saved?.revision, saved?.capture_credential_updated_at]);

  function reload() {
    setError("");
    setSaved(undefined);
    setLoginReady(false);
    setServicesReady(false);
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
      setLoginReady(false);
      setSaved(next);
    } catch (e) { presentProblemNotification(t, e); }
    finally { setBusy(false); }
  }
  if (error) return <Group><Text role="alert">{t(error)}</Text>
    <Button variant="default" onClick={reload}>{t("common.retry")}</Button></Group>;
  if (!saved) return <Text>{t("common.loading")}</Text>;
  const defer = !saved.capture_credential_set && saved.engine !== "oracle";
  const observed = saved.capture_fault ?? (delivery && (delivery.state === "failed" || delivery.state === "unknown")
    && delivery.error_code && delivery.error_code !== "runtime" ? delivery : null);
  const fault = observed && isCaptureFault(observed.error_code) ? observed : null;
  const choose = guided && servicesReady && !editingLogin && !ca && (loginReady || defer)
    && !(fault && saved.enabled_count > 0);
  const query = new URLSearchParams({ source: sid, object_type: "table", absent: "present", cdc: "1" });
  return <Stack gap="md">
    <Text fw={600}>{saved.name} · {saved.engine}</Text>
    {fault && <CaptureFaultCard fault={fault} host={typeof saved.access?.host === "string" ? saved.access.host : undefined}
      connector={saved.connector_name} sourceId={sid} />}
    {delivery && (saved.capture_credential_set || delivery.state !== "saved") && <Stack gap={2} role="status">
      <Text size="sm" c={delivery.state === "failed" ? "orange" : undefined}>
        {t("cdc.delivery." + delivery.state)} {delivery.observed_at && <Instant value={delivery.observed_at} />}
      </Text>
      {delivery.error_code && !fault && <Text size="sm">{t("cdc.fix." + delivery.error_code)}</Text>}
    </Stack>}
    {guided && <SourceServices sid={sid} onReady={setServicesReady} />}
    <details open={(!guided && !tables?.length) || !loginReady || editingLogin}>
      <summary>{t(loginReady && !editingLogin ? "cdc.loginReady" : "cdc.captureSettings")}</summary>
    <SetupSourcePrecheck key={saved.revision} sourceId={sid} sourceName={saved.name} access={saved.access}
      syncing={saved.enabled_count > 0} credentialSet={saved.capture_credential_set} credentialUpdatedAt={saved.capture_credential_updated_at}
      onSaved={reload} onEditing={setEditingLogin} autoCheck={Boolean((guided && servicesReady || tables?.length) && saved.capture_credential_set)} onReady={setLoginReady} />
    </details>
    <Paper withBorder p="sm">
      <details>
        <summary>{t("mirrorConfig.source")} · {t(saved.identities.source?.ca ? "mirrorConfig.set" : "cdc.systemTrust")}</summary>
        <Stack gap="sm" mt="sm">
          <Text size="sm">{t("cdc.sourceCa")}</Text>
          <PemInput key={saved.revision} label={t("mirrorConfig.ca")} caOnly onValue={setCa} />
          <Button w="fit-content" loading={busy} size="sm" variant="default" disabled={!ca || ca === "pending"}
            onClick={() => saved.enabled_count > 0 ? setConfirm(true) : void saveCa()}>{t("cdc.saveCa")}</Button>
        </Stack>
      </details>
    </Paper>
    <ConfirmActionModal opened={confirm} title={t("cdc.applyTitle")} onClose={() => setConfirm(false)}
      body={t("cdc.applySource", { name: saved.name })} onConfirm={() => { setConfirm(false); void saveCa(); }} />
    {guided && !saved.capture_credential_set && !defer && <Text size="sm">{t("cdc.oracleLogin")}</Text>}
    {choose && <Group>
      <Button component={ConsoleLink} href={"/console/catalog?" + query} variant={defer ? "light" : "filled"} size="sm">
        {t(defer ? "cdc.deferLogin" : "cdc.nextTables")}
      </Button>
    </Group>}
    {tables?.length && (editingLogin || ca) ? <Text size="sm">{t("cdc.finishEditing")}</Text>
      : tables?.length ? <CapturePreparation key={saved.revision} sid={sid} tables={tables} onApplied={reload}
        canCreate={defer} hasCredential={saved.capture_credential_set} readyAction={readyAction} /> : null}
  </Stack>;
}
