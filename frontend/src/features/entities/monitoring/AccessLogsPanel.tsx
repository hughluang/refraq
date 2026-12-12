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
import { usePermissions, useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { ListTable } from "@/components/display/ListTable";
import { toneMantineColor } from "@/components/display/statusTone";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { SectionHeader } from "@/components/layout/SectionHeader";
import { entityMonitoringRoutes } from "@/features/console/monitoringRoutes";
import { useListQuery } from "@/hooks/useListQuery";
import { useShowInstant } from "@/hooks/useFormatInstant";
import { isSessionExpiredError } from "@/lib/api";

import { getEntityAccessLogDetail, listEntityAccessLogs } from "./api";
import type { EntityAccessLogDetail, EntityAccessLogItem } from "./types";

const PAGE_LIMIT = 25;

type Props = {
  fixedEntityId?: string;
};

export function AccessLogsPanel({ fixedEntityId }: Props) {
  const t = useTranslate();
  const tRef = useRef(t);
  tRef.current = t;
  const showInstant = useShowInstant();
  const { data: permissions } = usePermissions<string[]>({});
  const canHostRead =
    Array.isArray(permissions) &&
    (permissions.includes("host:read") || permissions.includes("*"));

  const listQuery = useListQuery({
    search: false,
    filters: [
      { key: "entity_id", type: "select", defaultValue: "" },
      { key: "outcome", type: "select", defaultValue: "" },
      { key: "verb", type: "select", defaultValue: "" },
      { key: "request_id", type: "select", defaultValue: "" },
    ],
  });

  const entityIdFilter = fixedEntityId ?? listQuery.select("entity_id");
  const outcomeFilter = listQuery.select("outcome");
  const verbFilter = listQuery.select("verb");
  const requestIdFilter = listQuery.select("request_id");

  const [items, setItems] = useState<EntityAccessLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const [detailOpen, setDetailOpen] = useState(false);
  const [detail, setDetail] = useState<EntityAccessLogDetail | null>(null);
  const [detailError, setDetailError] = useState(false);

  const offset = (listQuery.page - 1) * PAGE_LIMIT;

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listEntityAccessLogs({
        entity_id: entityIdFilter || undefined,
        outcome: outcomeFilter || undefined,
        verb: verbFilter || undefined,
        request_id: requestIdFilter || undefined,
        limit: PAGE_LIMIT,
        offset,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (error) {
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(tRef.current, error);
      }
    } finally {
      setLoading(false);
    }
  }, [entityIdFilter, outcomeFilter, verbFilter, requestIdFilter, offset]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function openDetail(logId: string) {
    setDetailOpen(true);
    setDetail(null);
    setDetailError(false);
    try {
      const res = await getEntityAccessLogDetail(logId);
      setDetail(res);
    } catch (error) {
      setDetailError(true);
      if (!isSessionExpiredError(error)) {
        presentProblemNotification(t, error);
      }
    }
  }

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
              value={entityIdFilter}
              onChange={(e) => listQuery.setFilter("entity_id", e.currentTarget.value)}
            />
          ) : null}
          <NativeSelect
            aria-label={t("entityMonitoring.logs.filter.outcome")}
            value={outcomeFilter}
            onChange={(e) => listQuery.setFilter("outcome", e.currentTarget.value)}
            data={outcomeOptions}
          />
          <NativeSelect
            aria-label={t("entityMonitoring.logs.filter.verb")}
            value={verbFilter}
            onChange={(e) => listQuery.setFilter("verb", e.currentTarget.value)}
            data={verbOptions}
          />
          <TextInput
            aria-label={t("entityMonitoring.logs.filter.requestId")}
            placeholder={t("entityMonitoring.logs.filter.requestId")}
            value={requestIdFilter}
            onChange={(e) => listQuery.setFilter("request_id", e.currentTarget.value)}
          />
        </Group>

        <ListTable
          embedded
          columnCount={7}
          emptyMessage={t("entityMonitoring.logs.empty")}
          list={{
            presentation: {
              state:
                loading && items.length === 0
                  ? "loading"
                  : items.length === 0
                    ? "empty"
                    : "ready",
              refreshing: loading && items.length > 0,
            },
            reload: refresh,
            page: listQuery.page,
            setPage: listQuery.setPage,
            pageSize: PAGE_LIMIT,
            total,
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
          {items.map((row) => (
            <Table.Tr
              key={row.id}
              style={{ cursor: "pointer" }}
              onClick={() => void openDetail(row.id)}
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
      </Paper>

      <Drawer
        opened={detailOpen}
        onClose={() => setDetailOpen(false)}
        title={t("entityMonitoring.logs.detail.title")}
        position="right"
        size="lg"
      >
        {detail ? (
          <Stack gap="sm">
            <Text size="sm">
              {t("entityMonitoring.logs.col.entity")}:{" "}
              <ConsoleLink href={entityMonitoringRoutes.show(detail.entity_id)}>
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
        ) : detailError ? (
          <Text size="sm" c="dimmed">
            {t("entityMonitoring.logs.detail.failed")}
          </Text>
        ) : (
          <Text size="sm" c="dimmed">
            {t("entityMonitoring.logs.detail.loading")}
          </Text>
        )}
      </Drawer>
    </Stack>
  );
}
