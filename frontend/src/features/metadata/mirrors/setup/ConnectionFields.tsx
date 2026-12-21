"use client";

import { Badge, Button, FileInput, Group, Paper, SimpleGrid, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { TextField } from "@/components/form/TextField";
import { Instant } from "@/components/display/Instant";
import type { Fields, Identity, IdentitySummary, TransportRole } from "./setupModel";
import classes from "./MirrorSetup.module.css";

export function PemInput({ label, onValue, caOnly }: {label: string; caOnly?: boolean; onValue: (value: string) => void}) {
  const t = useTranslate();
  const request = useRef(0);
  useEffect(() => () => { request.current++; }, []);
  const [invalid, setInvalid] = useState(false);
  return <FileInput clearable accept={caOnly ? ".pem,.crt,.cer" : ".pem,.crt,.key,.cer,.pub"} label={label} placeholder={t("mirrorConfig.choose")}
    error={invalid ? t(caOnly ? "problems.MIRROR_CA_INVALID" : "mirrorConfig.badFile") : undefined}
    onChange={async file => {
      const token = ++request.current;
      onValue(file ? "pending" : "");
      setInvalid(false);
      if (!file) return;
      try {
        if (file.size > 65536) throw new Error();
        const text = await file.text();
        if (caOnly && (!text.startsWith("-----BEGIN CERTIFICATE-----") || text.includes("PRIVATE KEY"))) throw new Error();
        if (!text.startsWith("-----BEGIN ")) throw new Error();
        if (request.current === token) onValue(text);
      } catch { if (request.current === token) setInvalid(true); }
    }} />;
}

export function ClientFields({ value, change }: {
  value: Fields; change: (key: string, text: string) => void;
}) {
  const t = useTranslate();
  return <>
    {["cert", "key"].map(field =>
      <PemInput key={field} label={t("mirrorConfig." + field)} onValue={text => change(field, text)} />)}
    <TextField editable label={t("mirrorConfig.keyPassword")} type="password" autoComplete="new-password"
      value={value.key_password ?? ""} onChange={e => change("key_password", e.currentTarget.value)} />
  </>;
}

export function IdentityEditor({ role, summary, value, update }: {
  role: Exclude<Identity, TransportRole>; summary?: IdentitySummary; value?: Fields | null;
  update: (change: (previous?: Fields | null) => Fields | null | undefined) => void;
}) {
  const t = useTranslate();
  const change = (field: string, content: string) => update(previous => {
    const next = { ...previous, [field]: content };
    if (!content) delete next[field];
    return next;
  });
  const title = t("mirrorConfig." + role);
  return <Paper withBorder p="sm" radius="md" role="group" aria-label={title}>
    <Stack gap="xs">
      <Group justify="space-between">
        <Group gap="xs"><Text size="sm" fw={600}>{title}</Text>
          <Badge variant="light" color={value === null ? "red" : summary ? "teal" : "gray"}>
            {t(value === null ? "mirrorConfig.clearing" : summary ? "mirrorConfig.set" : "mirrorConfig.unset")}
          </Badge>
        </Group>
        <Group gap="xs">
          <Button size="compact-sm" variant="subtle" onClick={() => update(prev => prev === undefined ? {} : undefined)}>
            {t(value !== undefined ? "mirrorConfig.undo" : summary ? "mirrorConfig.replace" : "mirrorConfig.add")}
          </Button>
          {summary && value === undefined && <Button size="compact-sm" variant="subtle" color="red"
            onClick={() => update(() => null)}>{t("mirrorConfig.clear")}</Button>}
        </Group>
      </Group>
      {summary && <Text size="xs" c="dimmed" className={classes.fingerprint}>
        {[summary.ca && "CA", summary.client && "mTLS", summary.mechanism].filter(Boolean).join(" · ")}
        {summary.expires_at && <> · {t("mirrorConfig.expiry")} <Instant value={summary.expires_at} /></>}
        {summary.fingerprint && <span> · SHA-256 {summary.fingerprint}</span>}
      </Text>}
      {value && <SimpleGrid cols={{ base: 1, sm: 2 }}>
        <PemInput label={t("mirrorConfig.ca")} onValue={text => change("ca", text)} />
        {role !== "source" && <ClientFields value={value} change={change} />}
      </SimpleGrid>}
    </Stack>
  </Paper>;
}
