"use client";

import { Button, Group, NativeSelect } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import type { ReactNode } from "react";

import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { PageError } from "@/components/feedback/PageError";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { ApiError, isSessionExpiredError } from "@/lib/api";

import type { MonitoringPage } from "./useMonitoringPage";

export function MonitoringActions({ page, children }: { page: MonitoringPage; children?: ReactNode }) {
  const t = useTranslate();
  return (
    <HeaderActions
      standard={
        <Group gap="xs">
          {children}
          <NativeSelect
            aria-label={t("entityMonitoring.window.label")}
            value={page.windowSpan}
            onChange={(event) => page.listQuery.setFilter("window", event.currentTarget.value)}
            data={[
              { value: "1h", label: t("entityMonitoring.window.1h") },
              { value: "24h", label: t("entityMonitoring.window.24h") },
              { value: "7d", label: t("entityMonitoring.window.7d") },
            ]}
          />
          <HeaderAction>
            <Button onClick={page.refresh} loading={page.query.isFetching}>
              {t("common.refresh")}
            </Button>
          </HeaderAction>
        </Group>
      }
    />
  );
}

type QueryFeedback = Pick<MonitoringPage["query"], "isPending" | "isRefetchError" | "error"> & {
  refetch: () => unknown;
};

export function MonitoringFeedback({ query }: { query: QueryFeedback }) {
  const t = useTranslate();
  if (query.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label={t("common.loading")}>
        <PageBodySkeleton />
      </div>
    );
  }
  const { error } = query;
  if (!error || isSessionExpiredError(error)) return null;
  return (
    <PageError
      message={t(query.isRefetchError ? "entityMonitoring.refreshFailed" : "common.error.loadFailed")}
      requestId={error instanceof ApiError ? error.requestId : null}
      onRetry={() => void query.refetch()}
    />
  );
}
