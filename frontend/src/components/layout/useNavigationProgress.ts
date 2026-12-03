"use client";

import { nprogress } from "@mantine/nprogress";
import { useEffect } from "react";

import { useNavigationPending } from "@/components/navigation/navigationPending";
import { NAV_PENDING_DELAY_MS } from "@/theme/tokens";

export function useNavigationProgress() {
  const pending = useNavigationPending();

  useEffect(() => {
    if (!pending) {
      nprogress.complete();
      return;
    }
    const timer = window.setTimeout(() => {
      nprogress.start();
    }, NAV_PENDING_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [pending]);
}
