"use client";

import { Badge, Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { useMirrorService } from "../ServiceStatus";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { CaLibrary, useCaOptions } from "./CaLibrary";
import { useConsoleLocation } from "@/components/navigation/useConsoleNavigation";
import { selectedNode, ServiceMap, type NodeKey } from "./ServiceMap";
import { Checklist, TransportPanel } from "./TransportPanel";
import { draftError, identityChanges, siteTodos, transportPatch, type Draft, type Site, type SiteCheck } from "./setupModel";
import classes from "./MirrorSetup.module.css";

const url = "/mirror-setup/site";

export function SiteSettings({ editable, nextAction }: { editable: boolean; nextAction?: React.ReactNode }) {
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
  return <SiteForm key={String(editable)} initial={site} editable={editable} nextAction={nextAction} />;
}

function SiteForm({ initial, editable, nextAction }: {initial: Site; editable: boolean; nextAction?: React.ReactNode}) {
  const t = useTranslate();
  const { open } = useNotification();
  const { changed, refresh } = useMirrorService();
  const [site, setSite] = useState(initial);
  const node = useConsoleLocation().search.get("node");
  const [active, select] = useState<NodeKey>(selectedNode(node) ?? (!initial.bootstrap_servers ? "kafka"
    : !initial.connect_origin || !initial.identities.connect?.client ? "connect"
    : "kafka"));
  const [addresses, setAddresses] = useState({
    bootstrap_servers: site.bootstrap_servers ?? "", connect_origin: site.connect_origin ?? "",
  });
  const [draft, setDraft] = useState<Draft>({});
  const [reuse, setReuse] = useState(false);
  const [report, setReport] = useState<SiteCheck>();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const options = useCaOptions("", editable);
  const identities = transportPatch(draft, reuse);
  const kafkaError = draftError(site, addresses, identities, "kafka");
  const connectError = draftError(site, addresses, identities, "connect");
  const problem = active === "kafka" ? kafkaError : active === "connect" ? connectError : undefined;
  const dirty = addresses.bootstrap_servers !== (site.bootstrap_servers ?? "") ||
    addresses.connect_origin !== (site.connect_origin ?? "") || Object.values(draft).some(v => v !== undefined);
  const kafka = Boolean(addresses.bootstrap_servers && !kafkaError);
  const connect = Boolean(addresses.connect_origin && (identities.connect === undefined || identities.connect?.rotate
    ? site.identities.connect?.client : identities.connect?.cert) && !connectError);
  const complete = kafka && connect;
  const next = !kafka ? "kafka" : !connect ? "connect" : null;
  useEffect(() => () => pending.current?.abort(), []);
  function invalidate() {
    setReport(undefined);
    setError("");
    pending.current?.abort();
    setBusy("");
  }
  async function run(action: "check" | "save" | "apply") {
    if (busy || !editable || (action !== "save" && !complete)) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(action);
    setError("");
    const payload = {
      revision: site.revision,
      ...(addresses.bootstrap_servers && { bootstrap_servers: addresses.bootstrap_servers }),
      ...(addresses.connect_origin && { connect_origin: addresses.connect_origin }),
      ...identityChanges(identities), ...(action === "apply" && { configured: true }),
    };
    const init = { signal: controller.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) };
    try {
      if (action === "check" || (action === "apply" && !report?.ready)) {
        setReport(undefined);
        const result = await apiClient<SiteCheck>(url + "/check", { ...init, method: "POST" });
        if (controller.signal.aborted) return;
        setReport(result);
        const failed = siteTodos(site, result)[0]?.node;
        if (failed) select(failed);
        setSite(prev => ({ ...prev, runtime_online: result.runtime, runtime_reason: result.runtime_reason,
          credential_store: result.credential_store, credential_read: result.credential_read, credential_error: result.credential_error }));
        if (action === "check" || !result.ready) return;
      }
      const saved = await apiClient<Site>(url, { ...init, method: "PATCH" });
      if (controller.signal.aborted) return;
      setSite(saved);
      setAddresses({ bootstrap_servers: saved.bootstrap_servers ?? "", connect_origin: saved.connect_origin ?? "" });
      setDraft({});
      setReuse(false);
      if (!saved.configured) setReport(undefined);
      options.refresh();
      changed(saved.configured);
      refresh();
      open?.({ type: "success", message: t("mirrorConfig.saved") });
    } catch (e) {
      if (!controller.signal.aborted) {
        setReport(undefined);
        setError(problemMessage(t, e, t("problems.unknown")));
      }
    } finally {
      if (!controller.signal.aborted) setBusy("");
    }
  }
  return <Stack gap="md">
    <Group justify="space-between">
      <Text fw={600}>{t("mirrorConfig.tab.transport")}</Text>
      <Badge color={site.configured ? "teal" : "gray"}>{t(site.configured ? "cdc.configured" : "cdc.incomplete")}</Badge>
    </Group>
    <fieldset className={classes.fields} disabled={Boolean(busy)}>
      <Stack gap="md">
        <Paper withBorder p="md"><Stack gap="sm">
          <ServiceMap active={active} select={select} checking={busy === "check" || busy === "apply"}
            kafka={kafka} connect={connect} site={site} report={report} />
          <div hidden={active !== "connect" && active !== "kafka"}>
            <TransportPanel historyOpen={node === "history"} active={active} key={site.revision} saved={site} editable={editable} values={addresses}
            setValues={v => { invalidate(); setAddresses(v); }} options={options} draft={draft}
            update={(role, change) => {
              invalidate();
              if (role === "kafka") setReuse(false);
              setDraft(prev => ({ ...prev, [role]: change(prev[role]) }));
            }}
            reuse={reuse} setReuse={next => { invalidate(); setReuse(next); }} />
          </div>
          {editable && (active === "kafka" || active === "connect") && <Checklist key={active} active={active} version={site.connector_version} />}
          {editable && !report && next && next !== active && <Button size="sm" w="fit-content" variant="filled"
            onClick={() => select(next)}>{t("cdc.map.next", { name: t("cdc.check." + next) })}</Button>}
          {problem && <Text size="sm" c="red" role="alert">{t(problem)}</Text>}
        </Stack></Paper>
        <details className={classes.caDetails}>
          <summary>{t("mirrorCa.title")}</summary>
          <CaLibrary editable={editable} onChange={() => { invalidate(); options.refresh(); }} />
        </details>
      </Stack>
    </fieldset>
    {editable && (complete || dirty || error) && <Stack gap="sm">
      {site.configured && dirty && <Text size="sm">{t("cdc.activeHelp")}</Text>}
      <Group>
        {(complete || site.configured) && <Button variant="default" size="sm" disabled={!complete || Boolean(busy)}
          loading={busy === "check"} onClick={() => void run("check")}>{t("mirrorSetup.check.run")}</Button>}
        {!site.configured && dirty && <Button variant="light" size="sm" disabled={Boolean(kafkaError || connectError || busy)}
          loading={busy === "save"} onClick={() => void run("save")}>{t("cdc.saveDraft")}</Button>}
        {(dirty || (!site.configured && complete)) && <Button size="sm" disabled={!complete || Boolean(busy)}
          loading={busy === "apply"} onClick={() => site.configured ? setConfirm(true) : void run("apply")}>{t("cdc.testAndSave")}</Button>}
      </Group>
      {error && <Text role="alert" c="red">{error}</Text>}
    </Stack>}
    <ConfirmActionModal opened={confirm} onClose={() => setConfirm(false)} title={t("cdc.applyTitle")}
      body={t("cdc.applySite")} confirmLabel={t("cdc.testAndSave")}
      onConfirm={() => { setConfirm(false); void run("apply"); }} />
    {!dirty && !busy && nextAction}
  </Stack>;
}
