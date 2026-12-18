"use client";

import { Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";

import { UnloadedStatus, useLoadFailureNotice } from "./RunLoadFeedback";
import { inspectNode } from "@/features/channels/definitions/api";
import { DatasetRowTable } from "@/features/channels/definitions/DatasetRows";
import {
  batchOrdWindow,
  isDatasetReference,
  readBatchOutput,
  type DatasetReference,
} from "@/features/channels/definitions/datasetView";

export function BatchRoundRows({
  channelId,
  jobId,
  parentId,
  containerSeq,
  index,
}: {
  channelId: string;
  jobId: string;
  parentId: string;
  containerSeq: number;
  index: number;
}) {
  const t = useTranslate();
  const [result, setResult] = useState<{
    dataset: DatasetReference;
    afterOrd: number;
    endOrd: number;
  } | null | undefined>(undefined);
  const [failure, setFailure] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const retry = () => setAttempt((value) => value + 1);
  useLoadFailureNotice(failure, "channels.run.outputFailed", retry);

  useEffect(() => {
    let cancelled = false;
    setResult(undefined);
    setFailure(null);
    void inspectNode(channelId, jobId, parentId, { seq: containerSeq })
      .then(({ execution }) => {
        if (cancelled) return;
        const shape = readBatchOutput(execution?.output_preview);
        const dataset = execution?.input_preview?.dataset?.value;
        setResult(shape && isDatasetReference(dataset)
          ? { dataset, ...batchOrdWindow(index, shape.batchSize, shape.total) }
          : null);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setFailure(reason);
      });
    return () => {
      cancelled = true;
    };
  }, [channelId, jobId, parentId, index, containerSeq, attempt]);

  if (failure != null) return <UnloadedStatus retry={retry} />;
  if (result === undefined) return null;
  if (result === null) {
    return (
      <Text size="xs" c="dimmed">
        {t("channels.run.dataset.roundMissing")}
      </Text>
    );
  }
  const { dataset, afterOrd, endOrd } = result;
  return (
    <Stack gap={4}>
      <Text size="xs" fw={600}>
        {t("channels.run.dataset.round", { index })}
      </Text>
      <DatasetRowTable
        key={`${dataset.dataset_id}:${afterOrd}:${endOrd}`}
        channelId={channelId}
        jobId={jobId}
        datasetId={dataset.dataset_id}
        afterOrd={afterOrd}
        endOrd={endOrd}
        columns={dataset.columns}
      />
    </Stack>
  );
}
