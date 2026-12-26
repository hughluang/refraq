"use client";

import { Badge, Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { apiClient } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { useMirrorService } from "../ServiceStatus";
import { AgentPairing } from "./AgentPairing";
import { CaLibrary, useCaOptions } from "./CaLibrary";
import { TransportPanel } from "./TransportPanel";
import { Results } from "./TransportResults";
import { draftError, transportPatch, type Draft, type Site, type SiteCheck } from "./setupModel";
import classes from "./MirrorSetup.module.css";

const url = "/mirror-setup/site";

export function SiteSettings({ editable }: { editable: boolean }) {
  const [site, setSite] = useState<Site>();
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  const t = useTranslate();
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    apiClient<Site>(url, { signal: controller.signal }).then(next => {
      if (!controller.signal.aborted) setSite(next);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [attempt]);
  if (!site) return failed ? <Group>
    <Text role="alert">{t("mirrorConfig.loadFailed")}</Text>
    <Button onClick={() => setAttempt(a => a + 1)}>{t("common.retry")}</Button>
  </Group> : <Text>{t("common.loading")}</Text>;
  return <SiteForm key={String(editable)} initial={site} editable={editable} />;
}

function SiteForm({ initial, editable }: {initial: Site; editable: boolean}) {
  const t = useTranslate();
  const { open } = useNotification();
  const { changed } = useMirrorService();
  const [site, setSite] = useState(initial);
  const [addresses, setAddresses] = useState({
    bootstrap_servers: site.bootstrap_servers ?? "", connect_origin: site.connect_origin ?? "",
  });
  const [draft, setDraft] = useState<Draft>({});
  const [reuse, setReuse] = useState(false);
  const [report, setReport] = useState<SiteCheck>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [disable, setDisable] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const options = useCaOptions("", editable);
  const identities = transportPatch(draft, reuse);
  const problem = draftError(site, addresses, identities);
  const dirty = addresses.bootstrap_servers !== (site.bootstrap_servers ?? "") ||
    addresses.connect_origin !== (site.connect_origin ?? "") || Object.values(draft).some(v => v !== undefined);
  const complete = Boolean(addresses.bootstrap_servers && addresses.connect_origin && !problem);
  useEffect(() => () => pending.current?.abort(), []);
  function invalidate() {
    setReport(undefined);
    setError("");
    pending.current?.abort();
    setBusy("");
  }
  async function run(action: "check" | "save" | "enable" | "disable") {
    if (busy || !editable || ((action === "enable" || (site.enabled && action === "save")) && !report?.ready)) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(action);
    setError("");
    const payload = action === "disable" ? { revision: site.revision, enabled: false } : {
      revision: site.revision,
      ...(addresses.bootstrap_servers && { bootstrap_servers: addresses.bootstrap_servers }),
      ...(addresses.connect_origin && { connect_origin: addresses.connect_origin }),
      identities, ...(action === "enable" && { enabled: true }),
    };
    const init = { signal: controller.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) };
    try {
      if (action === "check") {
        setReport(undefined);
        const result = await apiClient<SiteCheck>(url + "/check", { ...init, method: "POST" });
        if (!controller.signal.aborted) setReport(result);
      } else {
        const saved = await apiClient<Site>(url, { ...init, method: "PATCH" });
        if (controller.signal.aborted) return;
        setSite(saved);
        setAddresses({ bootstrap_servers: saved.bootstrap_servers ?? "", connect_origin: saved.connect_origin ?? "" });
        setDraft({});
        setReuse(false);
        setReport(undefined);
        options.refresh();
        changed(saved.enabled);
        open?.({ type: "success", message: t("mirrorConfig.saved") });
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setReport(undefined);
        setError(problemMessage(t, e, t("problems.unknown")));
      }
    } finally {
      if (!controller.signal.aborted) { setBusy(""); setDisable(false); }
    }
  }
  return <Stack gap="md">
    <Group justify="space-between">
      <Text size="sm">{t("cdc.siteHelp")}</Text>
      <Badge color={site.enabled ? "teal" : "gray"}>{t(site.enabled ? "cdc.enabled" : "cdc.disabled")}</Badge>
    </Group>
    <fieldset className={classes.fields} disabled={Boolean(busy)}>
      <Stack gap="md">
        <Paper withBorder p="md"><Stack gap="sm">
          <Text fw={600}>{t("mirrorConfig.tab.transport")}</Text>
          <TransportPanel key={site.revision} saved={site} editable={editable} values={addresses}
            setValues={v => { invalidate(); setAddresses(v); }} options={options} draft={draft}
            update={(role, change) => {
              invalidate();
              if (role === "kafka") setReuse(false);
              setDraft(prev => ({ ...prev, [role]: change(prev[role]) }));
            }}
            reuse={reuse} setReuse={next => { invalidate(); setReuse(next); }} />
          {problem && <Text size="sm" c="red" role="alert">{t(problem)}</Text>}
        </Stack></Paper>
        <details className={classes.caDetails}>
          <summary>{t("mirrorCa.title")}</summary>
          <CaLibrary editable={editable} onChange={() => { invalidate(); options.refresh(); }} />
        </details>
        <AgentPairing site={site} editable={editable} onChange={invalidate} />
      </Stack>
    </fieldset>
    {editable && <Paper withBorder p="md"><Stack gap="sm">
      <Text size="sm">{t(site.enabled ? "cdc.activeHelp" : "cdc.draftHelp")}</Text>
      <Group>
        <Button variant="default" size="sm" disabled={!complete || Boolean(busy)}
          loading={busy === "check"} onClick={() => void run("check")}>{t("mirrorSetup.check.run")}</Button>
        {!site.enabled && <Button variant="light" size="sm" disabled={!dirty || Boolean(problem || busy)}
          loading={busy === "save"} onClick={() => void run("save")}>{t("cdc.saveDraft")}</Button>}
        <Button size="sm" disabled={!report?.ready || Boolean(busy) || (site.enabled && !dirty)}
          loading={busy === "enable" || (site.enabled && busy === "save")}
          onClick={() => void run(site.enabled ? "save" : "enable")}>{t(site.enabled ? "common.save" : "cdc.enable")}</Button>
        {site.enabled && <Button variant="subtle" color="red" size="sm" disabled={Boolean(busy || dirty)}
          onClick={() => setDisable(true)}>{t("cdc.disable")}</Button>}
      </Group>
      {error && <Text role="alert" c="red">{error}</Text>}
      {report && <Results report={report} />}
    </Stack></Paper>}
    <ConfirmActionModal opened={disable} title={t("cdc.disable")} body={t("cdc.disableHelp")} loading={busy === "disable"}
      onClose={() => setDisable(false)} onConfirm={() => void run("disable")} confirmColor="red" />
  </Stack>;
}
