"use client";

import { Button, Group, Paper, SimpleGrid, Stack, Tabs, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { MultiSelectField } from "@/components/form/MultiSelectField";
import { RecordPicker } from "@/components/form/RecordPicker";
import { TextField } from "@/components/form/TextField";
import { PageChrome } from "@/components/layout/PageChrome";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useConsoleLocation, useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import { apiClient, ApiError } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { patchSource } from "../../sources/api/sources";
import type { CaptureTransport, TransportCheck } from "../../sources/types";
import { OperationsNavigation, operationsHref } from "../OperationsNavigation";
import { CaLibrary, useCaOptions } from "./CaLibrary";
import { TransportPanel } from "./TransportPanel";
import { Results } from "./TransportResults";
import { IdentityEditor } from "./ConnectionFields";
import { SetupSourcePrecheck } from "./SetupSourcePrecheck";
import { SiteSettings } from "./SiteSettings";
import { setupHref } from "./setupLinks";
import { endpointChanged, observers, picker, transportPatch, transportRoles, type CaUpdates, validOrigin, validTransport, type Draft,
  type Identity, type TransportRole, type Setup, type RuntimeStatus } from "./setupModel";
import classes from "./MirrorSetup.module.css";

export function MirrorSetup() {
  const t = useTranslate();
  const { search } = useConsoleLocation();
  const { push, replace } = useConsoleNavigation();
  const sid = search.get("source_id");
  const step = search.get("step");
  const source = useCan({ resource: "sources", action: "edit" }).data?.can;
  const read = useCan({ resource: "settings", action: "list" }).data?.can;
  const write = useCan({ resource: "settings", action: "edit" }).data?.can;
  const site = Boolean(read || write);
  const siteOpen = site && (!source || step === "target");
  return <PageChrome title={t("mirrorSetup.title")} tabs={<OperationsNavigation view="setup" scope={sid ? { source_id: sid } : {}} />}>
    <Stack gap="md" className={classes.setup}>
      <Group justify="space-between" align="flex-end">
        {source && <div style={{ flex: "1 1 16rem", maxWidth: "28rem" }}>
          <RecordPicker editable clearable label={t("mirrorSetup.source")} adapter={picker}
            placeholder={t("mirrorSetup.noSource")} value={sid} onChange={id => push(setupHref(id, "source"))} />
        </div>}
        {site && <Button variant={siteOpen ? "light" : "default"} size="sm"
          onClick={() => replace(setupHref(sid, siteOpen ? "source" : "target"))}>{t(siteOpen && source ? "mirrorConfig.back" : "mirrorConfig.site")}</Button>}
      </Group>
      {siteOpen ? <><CaLibrary editable={Boolean(write)} /><SiteSettings editable={Boolean(write)} /></> : !source ? <Text>{t("mirrorSetup.precheck.forbidden")}</Text>
        : sid ? <SourceConnection key={sid} sid={sid} step={step} /> : <Text c="dimmed">{t("mirrorConfig.intro")}</Text>}
    </Stack>
  </PageChrome>;
}

function SourceConnection({ sid, step }: {sid: string; step: string | null}) {
  const t = useTranslate();
  const [saved, setSaved] = useState<Setup>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    apiClient<Setup>("/sources/" + encodeURIComponent(sid) + "/mirror-setup", { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setSaved(data); })
      .catch(e => { if (!controller.signal.aborted) setError(e instanceof ApiError && [403, 404].includes(e.status) ?
        "mirrorSetup.precheck.forbidden" : "mirrorConfig.loadFailed"); });
    return () => controller.abort();
  }, [sid, attempt]);
  if (error) return <Group><Text role="alert">{t(error)}</Text><Button variant="default" onClick={() => {
    setError(""); setAttempt(n => n + 1);
  }}>{t("common.retry")}</Button></Group>;
  if (!saved) return <Text>{t("common.loading")}</Text>;
  return <SourceEditor sid={sid} saved={saved} step={step} setSaved={setSaved} />;
}

const steps = ["source", "transport", "gateway", "runtime", "verify"];

