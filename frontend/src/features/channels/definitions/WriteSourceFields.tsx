"use client";

import { Button, Checkbox, Divider, Group, Stack, Text } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { NumberField } from "@/components/form/NumberField";
import { RecordPicker } from "@/components/form/RecordPicker";
import { SegmentedField } from "@/components/form/SegmentedField";
import { SelectField } from "@/components/form/SelectField";
import { SwitchField } from "@/components/form/SwitchField";
import { TagsField } from "@/components/form/TagsField";
import { TextField } from "@/components/form/TextField";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { listCatalogObjects } from "@/features/metadata/catalog/api/catalog";
import { getSource } from "@/features/metadata/sources/api/sources";
import { useSourceDisplay } from "./RegisteredSourceField";
import { templatePreview } from "./templateLogic";
import type { SelfScope } from "./templateScope";
import { isDatasetReference } from "./datasetView";
import {
  type Mapping,
  type Column,
  type TableShape,
  writeInputs,
  sampleColumns,
  columnMapping,
  possibleTypeMismatch,
  targetAdapter,
  writeMetadata,
} from "./writeSource";

type Config = Record<string, unknown>;
type Props = {
  config: Config;
  scope: SelfScope;
  editable: boolean;
  input: ReactNode;
  onChange: (config: Config) => void;
};

const smallAction = { type: "button", size: "compact-xs", variant: "subtle" } as const;

function Heading({ children }: { children: ReactNode }) {
  return <Divider label={<Text size="sm" fw={600}>{children}</Text>} labelPosition="left" />;
}

