"use client";

import { Button, Modal, Stack, Table, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useState } from "react";
import { Instant } from "@/components/display/Instant";
import { apiClient } from "@/lib/api";
import { problemMessage } from "@/lib/problem";
import { useSessionStore } from "@/providers/session-store";
import type { Mirror } from "./types";

type Preview = {
  columns: string[];
  rows: Record<string, unknown>[];
  observed_at: string | null;
  stale: boolean;
};

export function PublishedPreview({ mirror }: { mirror: Mirror }) {
  const allowed = useSessionStore(state => state.user?.permissions?.includes("sources:data_read"));
  if (!allowed || !mirror.published_generation_id) return null;
  return <PreviewButton key={mirror.published_generation_id} id={mirror.id} name={mirror.qualified_table} />;
}

function PreviewButton({ id, name }: { id: string; name: string }) {
  const t = useTranslate();
  const [opened, setOpened] = useState(false);
  return <>
    <Button variant="light" w="fit-content" size="sm" onClick={() => setOpened(true)}>{t("cdc.preview")}</Button>
    {opened && <Modal opened size="xl" onClose={() => setOpened(false)} title={t("cdc.previewHeader", { table: name })}>
      <Rows id={id} />
    </Modal>}
  </>;
}

function Rows({ id }: { id: string }) {
  const t = useTranslate();
  const [data, setData] = useState<Preview>();
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    const request = new AbortController();
    apiClient<Preview>("/mirrors/" + encodeURIComponent(id) + "/preview", { cache: "no-store", signal: request.signal })
      .then(value => { if (!request.signal.aborted) setData(value); })
      .catch(e => { if (!request.signal.aborted) setError(e); });
    return () => request.abort();
  }, [id]);
  if (error) return <Text role="alert">{problemMessage(t, error, t("cdc.previewFailed"))}</Text>;
  if (!data) return <Text role="status">{t("common.loading")}</Text>;
  return <Stack gap="sm">
    <Text size="sm">{t("cdc.previewHelp")} {data.observed_at && <Instant value={data.observed_at} />}</Text>
    {data.stale && <Text role="status" c="orange">{t("cdc.stale")}</Text>}
    {!data.rows.length ? <Text>{t("cdc.empty")}</Text> :
      <div style={{ maxHeight: "60vh", overflow: "auto" }}>
        <Table stickyHeader striped withTableBorder>
          <Table.Thead><Table.Tr>{data.columns.map(name => <Table.Th key={name}>{name}</Table.Th>)}</Table.Tr></Table.Thead>
          <Table.Tbody>{data.rows.slice(0, 50).map((row, i) => <Table.Tr key={i}>
            {data.columns.map(name => {
              const value = Object.hasOwn(row, name) ? row[name] : null;
              return <Table.Td key={name} miw={98} maw={360} style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>
                {value == null ? <Text size="xs" c="dimmed">NULL</Text> :
                  typeof value === "object" ? JSON.stringify(value) : String(value)}
              </Table.Td>;
            })}
          </Table.Tr>)}</Table.Tbody>
        </Table>
      </div>}
  </Stack>;
}
