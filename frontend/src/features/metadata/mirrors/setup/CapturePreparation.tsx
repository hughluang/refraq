"use client";

import { Button, Code, Group, Paper, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { TextField } from "@/components/form/TextField";
import { apiClient } from "@/lib/api";
import { problemMessage } from "@/lib/problem";

type Plan = {
  status: "ready" | "preview" | "blocked" | "applied";
  confirmation: string | null;
  actions: string[];
  impacts?: string[];
  table_count?: number;
  guidance: string[];
};

export function CapturePreparation({ sid, tables, onApplied, canCreate, hasCredential, readyAction }: {
  sid: string; tables: string[]; onApplied: () => void; canCreate: boolean; hasCredential: boolean; readyAction: ReactNode;
}) {
  const t = useTranslate();
  const [plan, setPlan] = useState<Plan>();
  const [error, setError] = useState("");
  const [admin, setAdmin] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  function clearCredentials() {
    setUsername("");
    setPassword("");
    setAdmin(false);
  }
  async function prepare(authorized = false, confirm?: string) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setPlan(undefined);
    setError("");
    try {
      const result = await apiClient<Plan>("/sources/" + encodeURIComponent(sid) + "/capture-prepare", {
        method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tables, ...(authorized && { admin_username: username, admin_password: password }), confirm }),
      });
      if (controller.signal.aborted) return;
      if (result.status === "applied") {
        clearCredentials();
        onApplied();
      } else {
        if (result.status === "ready") clearCredentials();
        setPlan(result);
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(problemMessage(t, e, t("problems.unknown")));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  // A selection is immutable while the drawer is open. Only an explicit confirmation may write.
  useEffect(() => {
    if (hasCredential) void prepare();
    return () => pending.current?.abort();
  }, []);
  if (plan?.status === "ready" && hasCredential) return <Group justify="space-between">
    <Text size="sm" c="teal">{t("cdc.sourceReady")}</Text>
    {readyAction}
  </Group>;
  if (!canCreate && !hasCredential) return <Text size="sm">{t("cdc.oracleLogin")}</Text>;
  return <Paper withBorder p="md"><Stack gap="sm">
    <Text fw={600}>{t("cdc.prepare")}</Text>
    <Text size="sm">{t("cdc.prepareHelp")}</Text>
    {busy && <Text role="status">{t("common.loading")}</Text>}
    {error && <Text c="red" role="alert">{error}</Text>}
    {plan && <>
      {plan.guidance.map((item, i) => <Text key={i} size="sm">{item}</Text>)}
      {plan.actions.length > 0 && <>
        <Text size="sm" fw={500}>{t("cdc.changes", { count: plan.actions.length })}</Text>
        {plan.table_count != null && plan.table_count > tables.length &&
          <Text size="sm">{t("cdc.sharedScope", { count: plan.table_count })}</Text>}
        {plan.impacts?.map(impact => <Text size="sm" key={impact}>• {t("cdc.impact." + impact)}</Text>)}
        <details>
          <summary>{t("cdc.dba")}</summary>
          <Code block style={{ whiteSpace: "pre-wrap" }}>{plan.actions.join("\n")}</Code>
        </details>
      </>}
    </>}
    {!admin ? <Group>
      {hasCredential && plan?.status === "preview" && plan.confirmation &&
        <Button size="sm" disabled={busy} onClick={() => void prepare(false, plan.confirmation!)}>{t("cdc.apply")}</Button>}
      {hasCredential && <Button variant="default" size="sm" disabled={busy} onClick={() => void prepare()}>{t("cdc.recheck")}</Button>}
      <Button variant="light" size="sm" disabled={busy} onClick={() => { setPlan(undefined); setAdmin(true); }}>
        {t("cdc.admin")}
      </Button>
    </Group> : <>
      <Text size="sm">{t("cdc.adminHelp")}</Text>
      <TextField editable required autoComplete="off" label={t("cdc.adminUser")} value={username}
        onChange={e => { setUsername(e.currentTarget.value); setPlan(undefined); pending.current?.abort(); setBusy(false); }} />
      <TextField editable required type="password" autoComplete="new-password" label={t("cdc.adminPassword")} value={password}
        onChange={e => { setPassword(e.currentTarget.value); setPlan(undefined); pending.current?.abort(); setBusy(false); }} />
      <Group>
        {plan?.status === "preview" && plan.confirmation
          ? <Button color="orange" size="sm" disabled={busy} onClick={() => void prepare(true, plan.confirmation!)}>
            {t("cdc.apply")}
          </Button>
          : <Button size="sm" variant="light" disabled={!username || !password || busy}
            onClick={() => void prepare(true)}>{t("cdc.review")}</Button>}
        <Button size="sm" variant="subtle" disabled={busy} onClick={() => { clearCredentials(); setPlan(undefined); if (hasCredential) void prepare(); }}>
          {t("common.cancel")}
        </Button>
      </Group>
    </>}
  </Stack></Paper>;
}
