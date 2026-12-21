"use client";

import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState } from "react";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { patchSource } from "@/features/metadata/sources/api/sources";
import type { CaptureTransport } from "@/features/metadata/sources/types";
import { useSessionStore } from "@/providers/session-store";
import { acceptedSite, type SetupGuide } from "./setupModel";

type Values = Record<string, string>;
type Loaded = { id: string; transport: CaptureTransport | null };

function fields(value: CaptureTransport): Values {
  return {
    KAFKA_BOOTSTRAP_SERVERS: value.bootstrap_servers, CONNECT_ORIGIN: value.connect_origin,
    CONNECTOR_NAME: value.connector_name, TOPIC_PREFIX: value.topic_prefix,
  };
}

function payload(site: Values): CaptureTransport | null {
  const { KAFKA_BOOTSTRAP_SERVERS, CONNECT_ORIGIN, CONNECTOR_NAME, TOPIC_PREFIX } = site;
  if (!KAFKA_BOOTSTRAP_SERVERS || !CONNECT_ORIGIN || !CONNECTOR_NAME || !TOPIC_PREFIX) return null;
  return {
    bootstrap_servers: KAFKA_BOOTSTRAP_SERVERS, connect_origin: CONNECT_ORIGIN.replace(/\/$/, ""),
    connector_name: CONNECTOR_NAME, topic_prefix: TOPIC_PREFIX,
  };
}

// Recover the previous browser-only values as an unsaved draft. Never upload them automatically.
function legacyDraft(key: string, guide: SetupGuide) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? payload(acceptedSite(guide, JSON.parse(raw))) : null;
  } catch {
    return null;
  }
}

export function useSetupValues(guide: SetupGuide | null, sourceId: string, source: Loaded | null) {
  const t = useTranslate();
  const { open } = useNotification();
  const userId = useSessionStore(state => state.user?.id);
  const legacyKey = userId && sourceId ? `refraq.mirrorSetup.transport.${encodeURIComponent(userId)}:${encodeURIComponent(sourceId)}` : null;
  const [values, setValues] = useState<Values>({});
  const [saved, setSaved] = useState<CaptureTransport | null>(null);
  const [saving, setSaving] = useState(false);
  const scope = useRef({ key: "", active: true, initialized: false });

  useEffect(() => {
    const previous = scope.current.key;
    const request = { key: sourceId, active: true, initialized: false };
    scope.current = request;
    setSaving(false);
    setSaved(null);
    if (previous) {
      setValues(({ KAFKA_BOOTSTRAP_SERVERS, CONNECT_ORIGIN, CONNECTOR_NAME, TOPIC_PREFIX, ...other }) => other);
    }
    return () => { request.active = false; };
  }, [sourceId, userId]);

  useEffect(() => {
    if (!guide || !source || source.id !== sourceId || scope.current.initialized) return;
    // A capture credential refresh for this Source must preserve transport edits.
    scope.current.initialized = true;
    setSaved(source.transport);
    const initial = source.transport ?? (legacyKey && legacyDraft(legacyKey, guide));
    if (initial) setValues(current => ({ ...current, ...fields(initial) }));
  }, [guide, source, sourceId, legacyKey]);

  const site = guide ? acceptedSite(guide, values) : {};
  const current = payload(site);
  const unchanged = !!current && !!saved &&
    current.bootstrap_servers === saved.bootstrap_servers && current.connect_origin === saved.connect_origin &&
    current.connector_name === saved.connector_name && current.topic_prefix === saved.topic_prefix;

  async function save() {
    if (!current || source?.id !== sourceId || saving) return;
    const request = scope.current;
    setSaving(true);
    try {
      const response = await patchSource(sourceId, { capture_transport: current });
      if (!request.active) return;
      const stored = response.source.capture_transport;
      if (!stored) {
        open?.({ type: "error", message: t("mirrorSetup.transport.saveFailed") });
        return;
      }
      setSaved(stored);
      if (legacyKey) {
        try { localStorage.removeItem(legacyKey); } catch { /* The API has already saved the values. */ }
      }
      open?.({ type: "success", message: t("mirrorSetup.transport.saved") });
    } catch (error) {
      if (request.active) presentProblemNotification(t, error);
    } finally {
      if (request.active) setSaving(false);
    }
  }

  return { values, setValues, site, transport: { current, unchanged, saving, save } };
}
