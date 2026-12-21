"use client";

import { Badge, Button, Checkbox, Group, Paper, Stack, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useState } from "react";
import { Instant } from "@/components/display/Instant";
import { SelectField } from "@/components/form/SelectField";
import { TextField } from "@/components/form/TextField";
import { Instant as InstantValue } from "@/lib/instant";
import { copyText } from "@/lib/copy-text";
import type { CaptureTransport } from "../../sources/types";
import { AuthorityInfo, CaDialog, caLabel, type useCaOptions } from "./CaLibrary";
import { ClientFields } from "./ConnectionFields";
import { canCopyTls, endpointChanged, transportRoles, transportValidators, type CaUpdates, type Draft,
  type Fields, type Setup, type TransportRole } from "./setupModel";
import classes from "./MirrorSetup.module.css";

const fields = {
  bootstrap_servers: "KAFKA_BOOTSTRAP_SERVERS", connect_origin: "CONNECT_ORIGIN",
  connector_name: "CONNECTOR_NAME", topic_prefix: "TOPIC_PREFIX",
};
type Props = {
  options: ReturnType<typeof useCaOptions>; saved: Setup; editable: boolean;
  values: CaptureTransport; setValues: (next: CaptureTransport) => void;
  draft: Draft; update: (role: TransportRole, change: (prev?: Fields | null) => Fields | undefined | null) => void;
  rotations: CaUpdates; rotate: (role: TransportRole, ca?: string) => void;
  reuse: boolean; setReuse: (reuse: boolean) => void;
};

