"use client";

import { Button, Group, Paper, Stack, Text } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { ListPager } from "@/components/display/ListPager";
import { Instant } from "@/components/display/Instant";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { FormDialog } from "@/components/form/FormDialog";
import { TextField } from "@/components/form/TextField";
import { apiClient } from "@/lib/api";
import { PemInput } from "./ConnectionFields";
import type { Authority } from "./setupModel";
import classes from "./MirrorSetup.module.css";

const library = "/mirror-setup/cas";
type Page<T> = { items: T[]; total: number };
type Usage = { source_id: string; name: string; role: string };

function shortFingerprint(ca: Authority) {
  const fingerprint = ca.certificates.length === 1 ? ca.certificates[0].fingerprint : ca.id;
  return fingerprint.slice(0, 12);
}

export function caLabel(ca: Authority) {
  return ca.name + " · " + shortFingerprint(ca);
}

export function AuthorityInfo({ ca, compact }: { ca: Authority; compact?: boolean }) {
  const t = useTranslate();
  return <Text size="xs" c={!ca.enabled || ca.expired ? "red" : "dimmed"}>
    {compact ? shortFingerprint(ca) : caLabel(ca)} · {t("mirrorConfig.expiry")} <Instant value={ca.expires_at} />
    {ca.expired && " · " + t("mirrorCa.expired")}
    {!ca.enabled && " · " + t("mirrorCa.disabled")}
  </Text>;
}

export function useCaOptions(source: string, active: boolean) {
  const [items, setItems] = useState<Authority[]>([]);
  const [state, setState] = useState<"loading" | "failed" | "ready">("loading");
  const [reload, setReload] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      setState("loading");
      const results: Authority[] = [];
      while (!signal.aborted) {
        const page = await apiClient<Page<Authority>>(source + library + "?limit=100&offset=" + results.length, { signal });
        if (signal.aborted) return;
        results.push(...page.items);
        if (!page.items.length || results.length >= page.total) break;
      }
      if (!signal.aborted) {
        setItems([...new Map(results.map(ca => [ca.id, ca])).values()].filter(ca => ca.enabled && !ca.expired));
        setState("ready");
      }
    }
    void load().catch(() => { if (!signal.aborted) setState("failed"); });
    return () => controller.abort();
  }, [source, active, reload]);
  return { items, state, refresh: () => setReload(n => n + 1) };
}

export function CaDialog({ current, close, saved }: {
  current?: Authority; close: () => void; saved: (ca: Authority) => void;
}) {
  const t = useTranslate();
  const { open } = useNotification();
  const [name, setName] = useState(current?.name ?? "");
  const [pem, setPem] = useState("");
  const [busy, setBusy] = useState(false);
  const dirty = name !== (current?.name ?? "") || Boolean(pem);
  const valid = dirty && name.trim() && (current || pem.startsWith("-----BEGIN CERTIFICATE-----"));
  async function submit() {
    if (!valid || busy) return;
    setBusy(true);
    try {
      const result = await apiClient<Authority>(library + (current ? "/" + current.id : ""), {
        method: current ? "PATCH" : "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(current ? { name: name.trim(), revision: current.revision, enabled: current.enabled }
          : { name: name.trim(), pem }),
      });
      saved(result);
      open?.({ type: "success", message: t("mirrorCa.saved") });
    } catch (e) { presentProblemNotification(t, e); }
    finally { setBusy(false); }
  }
  return <FormDialog opened onClose={close} title={t(current ? "mirrorCa.rename" : "mirrorCa.import")}
    dirty={dirty} submitting={busy} submitDisabled={!valid} submitLabel={t(current ? "common.save" : "mirrorCa.import")}
    onSubmit={submit}>
    <TextField editable required label={t("mirrorCa.name")} value={name} maxLength={128}
      onChange={e => setName(e.currentTarget.value)} />
    {!current && <>
      <Text size="sm">{t("mirrorCa.importHint")}</Text>
      <PemInput label={t("mirrorConfig.ca")} onValue={setPem} caOnly />
    </>}
  </FormDialog>;
}

function usePage<T>(url: string, page: number, reload: number) {
  const [data, setData] = useState<Page<T>>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setError(false);
    setData(undefined);
    apiClient<Page<T>>(url + (url.includes("?") ? "&" : "?") + "limit=10&offset=" + (page - 1) * 10,
      { signal: controller.signal }).then(result => {
        if (!controller.signal.aborted) setData(result);
      }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [url, page, reload]);
  return { data, error };
}

