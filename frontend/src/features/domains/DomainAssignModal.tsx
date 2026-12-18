"use client";

import { Button, Group, Modal, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeNode } from "@/features/domains/types";

type Props = {
  opened: boolean;
  count: number;
  assetName?: string;
  assigning?: boolean;
  tree: DomainTreeNode[];
  initialDomainId?: string | null;
  countKind?: "entity" | "channel";
  saving?: boolean;
  onClose: () => void;
  onConfirm: (domainId: string | null) => Promise<void> | void;
};

export function DomainAssignModal({
  opened,
  count,
  assetName,
  assigning,
  tree,
  initialDomainId,
  countKind = "entity",
  saving = false,
  onClose,
  onConfirm,
}: Props) {
  const t = useTranslate();
  const [selectedId, setSelectedId] = useState(initialDomainId);

  useEffect(() => {
    if (opened) setSelectedId(initialDomainId);
  }, [opened, initialDomainId]);

  const requireDomain = assigning || initialDomainId === null;
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={
        assetName
          ? `${t(initialDomainId ? "domains.actions.reassign" : "domains.actions.assign")} · ${assetName}`
          : t(
              assigning === undefined
                ? "domains.assignModalTitle"
                : assigning
                  ? "domains.actions.assign"
                  : "domains.actions.reassign",
            )
      }
      size="sm"
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          {t(requireDomain ? "domains.assignOnlyHint" : "domains.assignModalHint", { count })}
        </Text>
        <DomainTreeSelect
          tree={tree}
          value={selectedId ?? null}
          uncategorized={!requireDomain && selectedId === null}
          countKind={countKind}
          allowAll={false}
          allowUncategorized={!requireDomain}
          placeholder={t("domains.selectPlaceholder")}
          size="sm"
          onChange={({ domainId }) => setSelectedId(domainId)}
        />
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="xs" onClick={onClose}>
            {t("actions.cancel")}
          </Button>
          <Button
            size="xs"
            loading={saving}
            disabled={selectedId === undefined || initialDomainId === selectedId}
            onClick={() => {
              if (selectedId !== undefined) void onConfirm(selectedId);
            }}
          >
            {t("actions.save")}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
