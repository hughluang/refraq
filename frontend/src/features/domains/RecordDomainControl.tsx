"use client";

import { Anchor, Badge, Group, Stack, Text } from "@mantine/core";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { VersionsIcon } from "@/components/icons";
import { ModuleAction, ModuleId } from "@/features/console/module-identity";
import { fetchDomainTree } from "@/features/domains/api";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainRef, DomainTreeNode } from "@/features/domains/types";

type Props =
  | {
      mode: "create";
      canWrite: boolean;
      countKind: "entity" | "channel";
      draftDomainId: string | null;
      onDraftChange: (domainId: string | null) => void;
    }
  | {
      mode: "record";
      canWrite: boolean;
      countKind: "entity" | "channel";
      domain: DomainRef | null | undefined;
      onSaveDomain: (domainId: string | null) => Promise<void>;
    };

export function RecordDomainControl(props: Props) {
  const { mode, canWrite, countKind } = props;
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

  return (
    <Stack gap={4}>
      <Text size="xs" fw={600} c="dimmed">
        {t("domains.fieldLabel")}
      </Text>
      {canWrite ? (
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
              {t("domains.openPanorama")}
            </Anchor>
          )}
        </Group>
      ) : domain ? (
        canOpenDomain ? (
          <Anchor href={`/console/domains/${domain.id}`}>
            <Badge
              size="sm"
              variant="light"
              color="gray"
              tt="none"
              leftSection={<VersionsIcon size={12} />}
            >
              {domain.path.map((p) => p.name).join(" / ")}
            </Badge>
          </Anchor>
        ) : (
          <Badge
            size="sm"
            variant="light"
            color="gray"
            tt="none"
            leftSection={<VersionsIcon size={12} />}
          >
            {domain.path.map((p) => p.name).join(" / ")}
          </Badge>
        )
      ) : (
        <Text size="xs" c="dimmed">
          {t("domains.uncategorized")}
        </Text>
      )}
    </Stack>
  );
}
