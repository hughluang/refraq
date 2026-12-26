"use client";

import { Badge, Button, Code, Group, Paper, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { apiClient } from "@/lib/api";
import type { Site } from "./setupModel";

const path = "/mirror-setup/site/agents";
const base = process.env.NEXT_PUBLIC_REFRAQ_API_BASE_URL || "/api";
type Invitation = { code: string; expires_at: string };

export function AgentPairing({ site, editable, onChange }: {
  site: Site; editable: boolean; onChange: () => void;
}) {
  const t = useTranslate();
  const [invitation, setInvitation] = useState<Invitation>();
  const [busy, setBusy] = useState(false);
  const [revoke, setRevoke] = useState(false);
  const [online, setOnline] = useState(site.agent);
  const [origin, setOrigin] = useState("");
  useEffect(() => {
    const url = new URL(base, window.location.origin);
    setOrigin(url.protocol === "https:" ? url.href.replace(/\/$/, "") : "https://<api-host>/api");
  }, []);
  useEffect(() => {
    if (!invitation) return;
    const expiry = window.setTimeout(() => setInvitation(undefined),
      Math.max(0, Date.parse(invitation.expires_at) - Date.now()));
    const request = new AbortController();
    const interval = window.setInterval(async () => {
      if (document.hidden) return;
      try {
        const next = await apiClient<Site>("/mirror-setup/site", { signal: request.signal });
        if (request.signal.aborted) return;
        setOnline(next.agent);
        if (next.agent.paired && next.agent.online) setInvitation(undefined);
      } catch (error) {
        if (!request.signal.aborted) presentProblemNotification(t, error);
      }
    }, 4000);
    return () => { request.abort(); clearTimeout(expiry); clearInterval(interval); };
  }, [invitation]);

  async function update(method: "POST" | "DELETE") {
    setBusy(true);
    setInvitation(undefined);
    onChange();
    try {
      const next = await apiClient<Invitation | undefined>(path, { method });
      setInvitation(next);
      setOnline({ paired: false, online: false });
      setRevoke(false);
    } catch (e) { presentProblemNotification(t, e); }
    finally { setBusy(false); }
  }
  return <Paper withBorder p="md" component="section" aria-label={t("cdc.agentTitle")}>
    <Stack gap="sm">
      <Group justify="space-between">
        <Text fw={600}>{t("cdc.agentTitle")}</Text>
        <Badge color={online.online ? "teal" : "gray"}>
          {t(online.online ? "cdc.online" : online.paired ? "cdc.offline" : "cdc.unpaired")}
        </Badge>
      </Group>
      <Text size="sm" c="dimmed">{t("cdc.agentHelp")}</Text>
      {editable && <>
        <Text size="sm">{t("cdc.agentInstructions")}</Text>
        <Code block style={{ whiteSpace: "pre-wrap" }}>python3 cdc_agent.py --url {origin} --directory /etc/connect/secrets/refraq</Code>
        <Group>
          <Button component="a" variant="default" size="sm" download="cdc_agent.py"
            href={base.replace(/\/$/, "") + path + "/script"}>{t("cdc.download")}</Button>
          {online.paired
            ? <Button size="sm" variant="subtle" color="red" disabled={busy} onClick={() => setRevoke(true)}>{t("cdc.revoke")}</Button>
            : <Button size="sm" variant="light" loading={busy} onClick={() => void update("POST")}>
              {t(invitation ? "cdc.regenerate" : "cdc.pair")}
            </Button>}
        </Group>
        {invitation && <Stack gap={4} role="status">
          <Text size="sm">{t("cdc.codeHint")} · {t("mirrorConfig.expiry")} <Instant value={invitation.expires_at} /></Text>
          <Code block style={{ userSelect: "all" }}>{invitation.code}</Code>
        </Stack>}
        <ConfirmActionModal opened={revoke} title={t("cdc.revoke")} body={t("cdc.revokeWarning")} loading={busy}
          onClose={() => setRevoke(false)} onConfirm={() => void update("DELETE")} confirmColor="red" />
      </>}
    </Stack>
  </Paper>;
}
