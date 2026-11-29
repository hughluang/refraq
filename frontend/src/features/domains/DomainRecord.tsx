"use client";

import {
  Button,
  Group,
  NumberInput,
  Paper,
  Stack,
  Text,
  Textarea,
  TextInput,
} from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PageChrome } from "@/components/layout/PageChrome";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import {
  createDomain,
  fetchDomainTree,
  getDomain,
  patchDomain,
} from "@/features/domains/api";
import { DomainTreeSelect } from "@/features/domains/DomainTreeSelect";
import type { DomainTreeNode } from "@/features/domains/types";

type Props = {
  mode: "create" | "edit";
  domainId?: string;
};

export function DomainRecord({ mode, domainId }: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const { push } = useConsoleNavigation();

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [parentId, setParentId] = useState<string | null>(null);
  const [sortOrder, setSortOrder] = useState<number>(0);
  const [tree, setTree] = useState<DomainTreeNode[]>([]);
  const [loading, setLoading] = useState(mode === "edit");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void fetchDomainTree({ signal: controller.signal })
      .then((res) => setTree(res.domains))
      .catch((err) => {
        if (!controller.signal.aborted) {
          presentProblemNotification(t, err);
        }
      });
    if (mode === "edit" && domainId) {
      setLoading(true);
      void getDomain(domainId, { signal: controller.signal })
        .then((res) => {
          setName(res.domain.name);
          setDescription(res.domain.description ?? "");
          setParentId(res.domain.parent_id);
          setSortOrder(res.domain.sort_order);
        })
        .catch((err) => presentProblemNotification(t, err))
        .finally(() => setLoading(false));
    }
    return () => controller.abort();
  }, [mode, domainId, open, t]);

  const handleSubmit = async () => {
    const trimmed = name.trim();
    if (!trimmed) return;
    setSaving(true);
    try {
      if (mode === "create") {
        const res = await createDomain({
          name: trimmed,
          description: description.trim() || null,
          parent_id: parentId,
          sort_order: sortOrder,
        });
        open?.({ type: "success", message: t("domains.created") });
        push(`/console/domains/${res.domain.id}`);
      } else if (domainId) {
        await patchDomain(domainId, {
          name: trimmed,
          description: description.trim() || null,
          parent_id: parentId,
          sort_order: sortOrder,
        });
        open?.({ type: "success", message: t("domains.updated") });
        push(`/console/domains/${domainId}`);
      }
    } catch (err) {
      presentProblemNotification(t, err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <PageChrome
      title={mode === "create" ? t("domains.create") : t("domains.editTitle")}
    >
      <Paper withBorder p="md" radius="md" maw={640}>
        {loading ? (
          <Text size="sm" c="dimmed">
            {t("common.loading")}
          </Text>
        ) : (
          <Stack gap="md">
            <TextInput
              label={t("domains.fields.name")}
              required
              value={name}
              onChange={(e) => setName(e.currentTarget.value)}
            />
            <Textarea
              label={t("domains.fields.description")}
              value={description}
              onChange={(e) => setDescription(e.currentTarget.value)}
              maxLength={200}
              autosize
              minRows={2}
            />
            <Stack gap={4}>
              <Text size="sm" fw={500}>
                {t("domains.fields.parent")}
              </Text>
              <DomainTreeSelect
                tree={tree}
                value={parentId}
                uncategorized={false}
                allowUncategorized={false}
                excludeSubtreeId={domainId}
                placeholder={t("domains.fields.rootParent")}
                size="sm"
                onChange={(next) => setParentId(next.domainId)}
              />
            </Stack>
            <NumberInput
              label={t("domains.fields.sortOrder")}
              value={sortOrder}
              onChange={(val) => setSortOrder(typeof val === "number" ? val : 0)}
            />
            <Group justify="flex-end" gap="xs">
              <Button
                variant="default"
                onClick={() =>
                  push(
                    mode === "edit" && domainId
                      ? `/console/domains/${domainId}`
                      : "/console/domains",
                  )
                }
              >
                {t("actions.cancel")}
              </Button>
              <Button
                loading={saving}
                disabled={name.trim() === ""}
                onClick={() => void handleSubmit()}
              >
                {t("actions.save")}
              </Button>
            </Group>
          </Stack>
        )}
      </Paper>
    </PageChrome>
  );
}