function useLookup<T>(load: (signal: AbortSignal) => Promise<T> | undefined, delay = 0) {
  const [result, setResult] = useState<{ data?: T; failed?: boolean }>({});
  useEffect(() => {
    setResult({});
    const controller = new AbortController();
    const { signal } = controller;
    const timer = setTimeout(() => {
      load(signal)?.then(
        (data) => { if (!signal.aborted) setResult({ data }); },
        () => { if (!signal.aborted) setResult({ failed: true }); },
      );
    }, delay);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [load, delay]);
  return result;
}

function useLiveTarget(id: string, table: string, fingerprint: string) {
  const t = useTranslate();
  const request = useRef<AbortController | null>(null);
  const [result, setResult] = useState<{
    live?: TableShape | null;
    status?: "loading" | "readFailed" | "live" | "absent";
  }>({});
  useEffect(() => {
    setResult({});
    return () => request.current?.abort();
  }, [id, table, fingerprint]);

  async function inspect() {
    request.current?.abort();
    request.current = new AbortController();
    const { signal } = request.current;
    setResult({ status: "loading" });
    try {
      const body = JSON.stringify({ table, target_fingerprint: fingerprint });
      const { target } = await writeMetadata(id, "write-target", body, signal);
      if (!signal.aborted) setResult({ live: target, status: target ? "live" : "absent" });
    } catch (error) {
      if (signal.aborted) return;
      setResult({ status: "readFailed" });
      presentProblemNotification(t, error);
    }
  }
  return { ...result, inspect };
}

function CreationPreview({
  id,
  fingerprint,
  columns,
  keys,
  editable,
  change,
}: {
  id: string;
  fingerprint: string;
  columns: Column[] | null;
  keys: string[];
  editable: boolean;
  change: (keys: string[]) => void;
}) {
  const tr = useTranslate();
  const t = (key: string) => tr("channels.writeSource." + key);
  const body = id && fingerprint && columns?.length
    ? JSON.stringify({ target_fingerprint: fingerprint, columns, primary_key: keys })
    : null;
  const { data, failed } = useLookup(useCallback(
    (signal) => body ? writeMetadata(id, "write-preview", body, signal) : undefined,
    [id, body],
  ), 350);
  const hint = !columns ? "needDataset"
    : failed || !columns.length ? "cannotInfer"
    : body ? "loading" : "unverified";
  return (
    <Stack gap="xs">
      <Heading>{t("preview")}</Heading>
      <TagsField
        label={t("key")}
        value={keys}
        editable={editable}
        data={[...new Set(columns?.map((c) => c.name))]}
        onChange={change}
        placeholder={t("keyHint")}
      />
      {data ? (
        <Stack gap={4} mah={216} style={{ overflow: "auto" }}>
          {data.columns.map((c) => (
            <Group key={c.name} justify="space-between">
              <Group wrap="nowrap">
                {editable ? (
                  <Checkbox
                    size="xs"
                    aria-label={t("key") + " " + c.name}
                    checked={keys.includes(c.name)}
                    onChange={(event) =>
                      change(
                        event.currentTarget.checked
                          ? [...keys, c.name]
                          : keys.filter((k) => k !== c.name),
                      )
                    }
                  />
                ) : null}
                <Text size="sm">{c.name}</Text>
              </Group>
              <Text size="xs" c="dimmed">
                {c.type}
                {c.nullable === false ? " NOT NULL" : ""}
              </Text>
            </Group>
          ))}
        </Stack>
      ) : (
        <Text size="xs" c={failed ? "orange" : "dimmed"}>
          {t(hint)}
        </Text>
      )}
    </Stack>
  );
}

export function WriteSourceFields({ config: c, scope, editable, input, onChange }: Props) {
  const tr = useTranslate();
  const t = (key: string) => tr("channels.writeSource." + key);
  const patch = (change: Config) => onChange({ ...c, ...change });
  const id = String(c.source_id ?? ""),
    table = String(c.table ?? ""),
    fp = String(c.target_fingerprint ?? "");
  const replace = c.mode === "replace",
    create = c.create_if_missing === true,
    selected = c.mapping_mode === "selected";
  const mapping: Mapping[] = Array.isArray(c.mapping)
    ? c.mapping.filter((m) => m && typeof m.key === "string" && typeof m.column === "string")
    : [];
  const keys: string[] = Array.isArray(c.primary_key)
    ? c.primary_key.filter((k) => typeof k === "string")
    : [];
  const lists = useId();
  const inputs = writeInputs(scope);
  const chosen = inputs.find((item) => item.value === c.source);
  let sample = chosen?.sample;
  if (!chosen && typeof c.source === "string") {
    const literal = templatePreview(c.source, { type: "array", items: { type: "object" } });
    if (literal.state === "ok") sample = literal.value;
  }
  const columns = sampleColumns(sample);
  const { rows, projected } = columnMapping(columns, mapping, selected);
  const [query, setQuery] = useState("");
  const display = useSourceDisplay(id);
  const { data, failed: loadFailed } = useLookup(useCallback(
    (signal) => id && !display?.inaccessible ? getSource(id, { signal }) : undefined,
    [id, display?.inaccessible],
  ));
  const current = data?.source.id === id ? data.source : undefined;
  const access = current?.access;
  const address = [
    current?.engine,
    access?.host,
    access?.port,
    access?.service_name ?? access?.database,
    access?.schema ?? access?.owner,
  ]
    .filter(Boolean)
    .join(" · ");
  const moved = Boolean(current && current.write_target_fingerprint !== fp);
  const catalogId = current && !moved ? id : "";
  const { data: page, failed } = useLookup(useCallback(
    (signal) => catalogId
      ? listCatalogObjects(catalogId, table, { object_type: "table", limit: 50, signal })
      : undefined,
    [catalogId, table],
  ), 250);
  const catalog = page?.items ?? [];
  const entry = catalog.find((obj) => obj.name === table && obj.source_id === id);
  const { live, inspect, status: liveStatus } = useLiveTarget(id, table, fp);
  const target = live?.columns;
  const primary = live === undefined ? entry?.primary_key : live?.primary_key;
  const names = rows.filter((r) => r.checked).map((r) => r.column);
  const fold = (name: string) =>
    current?.engine === "mysql" || current?.engine === "mssql" ? name.toLowerCase() : name;
  const duplicates = names.map(fold).filter((name, i, all) => all.indexOf(name) !== i);
  const allMappings = () => rows.map(({ key, column }) => ({ key, column }));
  const setMapping = (items: Mapping[]) => patch({ mapping: items });
  const mapRow = (key: string, column: string, checked = true) => {
    const rest = mapping.filter((m) => m.key !== key);
    setMapping(checked && (selected || key !== column) ? [...rest, { key, column }] : rest);
  };
  const visible = rows.filter(
    (r) =>
      rows.length <= 8 ||
      r.manual ||
      [r.key, r.column].some((name) => name.toLowerCase().includes(query.toLowerCase())),
  );
  const missingKeys =
    live &&
    !replace &&
    columns.length &&
    !live.unique_keys.some((key) => key.every((k) => names.includes(k)));
  const missingRequired =
    live?.columns.filter(
      (col) => !col.nullable && !col.generated && !col.defaulted && !names.includes(col.name),
    ) ?? [];
  const status = liveStatus ?? (entry ? "catalog" : failed ? "catalogFailed" : "unverified");
  const mode = t(replace ? "replace" : "append");
  const destination = [
    current?.name ?? display?.name ?? id,
    access?.schema ?? access?.owner ?? access?.database,
    table,
  ]
    .filter(Boolean)
    .join(" / ");
  return (
    <Stack gap="xs">
      <Heading>{t("input")}</Heading>
      {editable && inputs.length ? (
        <SelectField
          editable
          searchable
          aria-label={t("upstream")}
          placeholder={t("upstream")}
          value={chosen?.value ?? null}
          data={inputs.map(({ value, label }) => ({ value, label }))}
          onChange={(value) => value && patch({ source: value })}
        />
      ) : null}
      {input}
      {chosen && isDatasetReference(sample) ? (
        <Text size="xs" c="dimmed">
          {t("sample")} · {sample.count.toLocaleString()} {t("rows")} · {columns.length}{" "}
          {t("columns")}
        </Text>
      ) : null}

      <Heading>{t("target")}</Heading>
      {display?.inaccessible && !editable ? (
        <Text size="sm">{tr("channels.config.source.inaccessible")}</Text>
      ) : (
        <RecordPicker
          adapter={targetAdapter}
          editable={editable}
          label={t("database")}
          value={id || null}
          onChange={(source_id, option) => {
            if ("fingerprint" in option)
              patch({ source_id, target_fingerprint: option.fingerprint, table: "" });
          }}
        />
      )}
      {address ? (
        <Text size="xs" c="dimmed">
          {address}
        </Text>
      ) : null}
      {loadFailed ? (
        <Text size="xs" c="orange">
          {t("readFailed")}
        </Text>
      ) : null}
      {moved ? (
        <Group>
          <Text size="sm" c="red">
            {t("moved")}
          </Text>
          {editable && current?.write_target_fingerprint ? (
            <Button
              type="button"
              size="compact-xs"
              variant="light"
              onClick={() => patch({ target_fingerprint: current.write_target_fingerprint })}
            >
              {t("bind")}
            </Button>
          ) : null}
        </Group>
      ) : null}
      <TextField
        editable={editable}
        label={t("table")}
        list={lists}
        value={table}
        onChange={(event) => patch({ table: event.currentTarget.value })}
        placeholder={t("tableHint")}
      />
      <datalist id={lists}>
        {catalog.map((o) => (
          <option key={o.id} value={o.name} />
        ))}
      </datalist>
      <Group justify="space-between" gap={4}>
        <Text size="xs" c="dimmed">
          {t(status)}
          {target ? " · " + target.length + " " + t("columns") : ""}
        </Text>
        {editable && table && current && fp && !moved ? (
          <Button {...smallAction} loading={liveStatus === "loading"} onClick={inspect}>
            {t("inspect")}
          </Button>
        ) : null}
      </Group>
      <SwitchField
        editable={editable}
        label={t("create")}
        checked={create}
        onChange={(e) => patch({ create_if_missing: e.currentTarget.checked, primary_key: [] })}
      />

      <Heading>{t("mode")}</Heading>
      <SegmentedField
        fullWidth
        editable={editable}
        aria-label={t("mode")}
        value={replace ? "replace" : "append"}
        data={["append", "replace"].map((value) => ({ value, label: t(value) }))}
        onChange={(mode) => patch({ mode, allow_empty_replace: false })}
      />
      <Text size="xs" c="dimmed">
        {t(replace ? "replaceHint" : "appendHint")}
      </Text>
      {replace ? (
        <SwitchField
          editable={editable}
          label={t("clear")}
          checked={Boolean(c.allow_empty_replace)}
          onChange={(e) => patch({ allow_empty_replace: e.currentTarget.checked })}
        />
      ) : null}
      {primary?.length ? (
        <Text size="xs">
          {t("key")} · {primary.join(", ")}
        </Text>
      ) : null}
      {live && !replace && live.unique_keys.length ? (
        <Text size="xs" c="dimmed">
          {t("unique")} · {live.unique_keys.map((k) => k.join(" + ")).join(" / ")}
        </Text>
      ) : null}

      <Heading>{t("mapping")}</Heading>
      <SegmentedField
        fullWidth
        editable={editable}
        aria-label={t("mapping")}
        value={selected ? "selected" : "all"}
        data={["all", "selected"].map((value) => ({ value, label: t(value) }))}
        onChange={(value) => {
          patch({
            mapping_mode: value,
            mapping:
              value === "selected"
                ? allMappings()
                : mapping.filter((m) => m.key !== m.column),
          });
        }}
      />
      <Text size="xs" c="dimmed">
        {t(selected ? "selectedHint" : "allHint")}
      </Text>
      {rows.length > 8 ? (
        <TextField
          editable
          aria-label={t("search")}
          placeholder={t("search")}
          value={query}
          onChange={(e) => setQuery(e.currentTarget.value)}
        />
      ) : null}
      {editable ? (
        <Group gap="xs">
          {selected ? (
            <>
              <Button {...smallAction} onClick={() => setMapping(allMappings())}>
                {t("selectAll")}
              </Button>
              <Button {...smallAction} onClick={() => setMapping([])}>{t("none")}</Button>
            </>
          ) : null}
          <Button
            {...smallAction}
            onClick={() => setMapping(selected ? mapping.map(({ key }) => ({ key, column: key })) : [])}
          >
            {t("reset")}
          </Button>
          <Button
            {...smallAction}
            disabled={mapping.some((m) => !m.key)}
            onClick={() => setMapping([...mapping, { key: "", column: "" }])}
          >
            {t("add")}
          </Button>
        </Group>
      ) : null}
      <datalist id={lists + "-columns"}>
        {target?.map((col) => (
          <option key={col.name} value={col.name} />
        ))}
      </datalist>
      {rows.length ? (
        <Group grow gap="xl">
          <Text size="xs" fw={600}>
            {t("from")}
          </Text>
          <Text size="xs" fw={600}>
            {t("to")}
          </Text>
        </Group>
      ) : null}
      <Stack gap={6} mah={280} style={{ overflow: "auto" }}>
        {visible.map((row) => {
          const index = row.index;
          const dest = target?.find((c) => c.name === row.column);
          const mismatch = dest && possibleTypeMismatch(row.type, dest.type);
          const problem = duplicates.includes(fold(row.column))
            ? "duplicate"
            : target?.length && !dest
              ? "missing"
              : dest?.generated
                ? "generated"
                : undefined;
          const manualPatch = (change: Partial<Mapping>) =>
            setMapping(mapping.map((m, i) => (i === index ? { ...m, ...change } : m)));
          return (
            <div
              key={row.manual ? "manual:" + index : "key:" + row.key}
              style={{
                display: "grid",
                alignItems: "center",
                gridTemplateColumns: "minmax(0,1fr) auto minmax(0,1fr) auto",
                gap: 6,
              }}
            >
              <Group wrap="nowrap" gap={6}>
                {selected && editable ? (
                  <Checkbox
                    size="xs"
                    aria-label={t("include") + " " + row.key}
                    checked={row.checked}
                    onChange={(e) => mapRow(row.key, row.column, e.currentTarget.checked)}
                  />
                ) : null}
                {row.manual ? (
                  <TextField
                    editable={editable}
                    size="xs"
                    bare
                    aria-label={t("from")}
                    value={row.key}
                    onChange={(e) => manualPatch({ key: e.currentTarget.value })}
                  />
                ) : (
                  <Stack gap={0} miw={0}>
                    <Text size="sm" truncate title={row.key}>
                      {row.key}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {row.type}
                    </Text>
                  </Stack>
                )}
              </Group>
              <Text c="dimmed" size="sm">
                →
              </Text>
              {row.checked ? (
                <Stack gap={0}>
                  <TextField
                    editable={editable}
                    size="xs"
                    bare
                    aria-label={t("to") + " " + row.key}
                    value={row.column}
                    list={lists + "-columns"}
                    onChange={(e) =>
                      row.manual
                        ? manualPatch({ column: e.currentTarget.value })
                        : mapRow(row.key, e.currentTarget.value)
                    }
                  />
                  {problem ? (
                    <Text size="xs" c="red">
                      {t(problem)}
                    </Text>
                  ) : dest ? (
                    <Text size="xs" c={mismatch ? "orange" : "dimmed"}>
                      {dest.type}
                      {mismatch ? " · " + t("checkType") : ""}
                    </Text>
                  ) : null}
                </Stack>
              ) : (
                <Text size="xs" c="dimmed">
                  {t("omitted")}
                </Text>
              )}
              {editable && row.manual ? (
                <Button
                  {...smallAction}
                  aria-label={t("remove")}
                  onClick={() => setMapping(mapping.filter((_, i) => i !== index))}
                >
                  ×
                </Button>
              ) : null}
            </div>
          );
        })}
      </Stack>
      {selected && !mapping.length ? (
        <Text size="xs" c="red">
          {t("noSelection")}
        </Text>
      ) : null}
      {missingKeys ? (
        <Text size="xs" c="red">
          {t("missingKey")}
        </Text>
      ) : null}
      {columns.length && missingRequired.length ? (
        <Text size="xs" c="red">
          {t("required")} · {missingRequired.map((c) => c.name).join(", ")}
        </Text>
      ) : null}
      {create ? (
        <>
          <CreationPreview
            id={id}
            fingerprint={fp}
            columns={isDatasetReference(sample) ? projected : null}
            keys={keys}
            editable={editable}
            change={(primary_key) => patch({ primary_key })}
          />
          {!replace && !keys.length ? (
            <Text size="xs" c="red">
              {t("needKey")}
            </Text>
          ) : null}
        </>
      ) : null}
      <details>
        <summary style={{ cursor: "pointer", fontSize: "var(--mantine-font-size-sm)" }}>
          {t("advanced")}
        </summary>
        <NumberField
          editable={editable}
          label={t("timeout")}
          min={1}
          max={3600}
          allowDecimal={false}
          value={Number(c.statement_timeout_sec ?? 300)}
          onChange={(value) => patch({ statement_timeout_sec: value === "" ? 300 : Number(value) })}
        />
      </details>
      <Stack
        gap={2}
        bg="var(--mantine-color-default-hover)"
        p="xs"
        style={{ borderRadius: "var(--mantine-radius-sm)", overflowWrap: "anywhere" }}
      >
        <Text size="xs" fw={600}>
          {t("summary")}
        </Text>
        <Text size="sm">
          {chosen?.label ?? t("expression")} → {destination || t("target")}
        </Text>
        <Text size="xs">
          {mode} · {selected ? mapping.length + " " + t("columns") : t("all")} ·{" "}
          {t(create ? "create" : "existing")}
        </Text>
        {replace ? (
          <Text size="xs" c={c.allow_empty_replace ? "red" : "dimmed"}>
            {t(c.allow_empty_replace ? "clear" : "protected")}
          </Text>
        ) : null}
      </Stack>
      <Divider />
    </Stack>
  );
}
