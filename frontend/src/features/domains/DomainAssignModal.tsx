"use client";

import { Button, Group, Modal, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeNode } from "@/features/domains/types";

type Props = {
  opened: boolean;
  count: number;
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
  tree,
  initialDomainId = null,
  countKind = "entity",
  saving = false,
  onClose,
  onConfirm,
}: Props) {
  const t = useTranslate();
  const [selectedId, setSelectedId] = useState<string | null>(initialDomainId);
  const [uncategorized, setUncategorized] = useState(initialDomainId === null);

  useEffect(() => {
    if (opened) {
      setSelectedId(initialDomainId);
      setUncategorized(initialDomainId === null);
    }
  }, [opened, initialDomainId]);

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={t("domains.assignModalTitle")}
      size="sm"
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          {t("domains.assignModalHint", { count })}
        </Text>
        <DomainTreeSelect
          tree={tree}
          value={selectedId}
          uncategorized={uncategorized}
          countKind={countKind}
          allowAll={false}
          allowUncategorized
          size="sm"
          onChange={(next) => {
            setSelectedId(next.domainId);
            setUncategorized(next.uncategorized);
          }}
        />
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="xs" onClick={onClose}>
            {t("actions.cancel")}
          </Button>
          <Button
            size="xs"
            loading={saving}
            onClick={() => void onConfirm(uncategorized ? null : selectedId)}
          >
            {t("actions.save")}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
