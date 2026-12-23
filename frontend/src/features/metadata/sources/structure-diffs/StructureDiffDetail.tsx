"use client";

import {
  Accordion,
  Button,
  Group,
  Stack,
  Table,
  Text,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useCallback, useEffect, useMemo, useState } from "react";

import { JobReference } from "@/components/display/JobReference";
import { Callout } from "@/components/feedback/Callout";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { PageChrome } from "@/components/layout/PageChrome";
import { JobDetailModal } from "@/features/operations/jobs/JobDetailModal";
import { getStructureDiff } from "@/features/metadata/sources/api/structure-diffs";
import { StructureDiffClassBadge } from "@/features/metadata/sources/structure-diffs/StructureDiffClassBadge";
import {
  COUNT_ORDER,
  groupChanges,
} from "@/features/metadata/sources/structure-diffs/groupChanges";
import type { StructureDiff } from "@/features/metadata/sources/types";
import { sourceDiffsPath } from "@/features/metadata/sources/sourceRecordTab";
import { useSourceName } from "@/features/metadata/sources/structure-diffs/useSourceName";
import { useShowInstant } from "@/hooks/useFormatInstant";

type Props = {
  sourceId: string;
  diffId: string;
};

function extraLabel(change: Record<string, unknown>): string | null {
  const parts: string[] = [];
  if ("from" in change || "to" in change) {
    parts.push(`${formatValue(change.from)} → ${formatValue(change.to)}`);
  }
  if (typeof change.name === "string" && change.name) {
    parts.push(change.name);
  }
  return parts.length ? parts.join(" · ") : null;
}

function formatValue(value: unknown): string {
  if (value === undefined || value === null) return "—";
  if (Array.isArray(value)) return value.join(", ") || "—";
  return String(value);
}

export function StructureDiffDetail({ sourceId, diffId }: Props) {
  const t = useTranslate();
  const showInstant = useShowInstant();

  const [diff, setDiff] = useState<StructureDiff | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [jobOpened, setJobOpened] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      const diffRes = await getStructureDiff(diffId);
      if (diffRes.structure_diff.source_id !== sourceId) {
        setDiff(null);
        return;
      }
      setDiff(diffRes.structure_diff);
    } catch (err) {
      setFailed(true);
      setDiff(null);
      presentProblemNotification(t, err, { onRetry: () => void load() });
    } finally {
      setLoading(false);
    }
  }, [sourceId, diffId, t]);

  useEffect(() => {
    void load();
  }, [load]);

  const groups = useMemo(() => groupChanges(diff?.changes), [diff?.changes]);
  const sourceName = useSourceName(sourceId);
  const title = sourceName.name
    ? `${t("structureDiffs.detailTitle")} · ${sourceName.name}`
    : t("structureDiffs.detailTitle");
  const description = sourceName.failed
    ? t("common.error.loadFailed")
    : t("structureDiffs.detailDescription");

  if (loading) {
    return (
      <PageChrome
        title={title}
        description={description}
        status="loading"
      />
    );
  }

  if (failed) {
    return (
      <PageChrome
        title={title}
        description={description}
        status="unloaded"
        onRetry={() => void load()}
      />
    );
  }

  if (!diff) {
    return (
      <PageChrome title={title} description={description}>
        <Callout tone="notice">{t("structureDiffs.sourceMismatch")}</Callout>
      </PageChrome>
    );
  }

  return (
    <PageChrome
      title={title}
      description={description}
      actions={
        <Group gap="xs">
          <Button
            component={ConsoleLink}
            href={sourceDiffsPath(sourceId)}
            variant="default"
            size="sm"
          >
            {t("structureDiffs.backToList")}
          </Button>
          <Button size="sm" variant="light" onClick={() => void load()}>
            {t("jobs.refresh")}
          </Button>
        </Group>
      }
    >
      <Stack gap="md">
        <Group gap="sm" wrap="wrap">
          <StructureDiffClassBadge value={diff.class} />
          <Text size="sm" ff="monospace">
            {diff.id}
          </Text>
          <Text size="sm" c="dimmed">
            {showInstant(diff.created_at)}
          </Text>
          <JobReference
            jobId={diff.job_id}
            kind="structure"
            status="succeeded"
            onOpen={diff.can_read_jobs ? () => setJobOpened(true) : undefined}
          />
        </Group>

        <Table withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>{t("structureDiffs.fields.countKey")}</Table.Th>
              <Table.Th>{t("structureDiffs.fields.countValue")}</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {COUNT_ORDER.map((key) => {
              const value = diff.counts?.[key] ?? 0;
              return (
                <Table.Tr key={key}>
                  <Table.Td>
                    {t(`structureDiffs.counts.${key}`)}
                  </Table.Td>
                  <Table.Td>
                    <Text c={value > 0 ? undefined : "dimmed"}>{value}</Text>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>

        {groups.length === 0 ? (
          <Text size="sm" c="dimmed">
            {t("structureDiffs.noChanges")}
          </Text>
        ) : (
          <Accordion multiple defaultValue={groups.map((g) => g.change)}>
            {groups.map((group) => (
              <Accordion.Item key={group.change} value={group.change}>
                <Accordion.Control>
                  {t(`structureDiffs.change.${group.change}`)} ({group.items.length})
                </Accordion.Control>
                <Accordion.Panel>
                  <Table striped highlightOnHover>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>
                          {t("structureDiffs.fields.locator")}
                        </Table.Th>
                        <Table.Th>
                          {t("structureDiffs.fields.detail")}
                        </Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {group.items.map((item, index) => (
                        <Table.Tr key={`${item.locator_key}-${index}`}>
                          <Table.Td>
                            <Text size="sm" ff="monospace">
                              {item.locator_key}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Text size="sm" c="dimmed">
                              {extraLabel(item) ?? "—"}
                            </Text>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Accordion.Panel>
              </Accordion.Item>
            ))}
          </Accordion>
        )}
      </Stack>

      <JobDetailModal
        jobId={jobOpened ? diff.job_id : null}
        opened={jobOpened}
        onClose={() => setJobOpened(false)}
      />
    </PageChrome>
  );
}
