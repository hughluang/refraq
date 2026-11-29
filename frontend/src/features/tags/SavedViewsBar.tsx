"use client";

import {
  ActionIcon,
  Button,
  Group,
  Menu,
  Popover,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useState } from "react";

import {
  CheckIcon,
  DotsIcon,
  PencilIcon,
  PlusIcon,
  TrashIcon,
} from "@/components/icons";

export type SavedViewItem = {
  id: string;
  name: string;
  isDefault: boolean;
};

type Props = {
  views: SavedViewItem[];
  activeViewId: string | null;
  hasActiveFilters: boolean;
  saving?: boolean;
  onSelect: (id: string) => void;
  onSaveNew: (name: string) => Promise<void> | void;
  onRename?: (id: string, name: string) => Promise<void> | void;
  onSetDefault?: (id: string | null) => Promise<void> | void;
  onDelete?: (id: string) => Promise<void> | void;
};

export function SavedViewsBar({
  views,
  activeViewId,
  hasActiveFilters,
  saving = false,
  onSelect,
  onSaveNew,
  onRename,
  onSetDefault,
  onDelete,
}: Props) {
  const t = useTranslate();
  const [saveOpened, setSaveOpened] = useState(false);
  const [newName, setNewName] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");

  async function handleSave() {
    const trimmed = newName.trim();
    if (!trimmed) return;
    await onSaveNew(trimmed);
    setNewName("");
    setSaveOpened(false);
  }

  async function handleRename(id: string) {
    const trimmed = renameText.trim();
    if (!trimmed || !onRename) return;
    await onRename(id, trimmed);
    setRenamingId(null);
    setRenameText("");
  }

  return (
    <Group gap={6} wrap="wrap">
      {views.map((view) => {
        const isActive = view.id === activeViewId;
        if (renamingId === view.id) {
          return (
            <Group key={view.id} gap={4} wrap="nowrap">
              <TextInput
                size="xs"
                value={renameText}
                onChange={(e) => setRenameText(e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleRename(view.id);
                  if (e.key === "Escape") setRenamingId(null);
                }}
                w={140}
              />
              <ActionIcon
                size="sm"
                variant="light"
                color="blue"
                onClick={() => void handleRename(view.id)}
                aria-label={t("actions.save")}
              >
                <CheckIcon size={13} />
              </ActionIcon>
            </Group>
          );
        }
        return (
          <Group key={view.id} gap={2} wrap="nowrap">
            <Button
              size="xs"
              variant={isActive ? "light" : "subtle"}
              color={isActive ? "blue" : "gray"}
              onClick={() => onSelect(view.id)}
            >
              {view.name}
              {view.isDefault ? ` · ${t("savedViews.defaultBadge")}` : ""}
            </Button>
            {(onRename || onSetDefault || onDelete) && (
              <Menu position="bottom-end" withinPortal>
                <Menu.Target>
                  <ActionIcon
                    size="xs"
                    variant="subtle"
                    color="gray"
                    aria-label={t("savedViews.actions")}
                  >
                    <DotsIcon size={13} />
                  </ActionIcon>
                </Menu.Target>
                <Menu.Dropdown>
                  {onSetDefault && (
                    <Menu.Item
                      leftSection={<CheckIcon size={14} />}
                      onClick={() =>
                        void onSetDefault(view.isDefault ? null : view.id)
                      }
                    >
                      {view.isDefault
                        ? t("savedViews.clearDefault")
                        : t("savedViews.setDefault")}
                    </Menu.Item>
                  )}
                  {onRename && (
                    <Menu.Item
                      leftSection={<PencilIcon size={14} />}
                      onClick={() => {
                        setRenamingId(view.id);
                        setRenameText(view.name);
                      }}
                    >
                      {t("savedViews.rename")}
                    </Menu.Item>
                  )}
                  {onDelete && (
                    <Menu.Item
                      color="red"
                      leftSection={<TrashIcon size={14} />}
                      onClick={() => void onDelete(view.id)}
                    >
                      {t("actions.delete")}
                    </Menu.Item>
                  )}
                </Menu.Dropdown>
              </Menu>
            )}
          </Group>
        );
      })}

      {hasActiveFilters && (
        <Popover
          opened={saveOpened}
          onChange={setSaveOpened}
          position="bottom-end"
          width={240}
          shadow="md"
        >
          <Popover.Target>
            <Button
              size="xs"
              variant="subtle"
              color="blue"
              leftSection={<PlusIcon size={13} />}
              onClick={() => setSaveOpened((prev) => !prev)}
            >
              {t("savedViews.saveButton")}
            </Button>
          </Popover.Target>
          <Popover.Dropdown p="xs">
            <Stack gap="xs">
              <Text size="xs" fw={600}>
                {t("savedViews.saveTitle")}
              </Text>
              <TextInput
                size="xs"
                value={newName}
                onChange={(e) => setNewName(e.currentTarget.value)}
                placeholder={t("savedViews.namePlaceholder")}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleSave();
                }}
              />
              <Group justify="flex-end" gap="xs">
                <Button
                  size="xs"
                  variant="default"
                  onClick={() => setSaveOpened(false)}
                >
                  {t("actions.cancel")}
                </Button>
                <Button
                  size="xs"
                  loading={saving}
                  disabled={newName.trim() === ""}
                  onClick={() => void handleSave()}
                >
                  {t("actions.save")}
                </Button>
              </Group>
            </Stack>
          </Popover.Dropdown>
        </Popover>
      )}
    </Group>
  );
}
