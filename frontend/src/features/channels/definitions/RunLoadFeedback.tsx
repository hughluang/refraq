"use client";

import { Button, UnstyledButton } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ApiError } from "@/lib/api";
import { presentConsoleNotification } from "@/providers/notification-provider";

export function useLoadFailureNotice(failure: unknown, titleKey: string, retry: () => void) {
  const t = useTranslate();
  const reported = useRef<unknown>(null);
  useEffect(() => {
    if (failure == null) {
      reported.current = null;
      return;
    }
    if (reported.current === failure) return;
    reported.current = failure;
    if (failure instanceof ApiError) {
      presentProblemNotification(t, failure, { onRetry: retry });
      return;
    }
    presentConsoleNotification({
      type: "error",
      title: t(titleKey),
      message: (
        <Button type="button" size="compact-xs" variant="subtle" onClick={retry}>
          {t("common.retry")}
        </Button>
      ),
    });
  }, [failure, titleKey, t, retry]);
}

export function UnloadedStatus({ retry }: { retry: () => void }) {
  return (
    <UnstyledButton type="button" onClick={retry}>
      <StatusBadge tone="danger" labelKey="status.unloaded" />
    </UnstyledButton>
  );
}
