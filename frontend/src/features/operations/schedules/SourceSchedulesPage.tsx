"use client";

import { useSessionStore } from "@/providers/session-store";
import { Button, Group, Modal, Table, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { useCallback, useEffect, useState } from "react";

import { ListTable } from "@/components/display/ListTable";
import { PageChrome } from "@/components/layout/PageChrome";
import { listSourceSchedules } from "@/features/operations/schedules/api";
import { ScheduleCadence } from "@/features/operations/schedules/ScheduleCadence";
import { ScheduleFormModal } from "@/features/operations/schedules/ScheduleFormModal";
import { ScheduleIdentityCell } from "@/features/operations/schedules/ScheduleIdentityCell";
import { ScheduleJobsModal } from "@/features/operations/schedules/ScheduleJobsModal";
import { ScheduleRunStrip } from "@/features/operations/schedules/ScheduleRunStrip";
import { ScheduleTableHead } from "@/features/operations/schedules/ScheduleTableHead";
import { ScheduleRowActions } from "@/features/operations/schedules/ScheduleRowActions";
import { formatScheduleNextRun } from "@/features/operations/schedules/nextRunPreview";
import { scheduleIdentityLabel } from "@/features/operations/schedules/scheduleIdentity";
import type { ScheduledTask } from "@/features/operations/schedules/types";
import { getSource } from "@/features/metadata/sources/api/sources";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { useConsolePagedList } from "@/hooks/useConsolePagedList";
import { useListQuery } from "@/hooks/useListQuery";
import type { PageQuery } from "@/lib/pagination";

const PAGE_SIZE = 50;

type Props = {
  sourceId: string;
};

export function SourceSchedulesPage({ sourceId }: Props) {
  const t = useTranslate();
  const run = useSessionStore((state) => state.user?.permissions.includes("jobs:run") ?? false);
  const sourceRead = useSessionStore(
    (state) => state.user?.permissions.includes("sources:read") ?? false,
  );
  const showInstant = useShowInstant();

  const [sourceLabel, setSourceLabel] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<ScheduledTask | null>(null);
  const [jobsTask, setJobsTask] = useState<ScheduledTask | null>(null);
  const [cronTimezone, setCronTimezone] = useState<string | null>(null);
  const query = useListQuery({ search: false });

  const fetchPage = useCallback(
    async (query: PageQuery) => {
      const page = await listSourceSchedules(sourceId, query);
      setCronTimezone(page.cron_timezone);
      return page;
    },
    [sourceId],
  );
  const list = useConsolePagedList({
    pageSize: PAGE_SIZE,
    fetch: fetchPage,
    resetDeps: [sourceId],
    page: query.page,
    onPageChange: query.setPage,
  });
  const { items, loading, reload } = list;

  useEffect(() => {
    if (!sourceRead) return;
    void getSource(sourceId)
      .then((res) => {
        setSourceLabel(`${res.source.key} — ${res.source.name}`);
      })
      .catch(() => setSourceLabel(null));
  }, [sourceId, sourceRead]);

  const createSchedule = run && (
    <Button
      size="sm"
      disabled={cronTimezone === null}
      onClick={() => setCreating(true)}
    >
      {t("schedules.create")}
    </Button>
  );

  const title = sourceLabel
    ? `${t("schedules.related.title")} · ${sourceLabel}`
    : t("schedules.related.title");

  return (
    <>
      <PageChrome
        title={title}
        description={t("schedules.related.description")}
        actions={
          <Group gap="xs">
            {sourceRead&&<Button
              component={ConsoleLink}
              href="/console/sources"
              variant="default"
              size="sm"
            >
              {t("schedules.related.backToSources")}
            </Button>}
            <Button
              size="sm"
              variant="light"
              loading={loading}
              onClick={() => void reload()}
            >
              {t("schedules.refresh")}
            </Button>
            {createSchedule}
          </Group>
        }
      >
        <ListTable
            list={list}
            columnCount={6}
            emptyMessage={t("schedules.related.empty")}
            emptyAction={createSchedule}
            head={<ScheduleTableHead />}
          >
            {items.map((task) => (
              <Table.Tr key={task.id}>
                <Table.Td>
                  <ScheduleIdentityCell task={task} scope="source" />
                </Table.Td>
                <Table.Td>
                  <ScheduleCadence task={task} cronTimezone={cronTimezone} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm">
                    {task.enabled ? t("form.value.yes") : t("form.value.no")}
                  </Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm">
                    {formatScheduleNextRun(
                      task,
                      showInstant,
                      t("schedules.fields.nextRunPaused"),
                    )}
                  </Text>
                </Table.Td>
                <Table.Td>
                  <ScheduleRunStrip
                    jobs={task.recent_jobs}
                    kind={task.work_kind}
                    onOpenJobs={() => setJobsTask(task)}
                  />
                </Table.Td>
                <Table.Td>
                  <ScheduleRowActions
                    task={task}
                    onEdit={() => setEditing(task)}
                    onJobs={() => setJobsTask(task)}
                    onChanged={() => void reload()}
                  />
                </Table.Td>
              </Table.Tr>
            ))}
          </ListTable>
      </PageChrome>
      <Modal.Stack>
        {cronTimezone !== null ? (
          <ScheduleFormModal
            opened={creating}
            sourceId={sourceId}
            sourceLabel={sourceLabel ?? undefined}
            cronTimezone={cronTimezone}
            onClose={() => setCreating(false)}
            onSaved={() => void reload()}
          />
        ) : null}
        {cronTimezone !== null ? (
          <ScheduleFormModal
            opened={editing !== null}
            schedule={editing}
            sourceLabel={sourceLabel ?? undefined}
            cronTimezone={cronTimezone}
            onClose={() => setEditing(null)}
            onSaved={() => void reload()}
          />
        ) : null}
        <ScheduleJobsModal
          scheduleId={jobsTask?.id ?? null}
          scheduleLabel={
            jobsTask ? scheduleIdentityLabel(jobsTask, "source") : undefined
          }
          opened={jobsTask !== null}
          onClose={() => setJobsTask(null)}
        />
      </Modal.Stack>
    </>
  );
}
