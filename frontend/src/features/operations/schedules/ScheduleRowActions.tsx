"use client";

import { useTranslate } from "@refinedev/core";

import { RowActions } from "@/components/display/RowActions";
import { deleteSchedule, runSchedule } from "@/features/operations/schedules/api";
import { isChannelRunSchedule } from "@/features/operations/schedules/scheduleIdentity";
import type { ScheduledTask } from "@/features/operations/schedules/types";
import { useSessionStore } from "@/providers/session-store";

type Props = {
  task: ScheduledTask;
  onEdit: () => void;
  onJobs: () => void;
  onChanged: () => void;
};

export function ScheduleRowActions({ task, onEdit, onJobs, onChanged }: Props) {
  const t = useTranslate();
  const recordName = task.name || task.key;
  const run = useSessionStore((state) => state.user?.permissions.includes("jobs:run") ?? false);
  const channelRun = isChannelRunSchedule(task);

  return (
    <RowActions
      recordName={recordName}
      verbs={[
        {
          key: "run",
          hidden: !run || channelRun,
          label: t("schedules.run"),
          action: {
            safety: "immediate",
            recordName,
            outcome: t("schedules.run.outcome"),
            execute: () => runSchedule(task.id),
            onSuccess: () => onChanged(),
          },
        },
        {
          key: "jobs",
          label: t("jobs.scheduleJobs.open"),
          safety: "immediate",
          onClick: onJobs,
        },
        {
          key: "edit",
          hidden: !run || channelRun,
          label: t("schedules.edit"),
          safety: "immediate",
          onClick: onEdit,
        },
        {
          key: "delete",
          hidden: !run || channelRun,
          label: t("schedules.delete"),
          color: "red",
          disabledReason:
            task.deletable === false ? t("schedules.delete.unavailable") : undefined,
          action: {
            safety: "confirm",
            recordName,
            title: t("schedules.delete.confirmTitle"),
            consequence: t("schedules.delete.consequence"),
            confirmLabel: t("schedules.delete"),
            confirmColor: "red",
            outcome: t("schedules.delete.success"),
            execute: () => deleteSchedule(task.id),
            onSuccess: () => onChanged(),
          },
        },
      ]}
    />
  );
}
