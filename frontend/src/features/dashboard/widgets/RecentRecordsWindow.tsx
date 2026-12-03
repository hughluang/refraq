"use client";

import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { SignalList, WidgetFrame } from "@/components/observation";
import { moduleIcon } from "@/components/icons";
import { useModuleIdentityStore } from "@/features/console/module-identity";
import { maxSignalRowsForHeight } from "@/features/dashboard/grid/gridMath";
import { readRecents, subscribeRecents, type RecentVisit } from "@/lib/recents";
import { useSessionStore } from "@/providers/session-store";

import type { WindowProps } from "./widgetKit";

export function RecentRecordsWindow({ item, chrome }: WindowProps) {
  const t = useTranslate();
  const userId = useSessionStore((state) => state.user?.id);
  const identities = useModuleIdentityStore((state) => state.modules);
  const [items, setItems] = useState<RecentVisit[]>(() =>
    userId ? readRecents(userId) : [],
  );

  useEffect(() => {
    setItems(userId ? readRecents(userId) : []);
    if (!userId) return;
    return subscribeRecents(() => setItems(readRecents(userId)));
  }, [userId]);

  return (
    <WidgetFrame
      {...chrome}
      state={items.length === 0 ? "empty" : "ready"}
      emptyMessage={t("dashboard.signals.none")}
      loadingKind="list"
    >
      <SignalList
        maxRows={maxSignalRowsForHeight(item.h, false)}
        items={items.map((visit) => {
          const identity = identities.find((module) => module.id === visit.moduleId);
          const Icon = moduleIcon(identity?.icon);
          const moduleLabel = identity ? t(identity.label_key) : "";
          return {
            id: visit.href,
            label: visit.title,
            href: visit.href,
            icon: <Icon size={14} />,
            reason: moduleLabel || null,
          };
        })}
      />
    </WidgetFrame>
  );
}
