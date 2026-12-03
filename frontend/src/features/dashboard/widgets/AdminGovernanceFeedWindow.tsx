"use client";

import { useTranslate } from "@refinedev/core";

import { SignalList, StatStrip, WidgetFrame } from "@/components/observation";
import { fetchGovernanceFeed } from "@/features/dashboard/api";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";

import {
  frameState,
  shortInstant,
  textConfig,
  useWidgetQuery,
  type WindowProps,
} from "./widgetKit";

export function AdminGovernanceFeedWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const resourceType = textConfig(item.config, "resource_type") || undefined;
  const query = useWidgetQuery(["governance", resourceType ?? ""], (signal) =>
    fetchGovernanceFeed(resourceType, signal),
  );
  const data = query.data;
  const pending = data?.users?.pending_identities_active ?? 0;

  return (
    <WidgetFrame
      {...chrome}
      scope={resourceType ?? null}
      state={frameState(query)}
      badge={
        pending > 0
          ? { tone: "warning", labelKey: "dashboard.signals.badge.pending" }
          : null
      }
      loadingKind="list"
      moduleHref="/console/users"
      onRetry={() => void query.refetch()}
    >
      {data ? (
        <>
          {data.users ? (
            <StatStrip
              items={[
                { id: "users", label: t("dashboard.signals.metric.users"), value: data.users.total },
                { id: "active", label: t("dashboard.signals.metric.activeUsers"), value: data.users.active },
                {
                  id: "pending",
                  label: t("dashboard.signals.metric.pendingIdentities"),
                  value: pending,
                  tone: pending > 0 ? "warning" : "neutral",
                },
              ]}
            />
          ) : null}
          {Array.isArray(data.events) ? (
            <SignalList
              dividedTop={Boolean(data.users)}
              maxRows={maxSignalRowsForHeight(item.h, Boolean(data.users))}
              items={data.events.map((event) => ({
                id: event.id,
                label: `${event.action} ${event.resource_type}`,
                href: "/console/users",
                tone: event.result === "failure" ? "danger" : "neutral",
                reason: event.resource_id,
                meta: shortInstant(event.created_at),
              }))}
            />
          ) : null}
        </>
      ) : null}
    </WidgetFrame>
  );
}
