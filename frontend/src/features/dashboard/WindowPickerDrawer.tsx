"use client";

import { Button, Drawer, Stack, Text, TextInput } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useMemo, useState } from "react";

import { categoryLabelKey } from "@/features/dashboard/catalog";
import { findFirstFreeSlot } from "@/features/dashboard/grid/gridMath";
import type { LayoutItem, WindowSpec } from "@/features/dashboard/types";

const CATEGORY_ORDER = ["health", "signals", "business", "operations"] as const;

export function WindowPickerDrawer({
  opened,
  items,
  catalog,
  onClose,
  onAdd,
}: {
  opened: boolean;
  items: LayoutItem[];
  catalog: WindowSpec[];
  onClose: () => void;
  onAdd: (kind: string) => void;
}) {
  const t = useTranslate();
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();

  const groups = useMemo(() => {
    return CATEGORY_ORDER.map((category) => ({
      category,
      specs: catalog.filter((spec) => {
        if (spec.category !== category) return false;
        if (!needle) return true;
        const title = t(spec.title_key).toLowerCase();
        const description = t(spec.description_key).toLowerCase();
        return title.includes(needle) || description.includes(needle) || spec.kind.includes(needle);
      }),
    })).filter((group) => group.specs.length > 0);
  }, [catalog, needle, t]);

  return (
    <Drawer
      opened={opened}
      onClose={onClose}
      position="right"
      title={t("dashboard.edit.pickerTitle")}
      size="md"
    >
      <Stack gap="md">
        <TextInput
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
          placeholder={t("dashboard.edit.search")}
        />
        {groups.length === 0 ? (
          <Text size="sm" c="dimmed">
            {t("dashboard.edit.pickerEmpty")}
          </Text>
        ) : null}
        {groups.map((group) => (
          <Stack key={group.category} gap="xs">
            <Text size="sm" fw={600}>
              {t(categoryLabelKey(group.category))}
            </Text>
            {group.specs.map((spec) => {
              const count = items.filter((item) => item.kind === spec.kind).length;
              const blocked = !spec.allow_multiple && count > 0;
              const noRoom =
                items.length >= 24 ||
                findFirstFreeSlot(items, spec.default_w, spec.default_h) === null;
              return (
                <Stack key={spec.kind} gap={4}>
                  <Text size="sm">{t(spec.title_key)}</Text>
                  <Text size="xs" c="dimmed">
                    {t(spec.description_key)}
                  </Text>
                  <Button
                    size="xs"
                    variant="default"
                    disabled={blocked || noRoom}
                    onClick={() => onAdd(spec.kind)}
                  >
                    {blocked || count > 0
                      ? t("dashboard.edit.added", { count })
                      : t("dashboard.edit.add")}
                  </Button>
                </Stack>
              );
            })}
          </Stack>
        ))}
      </Stack>
    </Drawer>
  );
}
