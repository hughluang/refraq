"use client";

import { useTranslate } from "@refinedev/core";
import { useEffect, useEffectEvent, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { userAttributeLabel } from "@/features/identity/subjectLabel";
import { loadUserLabels } from "@/features/identity/users/api";
import { useSessionStore } from "@/providers/session-store";

export function useDirectoryViewer() {
  return useSessionStore(state =>
    state.user?.permissions.includes("users:read") ? state.user.id : null,
  );
}

export function useUserLabels(ids: readonly string[], owner: object) {
  const t = useTranslate();
  const viewer = useDirectoryViewer();
  const key = viewer && ids.length ? JSON.stringify([...new Set(ids)]) : null;
  const [result, setResult] = useState<{
    owner: object;
    viewer: string;
    key: string;
    labels: Map<string, string>;
  } | null>(null);
  const reportFailure = useEffectEvent((error: unknown, onRetry: () => void) => {
    presentProblemNotification(t, error, { onRetry });
  });

  useEffect(() => {
    if (!viewer || !key) {
      setResult(null);
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    const labels = new Map<string, string>();
    const resolve = async (pending: string[]) => {
      const { found, errors } = await loadUserLabels(pending, signal);
      if (signal.aborted) return;
      for (const [id, user] of found) labels.set(id, userAttributeLabel(user));
      setResult({ owner, viewer, key, labels: new Map(labels) });
      if (errors.size) {
        reportFailure(errors.values().next().value, () => void resolve([...errors.keys()]));
      }
    };
    void resolve(JSON.parse(key));
    return () => controller.abort();
  }, [owner, viewer, key]);

  return result?.viewer === viewer && result.owner === owner && result.key === key
    ? result.labels : undefined;
}
