"use client";

import {
  Badge,
  Code,
  Drawer,
  Group,
  NativeSelect,
  Paper,
  Stack,
  Table,
  Text,
  TextInput,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { hashKey, skipToken, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ListTable } from "@/components/display/ListTable";
import { toneMantineColor } from "@/components/display/statusTone";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { useShowInstant } from "@/hooks/useFormatInstant";

import { getEntityAccessLogDetail } from "./api";
import { monitoringDetailHref } from "./links";
import { MonitoringFeedback } from "./MonitoringControls";
import type { EntityAccessLogPage } from "./types";
import { PAGE_LIMIT, type MonitoringPage } from "./useMonitoringPage";

function withSelected(options: { value: string; label: string }[], value: string) {
  return options.some((item) => item.value === value)
    ? options
    : [...options, { value, label: value }];
}

type Props = {
  page: MonitoringPage;
  fixedEntityId?: string;
};

export function AccessLogsPanel({ page, fixedEntityId }: Props) {
  const t = useTranslate();
  const { listQuery } = page;
  const outcomeFilter = listQuery.select("outcome");
  const verbFilter = listQuery.select("verb");
  const requestIdFilter = listQuery.select("request_id");

  const outcomeOptions = useMemo(
    () => [
      { value: "", label: t("entityMonitoring.logs.filter.allOutcomes") },
      { value: "ok", label: t("entityMonitoring.logs.filter.okOnly") },
      { value: "error", label: t("entityMonitoring.logs.filter.errorsOnly") },
      { value: "ENTITY_ACCESS_PENDING", label: "ENTITY_ACCESS_PENDING" },
      { value: "ENTITY_ROW_WRITE_FAILED", label: "ENTITY_ROW_WRITE_FAILED" },
      { value: "ENTITY_ROW_CONFLICT", label: "ENTITY_ROW_CONFLICT" },
      { value: "ENTITY_ROW_NOT_FOUND", label: "ENTITY_ROW_NOT_FOUND" },
      { value: "ENTITY_SQL_FAILED", label: "ENTITY_SQL_FAILED" },
      { value: "REQUEST_INVALID", label: "REQUEST_INVALID" },
    ],
    [t],
  );

  const verbOptions = useMemo(
    () => [
      { value: "", label: t("entityMonitoring.logs.filter.allVerbs") },
      { value: "query", label: "query" },
      { value: "get", label: "get" },
      { value: "schema", label: "schema" },
      { value: "sql", label: "sql" },
      { value: "channel-read", label: "channel-read" },
      { value: "channel-write", label: "channel-write" },
      { value: "create", label: "create" },
      { value: "update", label: "update" },
      { value: "delete", label: "delete" },
      { value: "preview", label: "preview" },
    ],
    [t],
  );

  return (
    <Stack gap="md">
      <Paper withBorder p="md" radius="sm">
        <Group gap="sm" mb="md" wrap="wrap">
          {!fixedEntityId ? (
            <TextInput
              aria-label={t("entityMonitoring.logs.filter.entityId")}
              placeholder={t("entityMonitoring.logs.filter.entityId")}
              value={listQuery.select("entity_id")}
              onChange={(e) => listQuery.setFilter("entity_id", e.currentTarget.value)}
            />
          ) : null}
          <NativeSelect
            aria-label={t("entityMonitoring.logs.filter.outcome")}
            value={outcomeFilter}
            onChange={(e) => listQuery.setFilter("outcome", e.currentTarget.value)}
            data={withSelected(outcomeOptions, outcomeFilter)}
          />
          <NativeSelect
            aria-label={t("entityMonitoring.logs.filter.verb")}
            value={verbFilter}
            onChange={(e) => listQuery.setFilter("verb", e.currentTarget.value)}
            data={withSelected(verbOptions, verbFilter)}
          />
          <TextInput
            aria-label={t("entityMonitoring.logs.filter.requestId")}
            placeholder={t("entityMonitoring.logs.filter.requestId")}
            value={requestIdFilter}
            onChange={(e) => listQuery.setFilter("request_id", e.currentTarget.value)}
          />
        </Group>

        <MonitoringFeedback query={page.query} />
        {page.query.data?.logs ? (
          <LogRows key={hashKey(page.queryKey)} page={page} logs={page.query.data.logs} />
        ) : null}
      </Paper>
    </Stack>
  );
}

function LogRows({ page, logs }: { page: MonitoringPage; logs: EntityAccessLogPage }) {
  const t = useTranslate();
  const showInstant = useShowInstant();
  const { listQuery, query, refresh, windowSpan, queryKey, canHostRead } = page;
  const [logId, setLogId] = useState<string | null>(null);
  const detailQuery = useQuery({
    queryKey: [...queryKey, "detail", logId],
    queryFn: logId ? ({ signal }) => getEntityAccessLogDetail(logId, signal) : skipToken,
    placeholderData: undefined,
    retry: false,
  });
  const detail = detailQuery.data;

  return (
    <>
      <ListTable
        embedded
        columnCount={7}
        emptyMessage={t("entityMonitoring.logs.empty")}
        list={{
          presentation: {
            state: logs.items.length === 0 ? "empty" : "ready",
            refreshing: query.isFetching,
          },
          reload: refresh,
          page: listQuery.page,
          setPage: listQuery.setPage,
          pageSize: PAGE_LIMIT,
          total: logs.total,
        }}
        head={
          <Table.Tr>
            <Table.Th>{t("entityMonitoring.logs.col.time")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.entity")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.verb")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.outcome")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.actor")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.duration")}</Table.Th>
            <Table.Th>{t("entityMonitoring.logs.col.rows")}</Table.Th>
          </Table.Tr>
        }
      >
        {logs.items.map((row) => (
          <Table.Tr
            key={row.id}
            style={{ cursor: "pointer" }}
            onClick={() => setLogId(row.id)}
          >
            <Table.Td>{showInstant(row.created_at)}</Table.Td>
            <Table.Td>{row.entity_name ?? row.entity_id}</Table.Td>
            <Table.Td>
              <Code>{row.verb}</Code>
            </Table.Td>
            <Table.Td>
              <Badge
                variant="light"
                tt="none"
                color={toneMantineColor(row.outcome_code === "ok" ? "success" : "danger")}
              >
                {row.outcome_code}
              </Badge>
            </Table.Td>
            <Table.Td>
              <Text size="xs">
                {row.user_label ?? row.user_id}
                {row.pat_id ? ` (${row.pat_id})` : ""}
              </Text>
            </Table.Td>
            <Table.Td>{row.duration_ms != null ? `${row.duration_ms} ms` : "—"}</Table.Td>
            <Table.Td>{row.row_count != null ? row.row_count : "—"}</Table.Td>
          </Table.Tr>
        ))}
      </ListTable>

      <Drawer
        opened={logId !== null}
        onClose={() => setLogId(null)}
        title={t("entityMonitoring.logs.detail.title")}
        position="right"
        size="lg"
      >
        {logId ? <MonitoringFeedback query={detailQuery} /> : null}
        {detail ? (
          <Stack gap="sm">
            <Text size="sm">
              {t("entityMonitoring.logs.col.entity")}:{" "}
              <ConsoleLink href={monitoringDetailHref(detail.entity_id, windowSpan)}>
                {detail.entity_name ?? detail.entity_id}
              </ConsoleLink>
            </Text>
            <Group gap="xs">
              <Badge
                variant="light"
                tt="none"
                color={toneMantineColor(detail.outcome_code === "ok" ? "success" : "danger")}
              >
                {detail.outcome_code}
              </Badge>
              <Code>{detail.verb}</Code>
              <Text size="xs" c="dimmed">
                {showInstant(detail.created_at)}
              </Text>
            </Group>
            <Text size="xs" c="dimmed">
              user={detail.user_label ?? detail.user_id} pat={detail.pat_id ?? "—"} view=
              {detail.view_name ?? "—"} rev={detail.policy_revision}
            </Text>
            {detail.request_id ? (
              <Group gap="xs">
                <Text size="xs">
                  request_id: <Code>{detail.request_id}</Code>
                </Text>
                {canHostRead ? (
                  <ConsoleLink
                    href={`/console/services?request_id=${encodeURIComponent(detail.request_id)}`}
                  >
                    {t("entityMonitoring.logs.detail.openServiceHealth")}
                  </ConsoleLink>
                ) : null}
              </Group>
            ) : null}
            <SectionHeader order={2} title={t("entityMonitoring.logs.detail.grants")} />
            <Code block>
              {JSON.stringify(
                {
                  effective_grant_ids: detail.effective_grant_ids,
                  narrowing: detail.narrowing,
                  preview_subject_user_id: detail.preview_subject_user_id,
                },
                null,
                2,
              )}
            </Code>
            {detail.statement_summary ? (
              <>
                <SectionHeader order={2} title={t("entityMonitoring.logs.detail.sql")} />
                <Code block>{detail.statement_summary}</Code>
              </>
            ) : null}
          </Stack>
        ) : null}
      </Drawer>
    </>
  );
}
