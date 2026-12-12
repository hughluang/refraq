"use client";

import { Button, Text } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useTranslate } from "@refinedev/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useConsoleMutation } from "@/components/feedback/useConsoleMutation";
import { HeaderAction, HeaderActions } from "@/components/layout/HeaderActions";
import { PageChrome } from "@/components/layout/PageChrome";
import { useLeaveGuardRegistration } from "@/components/navigation/leaveGuard";
import { useBranding } from "@/features/platform/branding/BrandingProvider";
import {
  fetchDashboardLayout,
  resetDashboardLayout,
  saveDashboardLayout,
} from "@/features/dashboard/api";
import { boundsFor, isConfigurable } from "@/features/dashboard/catalog";
import { DashboardGrid } from "@/features/dashboard/grid/DashboardGrid";
import { findFirstFreeSlot } from "@/features/dashboard/grid/gridMath";
import type { LayoutItem } from "@/features/dashboard/types";
import { DashboardWindow } from "@/features/dashboard/widgets/registry";
import { WidgetConfigModal } from "@/features/dashboard/WidgetConfigModal";
import { WindowPickerDrawer } from "@/features/dashboard/WindowPickerDrawer";

function useBeforeUnload(when: boolean) {
  useEffect(() => {
    if (!when) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [when]);
}

function newWidgetId(): string {
  const raw =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID().replace(/-/g, "")
      : `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  return `w_${raw.slice(0, 20)}`;
}

export function ConsoleDashboardPage() {
  const t = useTranslate();
  const branding = useBranding();
  const queryClient = useQueryClient();
  const mutation = useConsoleMutation();
  const narrow = useMediaQuery("(max-width: 47.999em)") ?? false;
  const layoutQuery = useQuery({
    queryKey: ["dashboard", "layout"],
    queryFn: ({ signal }) => fetchDashboardLayout(signal),
  });
  const [editMode, setEditMode] = useState(false);
  const [draft, setDraft] = useState<LayoutItem[] | null>(null);
  const [dirty, setDirty] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [configId, setConfigId] = useState<string | null>(null);

  useLeaveGuardRegistration(dirty);
  useBeforeUnload(dirty);

  const savedItems = layoutQuery.data?.items ?? [];
  const items = editMode && draft ? draft : savedItems;
  const catalog = layoutQuery.data?.catalog ?? [];
  const configItem = items.find((item) => item.id === configId) ?? null;

  function updateDraft(next: LayoutItem[]) {
    setDraft(next);
    setDirty(true);
  }

  function openConfig(id: string) {
    setConfigId(id);
  }

  function enterEdit() {
    setDraft(savedItems.map((item) => ({ ...item, config: { ...item.config } })));
    setDirty(false);
    setEditMode(true);
  }

  function cancelEdit() {
    setEditMode(false);
    setDirty(false);
    setDraft(null);
    setPickerOpen(false);
    setConfigId(null);
  }

  function addWindow(kind: string) {
    const spec = catalog.find((entry) => entry.kind === kind);
    if (!spec || !draft) return;
    if (!spec.allow_multiple && draft.some((item) => item.kind === kind)) return;
    if (draft.length >= 24) return;
    const slot = findFirstFreeSlot(draft, spec.default_w, spec.default_h);
    if (!slot) return;
    const created: LayoutItem = {
      id: newWidgetId(),
      kind,
      x: slot.x,
      y: slot.y,
      w: spec.default_w,
      h: spec.default_h,
      config: {},
    };
    updateDraft([...draft, created]);
    if (isConfigurable(kind)) setConfigId(created.id);
  }

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
  }

  function save() {
    if (!draft) return;
    mutation.run({
      safety: "immediate",
      key: "save-layout",
      recordName: t("dashboard.edit.recordName"),
      outcome: t("dashboard.edit.saveOutcome"),
      execute: () => saveDashboardLayout(draft),
      onSuccess: async () => {
        setDirty(false);
        setEditMode(false);
        setDraft(null);
        setConfigId(null);
        await queryClient.invalidateQueries({ queryKey: ["dashboard", "layout"] });
      },
    });
  }

  function resetLayout() {
    mutation.run({
      safety: "confirm",
      key: "reset-layout",
      recordName: t("dashboard.edit.recordName"),
      title: t("dashboard.edit.resetTitle"),
      consequence: t("dashboard.edit.resetConsequence"),
      outcome: t("dashboard.edit.resetOutcome"),
      execute: () => resetDashboardLayout(),
      onSuccess: async () => {
        setDirty(false);
        setEditMode(false);
        setDraft(null);
        setConfigId(null);
        await queryClient.invalidateQueries({ queryKey: ["dashboard", "layout"] });
      },
    });
  }

  const status = layoutQuery.isPending
    ? "loading"
    : layoutQuery.isError && !layoutQuery.data
      ? "unloaded"
      : "ready";

  const actions = editMode ? (
    <HeaderActions
      navigation={
        <>
          <HeaderAction>
            <Button variant="default" onClick={() => setPickerOpen(true)}>
              {t("dashboard.edit.add")}
            </Button>
          </HeaderAction>
          <HeaderAction>
            <Button variant="subtle" onClick={resetLayout}>
              {t("dashboard.edit.reset")}
            </Button>
          </HeaderAction>
        </>
      }
      standard={
        <>
          <HeaderAction>
            <Button variant="default" onClick={cancelEdit}>
              {t("dashboard.edit.cancel")}
            </Button>
          </HeaderAction>
          <HeaderAction primary>
            <Button onClick={save}>{t("dashboard.edit.save")}</Button>
          </HeaderAction>
        </>
      }
    />
  ) : (
    <HeaderActions
      standard={
        <>
          <HeaderAction>
            <Button variant="default" onClick={refresh}>
              {t("dashboard.edit.refresh")}
            </Button>
          </HeaderAction>
          {narrow ? null : (
            <HeaderAction>
              <Button variant="light" onClick={enterEdit} disabled={!layoutQuery.data}>
                {t("dashboard.edit.customize")}
              </Button>
            </HeaderAction>
          )}
        </>
      }
    />
  );

  return (
    <PageChrome
      title={branding.brandName}
      description={t("dashboard.description")}
      actions={status === "ready" ? actions : undefined}
      fill={false}
      status={status}
      onRetry={() => void layoutQuery.refetch()}
    >
      {items.length === 0 ? (
        <Text size="sm" c="dimmed">
          {t("dashboard.edit.empty")}
        </Text>
      ) : (
        <DashboardGrid
          items={items}
          editMode={editMode}
          boundsFor={(item) => boundsFor(item, catalog)}
          onChange={updateDraft}
          renderItem={({ item, dragging, dragHandleProps }) => (
            <DashboardWindow
              item={item}
              editMode={editMode}
              dragging={dragging}
              dragHandleProps={dragHandleProps}
              title={
                catalog.find((spec) => spec.kind === item.kind)
                  ? t(catalog.find((spec) => spec.kind === item.kind)!.title_key)
                  : item.kind
              }
              onConfigure={() => openConfig(item.id)}
              onRemove={
                editMode
                  ? () => updateDraft(items.filter((entry) => entry.id !== item.id))
                  : undefined
              }
            />
          )}
        />
      )}
      <WindowPickerDrawer
        opened={pickerOpen}
        items={items}
        catalog={catalog}
        onClose={() => setPickerOpen(false)}
        onAdd={addWindow}
      />
      <WidgetConfigModal
        item={configItem}
        opened={configId != null}
        onClose={() => setConfigId(null)}
        onApply={(config) => {
          if (!configId) return;
          const base =
            draft ??
            savedItems.map((item) => ({ ...item, config: { ...item.config } }));
          updateDraft(
            base.map((item) => (item.id === configId ? { ...item, config } : item)),
          );
          setEditMode(true);
        }}
      />
      {mutation.dialog}
    </PageChrome>
  );
}