function References({ id }: { id: string }) {
  const t = useTranslate();
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const { data, error } = usePage<Usage>(library + "/" + id + "/usage", page, reload);
  return <Stack gap={4}>
    <Text size="sm" fw={500}>{t("mirrorCa.usage")}</Text>
    {error ? <Button variant="subtle" onClick={() => setReload(n => n + 1)}>{t("common.retry")}</Button>
      : !data ? <Text size="sm">{t("common.loading")}</Text>
      : !data.total ? <Text size="sm" c="dimmed">{t("mirrorCa.noUsage")}</Text>
      : data.items.map(item => <Text size="sm" key={item.source_id + item.role}>
        {item.name} · {t("mirrorConfig." + item.role)}
      </Text>)}
    {data && data.total > 10 && <ListPager page={page} pageSize={10} total={data.total} onChange={setPage} />}
  </Stack>;
}

export function CaLibrary({ editable, onChange }: { editable: boolean; onChange?: () => void }) {
  const t = useTranslate();
  const { open } = useNotification();
  const [dialog, setDialog] = useState<Authority | "new">();
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState("");
  const [reload, setReload] = useState(0);
  const [saving, setSaving] = useState("");
  const { data, error } = usePage<Authority>(library + "?q=" + encodeURIComponent(query), page, reload);
  async function toggle(ca: Authority) {
    setSaving(ca.id);
    try {
      await apiClient(library + "/" + ca.id, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: ca.name, revision: ca.revision, enabled: !ca.enabled }),
      });
      setReload(n => n + 1);
      onChange?.();
      open?.({ type: "success", message: t("mirrorCa.saved") });
    } catch (e) { presentProblemNotification(t, e); }
    finally { setSaving(""); }
  }
  return <Paper withBorder p="md" component="section" aria-label={t("mirrorCa.title")}>
    <Stack gap="sm">
      <Group justify="space-between">
        <Text fw={600}>{t("mirrorCa.title")}</Text>
        {editable && <Button size="xs" variant="light" onClick={() => setDialog("new")}>{t("mirrorCa.import")}</Button>}
      </Group>
      <Text size="sm" c="dimmed">{t("mirrorCa.hint")}</Text>
      <TextField editable bare aria-label={t("mirrorCa.search")} placeholder={t("mirrorCa.search")} value={query}
        onChange={e => { setPage(1); setQuery(e.currentTarget.value); }} />
      {error ? <Button variant="default" onClick={() => setReload(n => n + 1)}>{t("common.retry")}</Button>
        : !data ? <Text>{t("common.loading")}</Text>
        : !data.total ? <Text size="sm">{t("mirrorCa.empty")}</Text>
        : data.items.map(ca => <details className={classes.caDetails} key={ca.id} open={expanded === ca.id}
          onToggle={e => { if (e.currentTarget.open) setExpanded(ca.id); else setExpanded(id => id === ca.id ? "" : id); }}>
          <summary>{ca.name} · {t(ca.enabled ? "mirrorCa.enabled" : "mirrorCa.disabled")}
            <AuthorityInfo ca={ca} compact />
          </summary>
          <Stack gap="xs" pt="sm">
            {ca.certificates.map(cert => <Text size="xs" key={cert.fingerprint} className={classes.fingerprint}>
              {t("mirrorCa.subject")} {cert.subject}<br />{t("mirrorCa.issuer")} {cert.issuer}<br />
              SHA-256 {cert.fingerprint}<br />{t("mirrorConfig.expiry")} <Instant value={cert.expires_at} />
            </Text>)}
            {expanded === ca.id && <References id={ca.id} />}
            {editable && <Group>
              <Button variant="default" size="xs" onClick={() => setDialog(ca)}>{t("mirrorCa.rename")}</Button>
              <Button variant="light" color={ca.enabled ? "red" : "blue"} size="xs" loading={saving === ca.id}
                disabled={Boolean(saving) || (!ca.enabled && ca.expired)} onClick={() => toggle(ca)}>
                {t(ca.enabled ? "mirrorCa.disable" : "mirrorCa.enable")}
              </Button>
            </Group>}
          </Stack>
        </details>)}
      {data && data.total > 10 && <ListPager page={page} pageSize={10} total={data.total} onChange={setPage} />}
      {editable && dialog && <CaDialog current={dialog === "new" ? undefined : dialog} close={() => setDialog(undefined)}
        saved={() => { setDialog(undefined); setQuery(""); setPage(1); setReload(n => n + 1); onChange?.(); }} />}
    </Stack>
  </Paper>;
}
