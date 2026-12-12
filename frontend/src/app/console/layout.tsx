"use client";

import { useIsAuthenticated } from "@refinedev/core";
import { useEffect, type ReactNode } from "react";

import { PageCanAccess } from "@/components/access/PageCanAccess";
import { ConsoleShell } from "@/components/layout/ConsoleShell";
import { LeaveGuardProvider } from "@/components/navigation/leaveGuard";
import { ModuleIdentityGate } from "@/features/console/module-identity";
import { ChangeLogDraftProvider } from "@/features/entities/definitions/changeLogDraft";

/**
 * Renders ConsoleShell unless check has confirmed unauthenticated.
 * Relies on authProvider.check() resolving without awaiting /auth/me so
 * Refine Authenticated does not flash a full-page loader over the shell.
 */
export default function ConsoleLayout({ children }: { children: ReactNode }) {
  const { data, isFetching } = useIsAuthenticated();

  const denied = !isFetching && data !== undefined && !data.authenticated;

  useEffect(() => {
    if (!denied) return;
    window.location.assign(data.redirectTo ?? "/login");
  }, [data, denied]);

  if (denied) {
    return null;
  }

  return (
    <LeaveGuardProvider>
      <ConsoleShell>
        <ModuleIdentityGate>
          <ChangeLogDraftProvider>
            <PageCanAccess>{children}</PageCanAccess>
          </ChangeLogDraftProvider>
        </ModuleIdentityGate>
      </ConsoleShell>
    </LeaveGuardProvider>
  );
}
