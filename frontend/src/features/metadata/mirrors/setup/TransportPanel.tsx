"use client";

import { Badge, Button, Checkbox, Group, Paper, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useState } from "react";
import { Instant } from "@/components/display/Instant";
import { SelectField } from "@/components/form/SelectField";
import { TextField } from "@/components/form/TextField";
import { Instant as InstantValue } from "@/lib/instant";
import { copyText } from "@/lib/copy-text";
import { AuthorityInfo, caLabel, type useCaOptions } from "./CaLibrary";
import { ClientFields, PemInput } from "./ConnectionFields";
import { canCopyTls, endpointChanged, transportRoles, validOrigin, validBrokers, type Addresses, type Draft,
  type Fields, type Site, type TransportRole } from "./setupModel";
import type { NodeKey } from "./ServiceMap";
import classes from "./MirrorSetup.module.css";

const fields = {
  bootstrap_servers: "KAFKA_BOOTSTRAP_SERVERS", connect_origin: "CONNECT_ORIGIN",
};
type Props = {
  active: NodeKey; historyOpen: boolean;
  options: ReturnType<typeof useCaOptions>; saved: Site; editable: boolean;
  values: Addresses; setValues: (next: Addresses) => void;
  draft: Draft; update: (role: TransportRole, change: (prev?: Fields | null) => Fields | undefined | null) => void;
  reuse: boolean; setReuse: (reuse: boolean) => void;
};

export function Checklist({ active, version }: { active: "kafka" | "connect"; version: string }) {
  const t = useTranslate();
  const { open } = useNotification();
  const topics = {
    kafka: ["broker", "trust", "client", "access", "history"],
    connect: ["worker", "trust", "client", "rest", "provider"],
  };
  const lines = topics[active].map(k => t("mirrorGuide." + k, { version }));
  async function copy() {
    try {
      await copyText(lines.map((line, i) => (i + 1) + ". " + line).join("\n"));
      open?.({ type: "success", message: t("mirrorGuide.copied") });
    } catch { open?.({ type: "error", message: t("mirrorGuide.copyFailed") }); }
  }
  return <details className={classes.guide}>
    <summary>{t("mirrorGuide.title")}</summary>
    <ol>{lines.map(line => <li key={line}>{line}</li>)}</ol>
    <Button size="xs" variant="light" onClick={copy}>{t("mirrorGuide.copy")}</Button>
  </details>;
}

