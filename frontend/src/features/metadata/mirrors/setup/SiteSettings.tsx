"use client";

import { Button, Group, Paper, SimpleGrid, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { TextField } from "@/components/form/TextField";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { apiClient } from "@/lib/api";
import { PemInput } from "./ConnectionFields";
import { observers, type Fields, type Site } from "./setupModel";

const url = "/mirror-setup/site";
const numeric = ["port", "connect_timeout_seconds", "timeout_ms"];
const fields = ["host", "database", ...numeric, "gateway_password", "applier_password"];

export function SiteSettings({ editable }: { editable: boolean }) {
  const [site, setSite] = useState<Site>();
  const [failed, setFailed] = useState(false);
  const t = useTranslate();
  useEffect(() => {
    const controller = new AbortController();
    apiClient<Site>(url, { signal: controller.signal }).then(setSite).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, []);
  if (!site) return <Text>{t(failed ? "mirrorConfig.loadFailed" : "common.loading")}</Text>;
  return <SiteForm key={site.revision + String(editable)} site={site} editable={editable} onSaved={setSite} />;
}

function SiteForm({ site, editable, onSaved }: {site: Site; editable: boolean; onSaved: (value: Site) => void}) {
  const t = useTranslate();
  const { open } = useNotification();
  const [draft, setDraft] = useState<Record<string, Fields>>({});
  const [busy, setBusy] = useState(false);
  function change(scope: string, key: string, value: string) {
    setDraft(prev => ({ ...prev, [scope]: { ...prev[scope], [key]: value } }));
  }
  const target = { ...site.target, ...draft.target };
  const trust = Object.fromEntries(observers.filter(role => draft[role]).map(role =>
    [role, { ...site.trust?.[role], ...draft[role] }]));
  const valid = !Object.values(draft).some(v => v.ca === "pending" || v.public_key === "pending") && (!draft.target || [...fields, "ca"].every(k => Boolean(target[k]))) &&
    Object.values(trust).every(v => v.public_key && v.kid && v.issuer && v.audience);
  async function run(test: boolean) {
    setBusy(true);
    try {
      const payload = { revision: site.revision, trust, ...(draft.target && {
        target: Object.fromEntries(Object.entries(target).map(([k, v]) => [k, numeric.includes(k) ? Number(v) : v])),
      }) };
      if (test) await apiClient(url + "/check", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      else onSaved(await apiClient<Site>(url, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      }));
      open?.({ type: "success", message: t(test ? "mirrorConfig.targetVerified" : "mirrorConfig.saved") });
    } catch (e) { presentProblemNotification(t, e); }
    finally { setBusy(false); }
  }
  return <Stack gap="md">
    <Text size="sm">{t("mirrorConfig.global")}</Text>
    <Paper withBorder p="md"><Stack gap="sm">
      <Text fw={600}>{t("mirrorConfig.target")}</Text>
      <SimpleGrid cols={{ base: 1, sm: 2 }}>
        {fields.map(k => <TextField key={k} editable={editable && !(site.target && ["host", "port", "database"].includes(k))}
          type={k.endsWith("password") ? "password" : numeric.includes(k) ? "number" : "text"}
          autoComplete="off" label={t("mirrorConfig." + k)} value={String(target[k] ?? "")}
          onChange={e => change("target", k, e.currentTarget.value)} />)}
        {editable && <PemInput label={t("mirrorConfig.ca")} onValue={v => change("target", "ca", v)} />}
      </SimpleGrid>
      {editable && <Group><Button size="sm" variant="default" disabled={!valid || busy || !target.host}
        onClick={() => run(true)}>{t("mirrorSetup.check.run")}</Button></Group>}
    </Stack></Paper>
    <Text fw={600}>{t("mirrorConfig.trust")}</Text>
    {observers.map(role => <Paper p="md" withBorder key={role}><Stack gap="xs">
      <Text size="sm" fw={600}>{t("mirrorConfig." + role)} · {t(site.trust?.[role] ? "mirrorConfig.set" : "mirrorConfig.unset")}</Text>
      <SimpleGrid cols={{ base: 1, sm: 2 }}>
        {["issuer", "audience", "kid"].map(k => <TextField key={k} editable={editable} label={t("mirrorConfig." + k)}
          value={draft[role]?.[k] ?? site.trust?.[role]?.[k] ?? ""} onChange={e => change(role, k, e.currentTarget.value)} />)}
        {editable && <PemInput label={t("mirrorConfig.publicKey")} onValue={v => change(role, "public_key", v)} />}
      </SimpleGrid>
    </Stack></Paper>)}
    {editable && <Group justify="flex-end">
      {!valid && <Text c="red" size="sm">{t("mirrorConfig.complete")}</Text>}
      <Button size="sm" loading={busy} disabled={!valid || !Object.keys(draft).length} onClick={() => run(false)}>{t("common.save")}</Button>
    </Group>}
  </Stack>;
}