function SourceEditor({ sid, saved, step, setSaved }: {
  sid: string; saved: Setup; step: string | null; setSaved: (setup: Setup) => void;
}) {
  const t = useTranslate();
  const { replace } = useConsoleNavigation();
  const { open } = useNotification();
  const metadata = useCan({ resource: "catalog", action: "list" }).data?.can;
  const base = "/sources/" + encodeURIComponent(sid);
  const [values, setValues] = useState<CaptureTransport>(saved.transport?.bootstrap_servers ? saved.transport : {
    bootstrap_servers: "", connect_origin: "", connector_name: sid + "-cdc", topic_prefix: sid,
  });
  const [endpoints, setEndpoints] = useState(saved.endpoints ?? {});
  const [signal, setSignal] = useState(saved.signal_table ?? "");
  const [instances, setInstances] = useState(saved.instances ?? []);
  const [window, setWindow] = useState(saved.snapshot_window ?? { start: "", end: "" });
  const [draft, setDraft] = useState<Draft>({});
  const [rotations, setRotations] = useState<CaUpdates>({});
  const [reuse, setReuse] = useState(false);
  const [busy, setBusy] = useState("");
  const [probe, setProbe] = useState<TransportCheck | string>();
  const [status, setStatus] = useState(saved.status);
  const [pollFailed, setPollFailed] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [upload, setUpload] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const edit = useRef(0);
  const knownStates = ["pending", "applied", "unconfigured", "idle", "waiting_capacity", "prepared", "verified",
    "stopped", "offline", "readiness_unknown_or_failed"];
  const stateLabel = knownStates.includes(status.state) ? status.state : "blocked";
  const active = step === "config" ? "runtime" : steps.includes(step ?? "") ? step! : "source";
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    const id = setInterval(() => {
      if (document.hidden || busy) return;
      void apiClient<RuntimeStatus>(base + "/mirror-runtime-check", { signal: controller.signal })
        .then(next => { if (!controller.signal.aborted) { setStatus(next); setPollFailed(false); } })
        .catch(() => { if (!controller.signal.aborted) setPollFailed(true); });
    }, 5000);
    return () => { controller.abort(); clearInterval(id); };
  }, [base, busy]);
  function invalidate() {
    edit.current++;
    setProbe(undefined);
    setDirty(true);
  }
  const locked = saved.locked || status.locked;
  const identities = transportPatch(draft, reuse, saved, values);
  const options = useCaOptions(base, active === "transport");
  const transportIssue = transportRoles.map(role => {
    const identity = identities[role];
    if (endpointChanged(role, saved, values) && identity === undefined) return "problems.MIRROR_REPLACE_IDENTITY";
    if (!identity && rotations[role] === undefined) return;
    if (!validTransport(values)) return "mirrorGuide.addressRequired";
    const id = rotations[role] ?? identity?.ca_id;
    if (!id) return "mirrorCa.choose";
    if (options.state === "ready" && !options.items.some(ca => ca.id === id)) return "problems.MIRROR_CA_UNAVAILABLE";
    if (identity && (role === "connect" || "cert" in identity || identity.key)
        && (!identity.cert || !identity.key)) return "mirrorGuide.pairRequired";
    if (identity?.mechanism && (!identity.username || !identity.password)) return "mirrorGuide.saslRequired";
  }).find(Boolean);
  const invalid = Boolean(transportIssue)
    || Boolean(saved.transport?.bootstrap_servers && !values.bootstrap_servers)
    || (Boolean(values.bootstrap_servers || values.connect_origin) && !validTransport(values))
    || Object.values(endpoints).some(origin => origin && !validOrigin(origin))
    || Object.values(identities).some(v => v && (!Object.keys(v).length
      || [v.ca, v.cert, v.key].includes("pending") || (v.key_password && !v.key) || Boolean(v.key) !== Boolean(v.cert)
      || (v.mechanism && (!v.username || !v.password))));
  function identity(role: Exclude<Identity, TransportRole>) {
    return <IdentityEditor key={role + upload} role={role} value={draft[role]} summary={saved.identities[role]}
      update={change => { invalidate(); setDraft(prev => ({ ...prev, [role]: change(prev[role]) })); }} />;
  }
  async function run(action: string) {
    const controller = new AbortController();
    pending.current?.abort();
    pending.current = controller;
    const token = edit.current;
    const current = () => !controller.signal.aborted && token === edit.current;
    setBusy(action);
    try {
      if (action === "transport") {
        setProbe(undefined);
        const roles = [...transportRoles, "api_kafka", "api_connect"] as const;
        const result = await apiClient<TransportCheck>(base + "/transport-check?identity=runtime", {
          method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            revision: saved.revision, transport: values, ca_updates: rotations,
            identities: Object.fromEntries(roles.map(role => [role, identities[role]])),
          }),
        });
        if (current()) setProbe(result);
      } else if (action === "runtime") {
        const result = await apiClient<RuntimeStatus>(base + "/mirror-runtime-check", {
          method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
        });
        if (current()) setStatus(result);
      } else {
        if (action === "window") await patchSource(sid, { snapshot_window: window.start || window.end ? window : null });
        const url = base + "/mirror-setup";
        const payload = {
          revision: saved.revision, ...(validTransport(values) && { transport: values }),
          endpoints: Object.fromEntries(Object.entries(endpoints).map(([k, v]) => [k, v || null])),
          identities, ca_updates: rotations, instances, signal_table: signal || null,
        };
        const next = action === "save" ? await apiClient<Setup>(url, {
          method: "PATCH", signal: controller.signal, headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }) : await apiClient<Setup>(url, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setProbe(undefined);
        setSaved(next);
        setStatus(next.status);
        if (action === "save" && current()) {
          setDirty(false); setDraft({}); setRotations({}); setReuse(false); setUpload(n => n + 1);
          if (next.transport?.bootstrap_servers) setValues(next.transport);
        }
        if (action !== "refresh") open?.({ type: "success", message: t("mirrorSetup.transport.saved") });
      }
    } catch (e) {
      if (current()) {
        if (e instanceof ApiError && e.code.startsWith("MIRROR_CA_")) options.refresh();
        if (action === "transport") setProbe(problemMessage(t, e, t("problems.unknown")));
        else presentProblemNotification(t, e);
      }
    } finally {
      if (!controller.signal.aborted) setBusy("");
    }
  }
  return <Stack gap="md">
    <Group justify="space-between">
      <Stack gap={2}><Text fw={600}>{saved.name} · {saved.engine}</Text>
        <Text size="sm" c="dimmed">{Object.values(saved.access).join(" · ")}</Text></Stack>
      <Text size="sm" role="status">{t("mirrorConfig.state")} · {t("mirrorConfig.state." + stateLabel)}</Text>
      {pollFailed && <Text size="sm" role="alert">{t("mirrorConfig.loadFailed")}</Text>}
    </Group>
    <Tabs value={active} onChange={v => replace(setupHref(sid, v))} keepMounted>
      <Tabs.List>{steps.map(s => <Tabs.Tab key={s} value={s}>{t("mirrorConfig.tab." + s)}</Tabs.Tab>)}</Tabs.List>
      <Tabs.Panel value="source" pt="md"><Stack gap="md">
        <SetupSourcePrecheck sourceId={sid} sourceName={saved.name} access={saved.access}
          credentialSet={saved.capture_credential_set} credentialUpdatedAt={saved.capture_credential_updated_at}
          onSaved={() => void run("refresh")} />
        <Paper withBorder p="md"><Stack gap="sm">
          <Text size="sm">{t("sources.capture.windowHelper")}</Text>
          <Group align="flex-end">
            {(["start", "end"] as const).map(k => <TextField key={k} editable type="time" label={t("mirrorConfig." + k)}
              value={window[k]} onChange={e => setWindow({ ...window, [k]: e.currentTarget.value })} />)}
            <Button size="sm" variant="default" disabled={Boolean(busy)} onClick={() => run("window")}>{t("mirrorConfig.window")}</Button>
          </Group>
        </Stack></Paper>
        {identity("source")}
      </Stack></Tabs.Panel>
      <Tabs.Panel value="transport" pt="md">
        <Paper withBorder p="md" mb="md"><Stack gap="sm">
          <Group gap="sm">
            <Button size="sm" loading={busy === "transport"} disabled={Boolean(busy)}
              onClick={() => run("transport")}>{t("mirrorSetup.check.run")}</Button>
            <Text size="sm" c="dimmed">{t("mirrorSetup.check.draft")}</Text>
          </Group>
          {typeof probe === "string" ? <Text size="sm" c="red" role="alert">{probe}</Text>
            : probe && <Results key={probe.checked_at} report={probe} version={saved.connector_version} />}
        </Stack></Paper>
        <TransportPanel key={upload} options={options} saved={saved}
          editable={!locked || !saved.transport?.bootstrap_servers} values={values}
          setValues={next => { invalidate(); setValues(next); }}
          draft={draft} update={(role, change) => {
            invalidate();
            if (role === "kafka") setReuse(false);
            setDraft(prev => ({ ...prev, [role]: change(prev[role]) }));
          }}
          rotations={rotations} rotate={(role, id) => {
            invalidate();
            setRotations(prev => ({ ...prev, [role]: id }));
          }}
          reuse={reuse} setReuse={next => { invalidate(); setReuse(next); }} />
      </Tabs.Panel>
      <Tabs.Panel value="gateway" pt="md"><Stack gap="md">
        {observers.map(role => <Stack key={role} gap="xs">
          <TextField editable={!locked || !saved.endpoints?.[role]} label={t("mirrorConfig." + role) + " · HTTPS"} value={endpoints[role] ?? ""}
            onChange={e => { invalidate(); setEndpoints({ ...endpoints, [role]: e.currentTarget.value.trim() }); }} />
          {identity(role)}
        </Stack>)}
      </Stack></Tabs.Panel>
      <Tabs.Panel value="runtime" pt="md"><Stack gap="md">
        <MultiSelectField editable label={t("mirrorConfig.instances")} description={t("mirrorConfig.capacity")}
          data={Array.from(new Set([...instances, ...(status.online_instances ?? saved.online_instances)]))} value={instances}
          onChange={v => { invalidate(); setInstances(v); }} />
        <TextField editable label={t("mirrorConfig.signal")} value={signal}
          onChange={e => { invalidate(); setSignal(e.currentTarget.value); }} />
        <Text size="sm">{t("mirrorConfig.assigned")} · {status.instance ?? "—"}</Text>
      </Stack></Tabs.Panel>
      <Tabs.Panel value="verify" pt="md"><Stack gap="md">
        <Group><Button size="sm" variant="default" disabled={dirty || !saved.revision || !instances.length || Boolean(busy)}
          onClick={() => run("runtime")}>{t("mirrorConfig.runtimeCheck")}</Button>
          <Text size="sm">{t("mirrorConfig.savedOnly")}</Text></Group>
        <Text size="sm">{t("mirrorConfig.revision", { revision: saved.revision, applied: status.applied?.[0] ?? "—" })}
          {status.observed_at && <> · <Instant value={status.observed_at} /></>}</Text>
        {status.report?.transport && <Results key={status.report.transport.checked_at} report={status.report.transport} version={saved.connector_version} />}
        <SimpleGrid cols={{ base: 1, sm: 2 }}>{(["source", "target", ...observers] as const).map(k =>
          <Text key={k} size="sm">{t(k === "source" ? "mirrorSetup.source" : "mirrorConfig." + k)} · {t("mirrorSetup.check." + (status.report?.[k] ?? "unknown"))}</Text>)}</SimpleGrid>
        {metadata && <Group>
          <ConsoleLink href={"/console/catalog?source=" + encodeURIComponent(sid)}>{t("catalog.title")}</ConsoleLink>
          {(["inventory", "diagnostics"] as const).map(view =>
          <ConsoleLink key={view} href={operationsHref(view, { source_id: sid })}>{t("fleet." + view)}</ConsoleLink>)}</Group>}
      </Stack></Tabs.Panel>
    </Tabs>
    {invalid && <Text c="red" size="sm" role="alert">{t(transportIssue ?? "mirrorConfig.invalid")}</Text>}
    <Group justify="space-between">
      <Text size="sm" c="dimmed">{saved.enabled_count ? t("mirrorConfig.resume", { count: saved.enabled_count }) : t("mirrorConfig.wait")}</Text>
      <Button size="sm" disabled={!dirty || Boolean(busy) || invalid} loading={busy === "save"} onClick={() => run("save")}>{t("common.save")}</Button>
    </Group>
  </Stack>;
}