function Credentials({ role, value, update }: Pick<Props, "update"> & { role: TransportRole; value: Fields }) {
  const t = useTranslate();
  const mtls = role === "connect" || "cert" in value;
  function change(key: string, text: string) {
    update(role, previous => {
      const next = { ...previous, [key]: text };
      if (!text && key !== "cert") delete next[key];
      if (key === "key") delete next.key_password;
      if (key === "mechanism" && !text) { delete next.username; delete next.password; }
      return next;
    });
  }
  return <>
    {role !== "connect" && <Checkbox label={t("mirrorGuide.mtls")} checked={mtls}
      onChange={e => {
        if (!e.currentTarget.checked) update(role, prev => {
          const next = { ...prev };
          delete next.cert; delete next.key; delete next.key_password;
          return next;
        });
        else change("cert", "");
      }} />}
    {mtls && <div className={classes.grid}>
      <ClientFields value={value} change={change} />
    </div>}
    {role === "kafka" && <div className={classes.grid}>
      <SelectField editable clearable label={t("mirrorConfig.sasl")} data={["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]}
        value={value.mechanism ?? null} onChange={v => change("mechanism", v ?? "")} />
      {value.mechanism && ["username", "password"].map(k => <TextField key={k} editable required
        label={t("mirrorConfig." + k)} type={k === "password" ? "password" : "text"} autoComplete="off"
        value={value[k] ?? ""} onChange={e => change(k, e.currentTarget.value)} />)}
    </div>}
  </>;
}

export function TransportPanel({ active, historyOpen, options, saved, editable, values, setValues, draft, update, reuse, setReuse }: Props) {
  const t = useTranslate();
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [upload, setUpload] = useState<Partial<Record<TransportRole, boolean>>>({});
  const kafkaCa = draft.kafka === undefined ? saved.identities.kafka?.authority?.id : draft.kafka?.ca_id;
  const usingKafka = reuse && canCopyTls(draft.kafka);
  return <Stack gap="md">
    <div>
      {(Object.keys(fields) as (keyof Addresses)[]).map(k =>
        <div key={k} hidden={active !== (k === "connect_origin" ? "connect" : "kafka")}>
        <TextField editable={editable && !saved.configured && !saved.bound} required label={t("mirrorSetup.input." + fields[k])}
          helper={t("mirrorGuide." + k)} error={touched[k] && values[k] && !(k === "connect_origin" ? validOrigin(values[k]) : validBrokers(values[k]))
            ? t("mirrorGuide.invalid." + k) : undefined}
          value={values[k]} onBlur={() => setTouched(prev => ({...prev, [k]: true}))}
          onChange={e => setValues({ ...values, [k]: e.currentTarget.value.trim() })} /></div>)}
    </div>
    {options.state === "failed" && <Group><Text role="alert">{t("mirrorConfig.loadFailed")}</Text>
      <Button variant="default" onClick={options.refresh}>{t("common.retry")}</Button></Group>}
    <Stack gap="sm">
      {transportRoles.map(role => {
        const summary = saved.identities[role];
        const creating = editable && role === "connect" && !summary && draft.connect === undefined;
        const value: Fields | null | undefined = creating ? {} : draft[role];
        const changed = endpointChanged(role, saved, values);
        const editing = draft[role] !== undefined;
        const copied = role === "connect" && usingKafka;
        const caId = copied ? kafkaCa : value?.ca_id;
        const selected = options.items.find(c => c.id === caId);
        const uploading = upload[role] ?? (!options.items.length && !caId);
        function select(next?: string, pem?: string) {
          update(role, prev => {
            const value = { ...prev };
            delete value.ca; delete value.ca_id;
            if (next) value.ca_id = next;
            if (pem) value.ca = pem;
            return value;
          });
        }
        const label = t("mirrorConfig." + role);
        const expired = summary?.expires_at && (InstantValue.epochMsOf(summary.expires_at) ?? Infinity) <= Date.now();
        const history = role === "history";
        const sasl = draft.kafka === undefined || draft.kafka?.rotate ? saved.identities.kafka?.mechanism : draft.kafka?.mechanism;
        const content = <Paper role="group" aria-label={label} withBorder p="sm" radius="md">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Group gap="xs">
                <Text size="sm" fw={600}>{label} · {t("mirrorGuide.role." + role)}</Text>
                <Badge color={value === null ? "red" : editing ? "blue" : summary ? "teal" : "gray"}>
                  {t(value === null ? "mirrorConfig.clearing" : editing ? "mirrorGuide.draft"
                    : summary ? "mirrorConfig.set" : role === "history" ? "cdc.inherit" : role === "kafka" ? "cdc.systemTrust" : "mirrorConfig.unset")}
                </Badge>
              </Group>
              {editable && !creating && <Group gap={4}>
                <Button size="compact-xs" variant="light" onClick={() => {
                  update(role, () => editing ? undefined : {});
                  if (role === "connect") setReuse(false);
                }}>{t(editing ? "mirrorConfig.undo" : summary ? "mirrorConfig.replace" : "mirrorConfig.add")}</Button>
                {summary && !editing && !changed && <Button size="compact-xs" variant="default"
                  onClick={() => update(role, () => ({ rotate: "ca" }))}>{t("cdc.rotateCa")}</Button>}
                {summary && !editing && <Button size="compact-xs" variant="subtle" color="red"
                  onClick={() => update(role, () => null)}>{t("mirrorConfig.clear")}</Button>}
              </Group>}
            </Group>
            <Text size="sm" c="dimmed">{t("mirrorGuide.help." + role)}</Text>
            {summary && <Stack gap={3}>
              {summary.authority && <AuthorityInfo ca={summary.authority} />}
              <Text size="xs" c={expired ? "red" : "dimmed"} className={classes.fingerprint}>
                {["TLS", summary.client && "mTLS", summary.mechanism].filter(Boolean).join(" · ")}
                {summary.expires_at && <> · {t(expired ? "mirrorCa.expired" : "mirrorConfig.expiry")} <Instant value={summary.expires_at} /></>}
                {summary.fingerprint && <> · SHA-256 {summary.fingerprint}</>}
              </Text>
            </Stack>}
            {changed && value === undefined && <Text size="sm" c="red">{t("problems.MIRROR_REPLACE_IDENTITY")}</Text>}
            {role === "connect" && value && !value.rotate && canCopyTls(draft.kafka) &&
              <Checkbox checked={reuse} label={t("mirrorConfig.reuse")} onChange={e => setReuse(e.currentTarget.checked)} />}
            {value && <>
              {summary && value && <Text size="sm">{t(value.rotate ? "cdc.rotateHelp" : "mirrorGuide.replace")}</Text>}
              <Stack gap="xs" style={copied ? { display: "none" } : undefined}>
                {uploading ? <PemInput label={t("mirrorConfig.ca")} caOnly onValue={pem => select(undefined, pem)} />
                  : <SelectField editable required searchable label={t("mirrorConfig.ca")} placeholder={t("mirrorCa.choose")}
                  data={options.items.map(ca => ({ value: ca.id, label: caLabel(ca) }))}
                  value={caId || null} onChange={id => { if (id) select(id); }}
                  error={caId && !selected && options.state === "ready" ? t("problems.MIRROR_CA_UNAVAILABLE") : undefined} />}
                {options.items.length > 0 && <Button w="fit-content" variant="subtle" size="compact-xs" onClick={() => {
                  select(); setUpload(p => ({ ...p, [role]: !uploading }));
                }}>{t(uploading ? "mirrorCa.choose" : "cdc.upload")}</Button>}
                {role !== "kafka" && kafkaCa && options.items.some(c => c.id === kafkaCa) &&
                  <Group><Button size="compact-xs" variant="subtle" onClick={() => { setUpload(p => ({ ...p, [role]: false })); select(kafkaCa); }}>{t("mirrorCa.useKafka")}</Button></Group>}
                {!value.rotate && <Credentials role={role} value={value} update={update} />}
              </Stack>
              {selected && <AuthorityInfo ca={selected} />}
            </>}
          </Stack>
        </Paper>;
        return <div key={role} hidden={active !== (history ? "kafka" : role)}>
          {history ? <>
            {sasl && !(editing ? value : summary) && <Text size="sm" c="orange">{t("cdc.historyWarning")}</Text>}
            <details className={classes.caDetails} open={historyOpen}>
              <summary>{label} · {t(editing ? value ? "mirrorGuide.draft" : "cdc.inherit" : summary ? "mirrorConfig.set" : "cdc.inherit")}</summary>
              {content}
            </details>
          </> : content}
        </div>;
      })}
    </Stack>
    {draft[active === "connect" ? "connect" : "kafka"] && <Text size="xs" c="dimmed">{t("mirrorConfig.secretHint")}</Text>}
  </Stack>;
}
