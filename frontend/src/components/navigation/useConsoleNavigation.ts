"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useTransition } from "react";

import {
  confirmLeave,
  navigationNeedsConfirm,
} from "@/components/navigation/leaveGuard";
import { useReportNavigationPending } from "@/components/navigation/navigationPending";

export type ConsoleNavigation = {
  push: (href: string) => void;
  replace: (href: string) => void;
  refresh: () => void;
  /** True while a navigation this hook started is still pending. */
  pending: boolean;
};

function runGuarded(href: string, run: () => void) {
  if (!navigationNeedsConfirm(href)) {
    run();
    return;
  }
  void confirmLeave().then((allowed) => {
    if (allowed) run();
  });
}

export function useConsoleNavigation(): ConsoleNavigation {
  const router = useRouter();
  const [isPending, startTransition] = useTransition();
  useReportNavigationPending(isPending);

  const push = useCallback(
    (href: string) => {
      runGuarded(href, () => {
        startTransition(() => {
          router.push(href);
        });
      });
    },
    [router],
  );

  const replace = useCallback(
    (href: string) => {
      runGuarded(href, () => {
        startTransition(() => {
          router.replace(href);
        });
      });
    },
    [router],
  );

  const refresh = useCallback(() => {
    startTransition(() => {
      router.refresh();
    });
  }, [router]);

  return { push, replace, refresh, pending: isPending };
}

/** Address used by record drill-down links and dialogs that survive browser navigation. */
export function useConsoleLocation() {
  const pathname = usePathname() ?? "/console";
  const search = useSearchParams();
  const query = search?.toString() ?? "";
  return { pathname, search, href: pathname + (query ? "?" + query : "") };
}
