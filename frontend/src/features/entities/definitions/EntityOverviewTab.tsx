"use client";

import { Group } from "@mantine/core";
import { useTranslate } from "@refinedev/core";

import { DisplayField } from "@/components/display/DisplayField";
import type { BusinessEntity } from "@/features/entities/definitions/types";
import { JobReference } from "@/components/display/JobReference";
import { showContractInstant } from "@/lib/datetime";

type Props = {
  entity: BusinessEntity;
  formatInstant: (value: string | null | undefined) => string;
  canOpenJob: boolean;
  onOpenJob: (jobId: string | null) => void;
};

export function EntityOverviewTab({
  entity,
  formatInstant,
  canOpenJob,
  onOpenJob,
}: Props) {
  const t = useTranslate();
  const current = entity.current_version;

  return (
    <Group gap="xl" align="flex-start">
      <DisplayField
        label={t("entities.fields.updatedAt")}
        value={showContractInstant(entity.updated_at, formatInstant, t)}
      />
      {current?.alignment.latest_job_id ? (
        <DisplayField
          label={t("entities.fields.publishJob")}
          value={
            canOpenJob ? (
              <JobReference
                jobId={current.alignment.latest_job_id}
                kind="entity_reconcile"
                status={current.alignment.latest_job_status}
                onOpen={onOpenJob}
              />
            ) : current.alignment.latest_job_status ? (
              t(`status.job.${current.alignment.latest_job_status}`)
            ) : (
              current.alignment.latest_job_id
            )
          }
        />
      ) : null}
    </Group>
  );
}
