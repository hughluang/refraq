"use client";

import { Checkbox, Group, Stack, Text, TextInput } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useMemo, useState } from "react";

import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { RecordReference } from "@/components/display/RecordReference";
import zh from "@/locales/zh-CN/common.json";
import { groupPermissions } from "@/features/identity/roles/permissionGroups";
import {
  dependentsToRemove,
  withPermissionDependencies,
} from "@/features/identity/roles/permissionDependencies";
import type { PermissionCatalogEntry } from "@/features/identity/roles/types";

type Props = {
  catalog: readonly PermissionCatalogEntry[];
  selected: readonly string[];
  locked: boolean;
  onChange: (next: string[]) => void;
};

export function PermissionEditor({ catalog, selected, locked, onChange }: Props) {
  const t = useTranslate();
  const [permissionFilter, setPermissionFilter] = useState("");
  const [pendingChange, setPendingChange] = useState<{
    next: string[];
    extra: string[];
    adding?: boolean;
  } | null>(null);
  const groups = useMemo(() => groupPermissions(catalog), [catalog]);
  const query = permissionFilter.trim().toLowerCase();
  const chosen = useMemo(() => new Set(selected), [selected]);
  const labels = useMemo(() => {
    const map = new Map<string, string>();
    for (const entry of catalog) {
      const key = "roles.label." + entry.key.replace(":", ".");
      map.set(entry.key, t(key, {}, entry.description));
    }
    return map;
  }, [catalog, t]);

  function permissionMatches(entry: PermissionCatalogEntry): boolean {
    if (!query) return true;
    return [
      entry.description,
      entry.key,
      entry.group,
      t("roles.group." + entry.group),
      labels.get(entry.key),
      zh[("roles.group." + entry.group) as keyof typeof zh],
      zh[("roles.label." + entry.key.replace(":", ".")) as keyof typeof zh],
    ].some((value) => value?.toLowerCase().includes(query));
  }

  function requestAdd(next: string[]) {
    const full = withPermissionDependencies(next, catalog);
    const extra = full.filter((key) => !next.includes(key));
    if (
      extra.some(
        (key) => !catalog.some((entry) => entry.key === key && permissionMatches(entry)),
      )
    ) {
      setPendingChange({ next: full, extra, adding: true });
    } else onChange(full);
  }

  function applySelection(next: string[]) {
    onChange(withPermissionDependencies(next, catalog));
  }

  function requestRemoval(removing: string[], remaining: string[]) {
    const extra = dependentsToRemove(selected, removing, catalog);
    if (extra.length === 0) {
      applySelection(remaining);
      return;
    }
    setPendingChange({
      next: remaining.filter((key) => !extra.includes(key)),
      extra,
    });
  }

  function setPermission(key: string, checked: boolean) {
    if (checked) {
      requestAdd([...selected, key]);
      return;
    }
    requestRemoval(
      [key],
      selected.filter((item) => item !== key),
    );
  }

  function setGroup(keys: string[], checked: boolean) {
    const next = new Set(selected);
    for (const key of keys) {
      if (checked) next.add(key);
      else next.delete(key);
    }
    if (checked) {
      requestAdd([...next]);
      return;
    }
    requestRemoval(
      keys.filter((key) => selected.includes(key)),
      [...next],
    );
  }

  return (
    <Stack gap="xs">
      <Text size="sm" fw={500}>
        {t("roles.fields.permissions")} · {chosen.size}/{catalog.length}
      </Text>
      <TextInput
        value={permissionFilter}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.preventDefault();
        }}
        placeholder={t("roles.permissions.filter")}
        aria-label={t("roles.permissions.filter")}
        onChange={(event) => setPermissionFilter(event.currentTarget.value)}
      />
      {groups.map((group) => {
        const entries = group.entries.filter((entry) => {
          if (locked && !chosen.has(entry.key)) return false;
          return permissionMatches(entry);
        });
        if (entries.length === 0) return null;
        const title = t("roles.group." + group.id, {}, group.id);
        const selectedCount = entries.filter((entry) => chosen.has(entry.key)).length;
        return (
          <Stack key={group.id} gap={4} role="group" aria-label={title}>
            <Text size="sm" fw={600}>
              {title} · {selectedCount}/{entries.length}
            </Text>
            {locked || entries.length < 2 ? null : (
              <Checkbox
                label={t(query ? "roles.matches" : "roles.permissions.selectAll")}
                checked={selectedCount === entries.length}
                indeterminate={selectedCount > 0 && selectedCount < entries.length}
                onChange={(event) =>
                  setGroup(
                    entries.map((entry) => entry.key),
                    event.currentTarget.checked,
                  )
                }
              />
            )}
            {entries.map((entry) => {
              const missing = withPermissionDependencies([entry.key], catalog).filter(
                (key) => key !== entry.key && !chosen.has(key),
              );
              const label = labels.get(entry.key)!;
              return (
                <Group key={entry.key} gap="xs" align="flex-start" wrap="nowrap" py={4}>
                  {!locked && (
                    <Checkbox
                      mt={2}
                      aria-label={label}
                      checked={chosen.has(entry.key)}
                      onChange={(event) =>
                        setPermission(entry.key, event.currentTarget.checked)
                      }
                    />
                  )}
                  <Stack gap={2} style={{ minWidth: 0 }}>
                    <RecordReference wrap name={label} recordKey={entry.key} />
                    <Group gap="xs">
                      <Text size="xs" c="dimmed">
                        {[
                          t("roles.level." + entry.access_level),
                          ...entry.scope.map((s) => t("roles.scope." + s)),
                        ].join(" · ")}
                      </Text>
                      {entry.data_access && (
                        <Text size="xs" c="orange.8">
                          {t("roles.data")}
                        </Text>
                      )}
                      {entry.privileged && (
                        <Text size="xs" c="red.8">
                          {t("roles.privileged")}
                        </Text>
                      )}
                    </Group>
                    {!locked && missing.length > 0 && (
                      <Text size="xs">
                        {t("roles.auto")} {missing.map((key) => labels.get(key)).join(", ")}
                      </Text>
                    )}
                  </Stack>
                </Group>
              );
            })}
          </Stack>
        );
      })}
      <ConfirmActionModal
        opened={pendingChange != null}
        onClose={() => setPendingChange(null)}
        title={t(pendingChange?.adding ? "roles.auto" : "roles.permissions.dependencyTitle")}
        body={t(pendingChange?.adding ? "roles.autoBody" : "roles.permissions.dependencyBody", {
          names: (pendingChange?.extra ?? []).map((key) => labels.get(key) ?? key).join(", "),
        })}
        confirmLabel={t(
          pendingChange?.adding ? "common.confirm" : "roles.permissions.dependencyConfirm",
        )}
        onConfirm={() => {
          if (!pendingChange) return;
          applySelection(pendingChange.next);
          setPendingChange(null);
        }}
      />
    </Stack>
  );
}
