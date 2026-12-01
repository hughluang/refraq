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
  initialDomainId,
  countKind = "entity",
  saving = false,
  onClose,
  onConfirm,
}: Props) {
  const t = useTranslate();
  const [selectedId, setSelectedId] = useState<string | null>(
    initialDomainId ?? null,
  );
  const [uncategorized, setUncategorized] = useState(initialDomainId === null);
  const [hasChoice, setHasChoice] = useState(initialDomainId !== undefined);

  useEffect(() => {
    if (opened) {
      setSelectedId(initialDomainId ?? null);
      setUncategorized(initialDomainId === null);
      setHasChoice(initialDomainId !== undefined);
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
          value={hasChoice ? selectedId : null}
          uncategorized={hasChoice && uncategorized}
          countKind={countKind}
          allowAll={false}
          allowUncategorized
          placeholder={t("domains.selectPlaceholder")}
          size="sm"
          onChange={(next) => {
            setSelectedId(next.domainId);
            setUncategorized(next.uncategorized);
            setHasChoice(true);
          }}
        />
        <Group justify="flex-end" gap="xs">
          <Button variant="default" size="xs" onClick={onClose}>
            {t("actions.cancel")}
          </Button>
          <Button
            size="xs"
            loading={saving}
            disabled={!hasChoice}
            onClick={() => {
              if (!hasChoice) return;
              void onConfirm(uncategorized ? null : selectedId);
            }}
          >
            {t("actions.save")}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