function Checklist({ saved }: { saved: Setup }) {
  const t = useTranslate();
  const { open } = useNotification();
  const lines = ["broker", "worker", "trust", "client", "access", ...(saved.engine === "postgresql" ? [] : ["history"]), "provider"]
    .map(k => t("mirrorGuide." + k, { version: saved.connector_version, engine: saved.engine }));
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

export function TransportPanel({ options, saved, editable, values, setValues, draft, update,
  rotations, rotate, reuse, setReuse }: Props) {
  const t = useTranslate();
  const admin = useCan({ resource: "settings", action: "edit" }).data?.can;
  const [dialog, setDialog] = useState(false);
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const kafkaCa = rotations.kafka ?? (draft.kafka === undefined ? saved.identities.kafka?.authority?.id : draft.kafka?.ca_id);
  const usingKafka = reuse && canCopyTls(draft.kafka);
  const started = Boolean(values.connect_origin || values.bootstrap_servers || transportRoles.some(role => draft[role]));
  return <Stack gap="md">
    <Checklist saved={saved} />
    <div className={classes.grid}>
      {(Object.keys(fields) as (keyof CaptureTransport)[]).map(k =>
        <TextField key={k} editable={editable} required label={t("mirrorSetup.input." + fields[k])}
          helper={t("mirrorGuide." + k)} error={(touched[k] || started) && !transportValidators[k](values)
            ? t("mirrorGuide.invalid." + k) : undefined}
          value={values[k]} onBlur={() => setTouched(prev => ({...prev, [k]: true}))}
          onChange={e => setValues({ ...values, [k]: e.currentTarget.value.trim() })} />)}
    </div>
    <Group justify="space-between" gap="xs">
      <Text size="xs" c="dimmed" w="100%">{t("mirrorGuide.lock")}</Text>
      <Text size="sm" fw={600}>{t("mirrorGuide.trustTitle")}</Text>
      <Group gap="xs">
        {options.state !== "failed" && <Button size="compact-xs" variant="subtle"
          loading={options.state === "loading"} onClick={options.refresh}>{t("mirrorCa.refresh")}</Button>}
        {admin && <Button size="compact-sm" variant="light" onClick={() => setDialog(true)}>{t("mirrorCa.import")}</Button>}
      </Group>
    </Group>
    {options.state === "failed" ? <Group><Text role="alert">{t("mirrorConfig.loadFailed")}</Text>
      <Button variant="default" onClick={options.refresh}>{t("common.retry")}</Button></Group>
      : options.state === "ready" && !options.items.length && <Text size="sm" c="dimmed">
        {t(admin ? "mirrorCa.start" : "mirrorCa.ask")}</Text>}
    <Stack gap="sm">
      {transportRoles.filter(k => k !== "history" || saved.engine !== "postgresql").map(role => {
        const summary = saved.identities[role];
        const value = draft[role];
        const changed = endpointChanged(role, saved, values);
        const rotating = rotations[role] !== undefined;
        const editing = value !== undefined || rotating;
        const copied = role === "connect" && usingKafka;
        const caId = copied ? kafkaCa : rotations[role] ?? value?.ca_id;
        const selected = options.items.find(c => c.id === caId);
        const select = (next: string) => rotating ? rotate(role, next) : update(role, prev => ({ ...prev, ca_id: next }));
        const label = t("mirrorConfig." + role);
        const expired = summary?.expires_at && (InstantValue.epochMsOf(summary.expires_at) ?? Infinity) <= Date.now();
        return <Paper key={role} role="group" aria-label={label} withBorder p="sm" radius="md">
          <Stack gap="xs">
            <Group justify="space-between" gap="xs">
              <Group gap="xs">
                <Text size="sm" fw={600}>{label} · {t("mirrorGuide.role." + role)}</Text>
                <Badge color={value === null ? "red" : editing ? "blue" : summary ? "teal" : "gray"}>
                  {t(value === null ? "mirrorConfig.clearing" : editing ? "mirrorGuide.draft"
                    : summary ? "mirrorConfig.set" : "mirrorConfig.unset")}
                </Badge>
              </Group>
              <Group gap={4}>
                {summary && !editing && !changed && <Button variant="subtle" size="compact-xs"
                  onClick={() => rotate(role, "")}>{t("mirrorCa.rotate")}</Button>}
                <Button size="compact-xs" variant="light" onClick={() => {
                  if (rotating) rotate(role);
                  else update(role, () => editing ? undefined : {});
                  if (role === "connect") setReuse(false);
                }}>{t(editing ? "mirrorConfig.undo" : summary ? "mirrorConfig.replace" : "mirrorConfig.add")}</Button>
                {summary && !editing && <Button size="compact-xs" variant="subtle" color="red"
                  onClick={() => update(role, () => null)}>{t("mirrorConfig.clear")}</Button>}
              </Group>
            </Group>
            <Text size="sm" c="dimmed">{t("mirrorGuide.help." + role, { topic: (values.topic_prefix || "<topic_prefix>") + ".schema" })}</Text>
            {summary && <Stack gap={3}>
              {summary.authority && <AuthorityInfo ca={summary.authority} />}
              <Text size="xs" c={expired ? "red" : "dimmed"} className={classes.fingerprint}>
                {["TLS", summary.client && "mTLS", summary.mechanism].filter(Boolean).join(" · ")}
                {summary.expires_at && <> · {t(expired ? "mirrorCa.expired" : "mirrorConfig.expiry")} <Instant value={summary.expires_at} /></>}
                {summary.fingerprint && <> · SHA-256 {summary.fingerprint}</>}
              </Text>
            </Stack>}
            {changed && value === undefined && <Text size="sm" c="red">{t("problems.MIRROR_REPLACE_IDENTITY")}</Text>}
            {role === "connect" && value && canCopyTls(draft.kafka) &&
              <Checkbox checked={reuse} label={t("mirrorConfig.reuse")} onChange={e => setReuse(e.currentTarget.checked)} />}
            {(rotating || value) && <>
              {rotating && <Text size="sm">{t("mirrorCa.retain")}</Text>}
              {summary && value && <Text size="sm">{t("mirrorGuide.replace")}</Text>}
              <Stack gap="xs" style={copied ? { display: "none" } : undefined}>
                <SelectField editable required searchable label={t("mirrorConfig.ca")} placeholder={t("mirrorCa.choose")}
                  data={options.items.map(ca => ({ value: ca.id, label: caLabel(ca) }))}
                  value={caId || null} onChange={id => { if (id) select(id); }}
                  error={caId && !selected && options.state === "ready" ? t("problems.MIRROR_CA_UNAVAILABLE") : undefined} />
                {role !== "kafka" && kafkaCa && options.items.some(c => c.id === kafkaCa) &&
                  <Group><Button size="compact-xs" variant="subtle" onClick={() => select(kafkaCa)}>{t("mirrorCa.useKafka")}</Button></Group>}
                {value && <Credentials role={role} value={value} update={update} />}
              </Stack>
              {selected && <AuthorityInfo ca={selected} />}
            </>}
          </Stack>
        </Paper>;
      })}
    </Stack>
    <Text size="xs" c="dimmed">{t("mirrorConfig.secretHint")}</Text>
    {admin && dialog && <CaDialog close={() => setDialog(false)}
      saved={() => { setDialog(false); options.refresh(); }} />}
  </Stack>;
}
