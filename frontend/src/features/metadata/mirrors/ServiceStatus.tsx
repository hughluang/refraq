"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { apiClient } from "@/lib/api";

export type MirrorProgress = {
  configured: boolean;
  sync_table_count: number;
  published_count: number;
};

type ServiceStatus = MirrorProgress & {
  loading: boolean;
  failed: boolean;
  refresh: () => void;
  changed: (configured: boolean) => void;
};

const empty: MirrorProgress = {
  configured: false, sync_table_count: 0, published_count: 0,
};

const Service = createContext<ServiceStatus>({
  ...empty, loading: true, failed: false, refresh: () => {}, changed: () => {},
});

export function useMirrorService() {
  return useContext(Service);
}

export function MirrorServiceProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState({ ...empty, loading: true, failed: false });
  const pending = useRef<AbortController | null>(null);
  const apply = useCallback((next: MirrorProgress) => {
    setStatus({
      configured: next.configured === true,
      sync_table_count: next.sync_table_count,
      published_count: next.published_count,
      loading: false,
      failed: false,
    });
  }, []);
  const changed = useCallback((configured: boolean) => {
    pending.current?.abort();
    setStatus(prev => ({ ...prev, configured, loading: false, failed: false }));
  }, []);
  const refresh = useCallback(() => {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    apiClient<MirrorProgress>("/mirror-setup/status", { signal: request.signal })
      .then(data => { if (!request.signal.aborted) apply(data); })
      .catch(() => {
        if (!request.signal.aborted) setStatus({ ...empty, loading: false, failed: true });
      });
  }, [apply]);
  useEffect(() => {
    refresh();
    window.addEventListener("focus", refresh);
    return () => { pending.current?.abort(); window.removeEventListener("focus", refresh); };
  }, [refresh]);
  return <Service.Provider value={{ ...status, changed, refresh }}>{children}</Service.Provider>;
}
