"use client";

import { Select, Stack, TextInput } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { FormDialog } from "@/components/form/FormDialog";
import { NumberField } from "@/components/form/NumberField";
import { listChannels } from "@/features/channels/definitions/api";
import { listEntities } from "@/features/entities/definitions/api";
import { listSources } from "@/features/metadata/sources/api/sources";
import type { LayoutItem } from "@/features/dashboard/types";

type Draft = Record<string, string>;

function read(config: Record<string, unknown>, key: string): string {
  const value = config[key];
  if (typeof value === "number") return String(value);
  return typeof value === "string" ? value : "";
}

function columnsText(config: Record<string, unknown>): string {
  return Array.isArray(config.columns)
    ? config.columns.filter((item) => typeof item === "string").join(", ")
    : "";
}

function filterParts(config: Record<string, unknown>): { field: string; value: string } {
  const where = config.where;
  if (!Array.isArray(where) || !where[0] || typeof where[0] !== "object") {
    return { field: "", value: "" };
  }
  const leaf = where[0] as { field?: unknown; value?: unknown };
  return {
    field: typeof leaf.field === "string" ? leaf.field : "",
    value: leaf.value == null ? "" : String(leaf.value),
  };
}

function sortField(config: Record<string, unknown>): string {
  const order = config.order_by;
  if (!Array.isArray(order) || !order[0] || typeof order[0] !== "object") return "";
  const field = (order[0] as { field?: unknown }).field;
  return typeof field === "string" ? field : "";
}

