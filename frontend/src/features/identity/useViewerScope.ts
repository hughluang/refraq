"use client";

import { useSessionStore } from "@/providers/session-store";

/** Invalidate directory-backed display state on a viewer or permission change. */
export function useViewerScope() {
  return useSessionStore(state => JSON.stringify([state.user?.id, state.user?.permissions]));
}
