"use client";

import { Anchor, Badge, Group, Stack, Text, Tooltip } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainTree } from "@/features/domains/api";
import { DomainIcon } from "@/features/domains/DomainIcon";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import { truncateMiddlePath } from "@/features/domains/treeUtils";
import type { DomainRef, DomainTreeNode } from "@/features/domains/types";

type Props =
  | {
      mode: "create";
      canWrite: boolean;
      countKind: "entity" | "channel";
      draftDomainId: string | null;
      onDraftChange: (domainId: string | null) => void;
      inline?: boolean;
    }
  | {
      mode: "record";
      canWrite: boolean;
      countKind: "entity" | "channel";
      domain: DomainRef | null | undefined;
      onSaveDomain: (domainId: string | null) => Promise<void>;
      inline?: boolean;
    };

export function RecordDomainControl(props: Props) {
  const { mode, canWrite, countKind, inline = false } = props;
  const domain = mode === "record" ? props.domain : null;
  const t = useTranslate();
  const { open } = useNotification();
  const { data: canReadDomains } = useCan({
    resource: ModuleId.domains,
    action: ModuleAction.list,
  });
  const canOpenDomain = Boolean(canReadDomains?.can);
  const [tree, setTree] = useState<DomainTreeNode[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!canWrite) return;
    const controller = new AbortController();
    void fetchDomainTree({ signal: controller.signal })
      .then((res) => setTree(res.domains))
      .catch((err) => {
        if (!controller.signal.aborted) {
          presentProblemNotification(t, err);
        }
      });
    return () => controller.abort();
  }, [canWrite, t]);

  const currentId =
    mode === "create" ? props.draftDomainId : (props.domain?.id ?? null);

  async function handleSelect(next: {
    domainId: string | null;
    uncategorized: boolean;
  }) {
    const targetId = next.uncategorized ? null : next.domainId;
    if (props.mode === "create") {
      props.onDraftChange(targetId);
      return;
    }
    setSaving(true);
    try {
      await props.onSaveDomain(targetId);
      open?.({
        type: "success",
        message: t("domains.assignSaved", { count: 1 }),
      });
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSaving(false);
    }
  }

  const fullPath = domain ? domain.path.map((p) => p.name).join(" / ") : null;
  const displayPath = fullPath ? truncateMiddlePath(fullPath) : null;

  const badgeEl =
    domain && displayPath ? (
      <Badge
        size="sm"
        variant="light"
        color="gray"
        tt="none"
        leftSection={<DomainIcon size={12} />}
      >
        {displayPath}
      </Badge>
    ) : null;

  const badgeWithTooltip =
    badgeEl && fullPath && displayPath !== fullPath ? (
      <Tooltip label={fullPath} withArrow>
        {badgeEl}
      </Tooltip>
    ) : (
      badgeEl
    );

  const content = canWrite ? (
    <Group gap="xs" wrap="wrap">
      <DomainTreeSelect
        tree={tree}
        value={currentId}
        uncategorized={currentId === null}
        countKind={countKind}
        allowAll={false}
        allowUncategorized
        placeholder={t("domains.uncategorized")}
        size="xs"
        onChange={(next) => {
          if (!saving) void handleSelect(next);
        }}
      />
      {mode !== "create" && domain && canOpenDomain && (
        <Anchor href={`/console/domains/${domain.id}`} size="xs">
          {t("domains.openDomain")}
        </Anchor>
      )}
    </Group>
  ) : domain ? (
    canOpenDomain ? (
      <Anchor href={`/console/domains/${domain.id}`}>{badgeWithTooltip}</Anchor>
    ) : (
      badgeWithTooltip
    )
  ) : inline ? (
    <Badge
      size="sm"
      variant="light"
      color="gray"
      tt="none"
      leftSection={<DomainIcon size={12} />}
    >
      {t("domains.uncategorized")}
    </Badge>
  ) : (
    <Text size="xs" c="dimmed">
      {t("domains.uncategorized")}
    </Text>
  );

  if (inline) {
    return content;
  }

  return (
    <Stack gap={4}>
      <Text size="xs" fw={600} c="dimmed">
        {t("domains.fieldLabel")}
      </Text>
      {content}
    </Stack>
  );
}
