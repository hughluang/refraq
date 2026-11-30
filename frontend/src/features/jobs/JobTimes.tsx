"use client";

import { Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { useShowInstant } from "@/hooks/useFormatInstant";

type Times = {
  created_at: string | null;
  started_at: string | null;
  scheduled_for: string | null;
  finished_at: string | null;
};

export function JobTimes({
  job,
  detail = false,
  inline = false,
}: {
  job: Times;
  detail?: boolean;
  inline?: boolean;
}) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const color = inline ? "dimmed" : undefined;
  const items = (
    <>
      {detail ? <Text size="xs" c={color}>{t("jobs.fields.scheduled")}: {showInstant(job.scheduled_for)}</Text> : null}
      <Text size="xs" c={color}>{t("jobs.fields.created")}: {showInstant(job.created_at)}</Text>
      <Text size="xs" c={color}>{t("jobs.fields.started")}: {job.started_at === null ? t("jobs.notStarted") : showInstant(job.started_at)}</Text>
      {detail ? <Text size="xs" c={color}>{t("jobs.fields.finished")}: {showInstant(job.finished_at)}</Text> : null}
    </>
  );
  if (inline) return items;
  return <Stack gap={2}>{items}</Stack>;
}
