"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { apiClient } from "@/lib/api";

type ServiceStatus = {
  enabled: boolean;
  loading: boolean;
  failed: boolean;
  refresh: () => void;
  changed: (enabled: boolean) => void;
};

const Service = createContext<ServiceStatus>({
  enabled: false, loading: true, failed: false, refresh: () => {}, changed: () => {},
});

export function useMirrorService() {
  return useContext(Service);
}

export function MirrorServiceProvider({ children, reloadNavigation }: {
  children: ReactNode; reloadNavigation: () => void;
}) {
  const [status, setStatus] = useState({ enabled: false, loading: true, failed: false });
  const last = useRef<boolean | null>(null);
  const pending = useRef<AbortController | null>(null);
  const changed = useCallback((enabled: boolean) => {
    pending.current?.abort();
    if (last.current !== null && last.current !== enabled) reloadNavigation();
    last.current = enabled;
    setStatus({ enabled, loading: false, failed: false });
  }, [reloadNavigation]);
  const refresh = useCallback(() => {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    apiClient<{ enabled: boolean }>("/mirror-setup/status", { signal: request.signal })
      .then(data => { if (!request.signal.aborted) changed(data.enabled === true); })
      .catch(() => {
        if (!request.signal.aborted) setStatus({ enabled: false, loading: false, failed: true });
      });
  }, [changed]);
  useEffect(() => {
    refresh();
    window.addEventListener("focus", refresh);
    return () => { pending.current?.abort(); window.removeEventListener("focus", refresh); };
  }, [refresh]);
  return <Service.Provider value={{ ...status, changed, refresh }}>{children}</Service.Provider>;
}
