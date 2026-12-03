"use client";

import { useEffect, useId, useSyncExternalStore } from "react";

type Listener = () => void;

const sources = new Map<string, boolean>();
const listeners = new Set<Listener>();
let pendingSnapshot = false;

function publish() {
  let next = false;
  for (const pending of sources.values()) {
    if (pending) {
      next = true;
      break;
    }
  }
  if (next === pendingSnapshot) return;
  pendingSnapshot = next;
  for (const listener of listeners) listener();
}

function setNavigationPending(id: string, pending: boolean) {
  if (pending) sources.set(id, true);
  else sources.delete(id);
  publish();
}

function subscribeNavigationPending(listener: Listener) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getNavigationPending() {
  return pendingSnapshot;
}

/** Reports one navigation source. The id and cleanup stay inside this module. */
export function useReportNavigationPending(pending: boolean): void {
  const id = useId();
  useEffect(() => {
    setNavigationPending(id, pending);
    return () => setNavigationPending(id, false);
  }, [id, pending]);
}

/** True while any reported navigation source is still pending. */
export function useNavigationPending(): boolean {
  return useSyncExternalStore(
    subscribeNavigationPending,
    getNavigationPending,
    () => false,
  );
}