export function WidgetConfigModal({
  item,
  opened,
  onClose,
  onApply,
}: {
  item: LayoutItem | null;
  opened: boolean;
  onClose: () => void;
  onApply: (config: Record<string, unknown>) => void;
}) {
  const t = useTranslate();
  const [draft, setDraft] = useState<Draft>({});
  const [dirty, setDirty] = useState(false);
  const kind = item?.kind ?? "";

  useEffect(() => {
    if (!item) return;
    const filter = filterParts(item.config);
    setDraft({
      window: read(item.config, "window") || "1h",
      source_id: read(item.config, "source_id"),
      entity_id: read(item.config, "entity_id"),
      title: read(item.config, "title"),
      mode: read(item.config, "mode") || "stat_and_table",
      limit: read(item.config, "limit") || "5",
      columns: columnsText(item.config),
      filterField: filter.field,
      filterValue: filter.value,
      sortField: sortField(item.config),
      change_kind: read(item.config, "change_kind"),
      domain_id: read(item.config, "domain_id"),
      channel_id: read(item.config, "channel_id"),
      kind: read(item.config, "kind"),
      range: read(item.config, "range") || "hour",
      resource_type: read(item.config, "resource_type"),
    });
    setDirty(false);
  }, [item, kind]);

  const entities = useQuery({
    queryKey: ["dashboard", "config", "entities"],
    enabled: opened && (kind === "biz_entity_data" || kind === "biz_entity_changes"),
    queryFn: ({ signal }) => listEntities({ limit: 50, signal }),
  });
  const channels = useQuery({
    queryKey: ["dashboard", "config", "channels"],
    enabled: opened && kind === "biz_channel_watch",
    queryFn: ({ signal }) => listChannels({ limit: 50, signal }),
  });
  const sources = useQuery({
    queryKey: ["dashboard", "config", "sources"],
    enabled: opened && (kind === "source_collection_health" || kind === "ops_mirror_replication"),
    queryFn: ({ signal }) => listSources({ limit: 50, signal }),
  });

  function setField(key: string, value: string) {
    setDraft((current) => ({ ...current, [key]: value }));
    setDirty(true);
  }

  function apply() {
    if (!item) return;
    const config: Record<string, unknown> = {};
    const put = (key: string, value: string) => {
      if (value.trim()) config[key] = value.trim();
    };
    if (kind === "entity_serving_health" || kind === "ops_service_health" || kind === "metadata_mcp_health") config.window = draft.window === "24h" ? "24h" : "1h";
    if (kind === "ops_mirror_replication") {
      config.window = draft.window === "24h" || draft.window === "6h" ? draft.window : "1h";
      put("source_id", draft.source_id);
    }
    if (kind === "ops_host_vitals") config.range = draft.range === "day" ? "day" : "hour";
    if (kind === "source_collection_health") put("source_id", draft.source_id);
    if (kind === "biz_entity_data") {
      put("entity_id", draft.entity_id);
      put("title", draft.title);
      config.mode =
        draft.mode === "stat" || draft.mode === "table" ? draft.mode : "stat_and_table";
      const limit = Number(draft.limit);
      config.limit = Number.isFinite(limit) ? Math.min(10, Math.max(1, Math.round(limit))) : 5;
      const columns = draft.columns.split(",").map((part) => part.trim()).filter(Boolean).slice(0, 5);
      if (columns.length > 0) config.columns = columns;
      if (draft.filterField.trim() && draft.filterValue.trim()) {
        config.where = [{ field: draft.filterField.trim(), op: "eq", value: draft.filterValue.trim() }];
      }
      if (draft.sortField.trim()) {
        config.order_by = [{ field: draft.sortField.trim(), direction: "asc" }];
      }
    }
    if (kind === "biz_entity_changes") {
      put("entity_id", draft.entity_id);
      if (draft.change_kind === "insert" || draft.change_kind === "update" || draft.change_kind === "delete") {
        config.change_kind = draft.change_kind;
      }
    }
    if (kind === "biz_channels_overview") {
      put("domain_id", draft.domain_id);
      config.window =
        draft.window === "24h" || draft.window === "7d" || draft.window === "30d"
          ? draft.window
          : "30d";
    }
    if (kind === "biz_channel_watch") put("channel_id", draft.channel_id);
    if (kind === "ops_jobs_schedules") put("kind", draft.kind);
    if (kind === "admin_governance_feed") put("resource_type", draft.resource_type);
    onApply(config);
    onClose();
  }

  const entityOptions = (entities.data?.items ?? []).map((entity) => ({
    value: entity.id,
    label: entity.name,
  }));
  const channelOptions = (channels.data?.items ?? []).map((channel) => ({
    value: channel.id,
    label: channel.name,
  }));
  const sourceOptions = (sources.data?.items ?? []).map((source) => ({
    value: source.id,
    label: source.name,
  }));

  return (
    <FormDialog
      opened={opened && item != null}
      onClose={onClose}
      title={t("dashboard.edit.configTitle")}
      submitLabel={t("dashboard.edit.save")}
      dirty={dirty}
      onSubmit={apply}
    >
      <Stack gap="sm">
        {kind === "entity_serving_health" || kind === "ops_service_health" || kind === "metadata_mcp_health" || kind === "ops_mirror_replication" ? (
          <Select
            label={t("dashboard.edit.field.window")}
            value={draft.window}
            onChange={(value) => setField("window", value ?? "1h")}
            data={[
              { value: "1h", label: t("dashboard.edit.option.window1h") },
              ...(kind === "ops_mirror_replication"
                ? [{ value: "6h", label: t("dashboard.edit.option.window6h") }]
                : []),
              { value: "24h", label: t("dashboard.edit.option.window24h") },
            ]}
          />
        ) : null}
        {kind === "ops_host_vitals" ? (
          <Select
            label={t("dashboard.edit.field.range")}
            value={draft.range}
            onChange={(value) => setField("range", value ?? "hour")}
            data={[
              { value: "hour", label: t("dashboard.edit.option.hour") },
              { value: "day", label: t("dashboard.edit.option.day") },
            ]}
          />
        ) : null}
        {kind === "source_collection_health" || kind === "ops_mirror_replication" ? (
          <Select
            label={t("dashboard.edit.field.source")}
            value={draft.source_id || null}
            clearable
            searchable
            data={sourceOptions}
            onChange={(value) => setField("source_id", value ?? "")}
          />
        ) : null}
        {kind === "biz_entity_data" || kind === "biz_entity_changes" ? (
          <Select
            label={t("dashboard.edit.field.entity")}
            value={draft.entity_id || null}
            searchable
            data={entityOptions}
            onChange={(value) => setField("entity_id", value ?? "")}
          />
        ) : null}
        {kind === "biz_entity_data" ? (
          <>
            <TextInput
              label={t("dashboard.edit.field.title")}
              value={draft.title}
              onChange={(event) => setField("title", event.currentTarget.value)}
            />
            <Select
              label={t("dashboard.edit.field.mode")}
              value={draft.mode}
              onChange={(value) => setField("mode", value ?? "stat_and_table")}
              data={[
                { value: "stat", label: t("dashboard.edit.option.modeStat") },
                { value: "table", label: t("dashboard.edit.option.modeTable") },
                { value: "stat_and_table", label: t("dashboard.edit.option.modeBoth") },
              ]}
            />
            <NumberField
              editable
              label={t("dashboard.edit.field.limit")}
              value={draft.limit}
              min={1}
              max={10}
              onChange={(value) => setField("limit", String(value))}
            />
            <TextInput
              label={t("dashboard.edit.field.columns")}
              value={draft.columns}
              onChange={(event) => setField("columns", event.currentTarget.value)}
            />
            <TextInput
              label={t("dashboard.edit.field.filterField")}
              value={draft.filterField}
              onChange={(event) => setField("filterField", event.currentTarget.value)}
            />
            <TextInput
              label={t("dashboard.edit.field.filterValue")}
              value={draft.filterValue}
              onChange={(event) => setField("filterValue", event.currentTarget.value)}
            />
            <TextInput
              label={t("dashboard.edit.field.sortField")}
              value={draft.sortField}
              onChange={(event) => setField("sortField", event.currentTarget.value)}
            />
          </>
        ) : null}
        {kind === "biz_entity_changes" ? (
          <Select
            label={t("dashboard.edit.field.changeKind")}
            value={draft.change_kind || null}
            clearable
            onChange={(value) => setField("change_kind", value ?? "")}
            data={[
              { value: "insert", label: t("dashboard.edit.option.insert") },
              { value: "update", label: t("dashboard.edit.option.update") },
              { value: "delete", label: t("dashboard.edit.option.delete") },
            ]}
          />
        ) : null}
        {kind === "biz_channels_overview" ? (
          <>
            <Select
              label={t("dashboard.edit.field.window")}
              value={
                draft.window === "24h" || draft.window === "7d" || draft.window === "30d"
                  ? draft.window
                  : "30d"
              }
              onChange={(value) => setField("window", value ?? "30d")}
              data={[
                { value: "24h", label: t("dashboard.edit.option.window24h") },
                { value: "7d", label: t("dashboard.edit.option.window7d") },
                { value: "30d", label: t("dashboard.edit.option.window30d") },
              ]}
            />
            <TextInput
              label={t("dashboard.edit.field.domain")}
              value={draft.domain_id}
              onChange={(event) => setField("domain_id", event.currentTarget.value)}
            />
          </>
        ) : null}
        {kind === "biz_channel_watch" ? (
          <Select
            label={t("dashboard.edit.field.channel")}
            value={draft.channel_id || null}
            searchable
            data={channelOptions}
            onChange={(value) => setField("channel_id", value ?? "")}
          />
        ) : null}
        {kind === "ops_jobs_schedules" ? (
          <TextInput
            label={t("dashboard.edit.field.jobKind")}
            value={draft.kind}
            onChange={(event) => setField("kind", event.currentTarget.value)}
          />
        ) : null}
        {kind === "admin_governance_feed" ? (
          <TextInput
            label={t("dashboard.edit.field.resourceType")}
            value={draft.resource_type}
            onChange={(event) => setField("resource_type", event.currentTarget.value)}
          />
        ) : null}
      </Stack>
    </FormDialog>
  );
}
