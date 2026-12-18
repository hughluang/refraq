import {
  sourceRecordAdapter,
  type PagedRecordPickerAdapter,
} from "@/components/form/recordPickerAdapters";
import { listSources } from "@/features/metadata/sources/api/sources";
import { apiClient } from "@/lib/api";
import { isDatasetReference } from "./datasetView";
import { outputPath, type SelfScope } from "./templateScope";

export type Column = {
  name: string;
  type: string;
  nullable?: boolean | null;
  generated?: boolean;
  defaulted?: boolean;
};
export type Mapping = { key: string; column: string };
export type TableShape = { columns: Column[]; primary_key: string[]; unique_keys: string[][] };

export const targetAdapter: PagedRecordPickerAdapter = {
  async searchPage(q, offset, signal) {
    const page = await listSources({ q, offset, limit: 30, signal });
    const next = offset + page.items.length;
    return {
      items: page.items
        .filter((s) => s.status === "active" && s.write_target_fingerprint)
        .map((s) => ({
          id: s.id,
          name: s.name,
          key: [
            s.engine,
            s.access?.database ?? s.access?.service_name,
            s.access?.schema ?? s.access?.owner,
          ]
            .filter(Boolean)
            .join(" · "),
          fingerprint: s.write_target_fingerprint,
        })),
      nextOffset: next < page.total ? next : null,
    };
  },
  resolve: sourceRecordAdapter().resolve,
};

type WriteMetadata = {
  "write-target": { target: TableShape | null };
  "write-preview": { columns: Column[] };
};

export function writeMetadata<K extends keyof WriteMetadata>(
  id: string,
  operation: K,
  body: string,
  signal: AbortSignal,
) {
  return apiClient<WriteMetadata[K]>("/sources/" + encodeURIComponent(id) + "/" + operation, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    signal,
  });
}

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function writeInputs(scope: SelfScope) {
  return scope.nodes.flatMap((node) => {
    if (isDatasetReference(node.sample) || node.schema?.["x-refraq-dataset-reference"]) {
      return [{ value: "{{ " + outputPath(node.ref, []) + " }}", label: node.name, sample: node.sample }];
    }
    const sample = record(node.sample) ? node.sample : {};
    const props = node.schema?.properties ?? {};
    const names = new Set([...Object.keys(props), ...Object.keys(sample)]);
    if (Array.isArray(node.sample) || node.schema?.type === "array") names.add("");
    return [...names].flatMap((name) => {
      const schema = name ? props[name] : node.schema;
      const value = name ? sample[name] : node.sample;
      const dataset = isDatasetReference(value) || Boolean(schema?.["x-refraq-dataset-reference"]);
      const rows = Array.isArray(value)
        ? value.every(record)
        : schema?.type === "array" && schema.items?.type === "object";
      if (!rows && !dataset) return [];
      return [
        {
          value: "{{ " + outputPath(node.ref, name ? [name] : []) + " }}",
          label: [node.name, name].filter(Boolean).join(" · "),
          sample: value,
        },
      ];
    });
  });
}

export function sampleColumns(value: unknown): Column[] {
  if (isDatasetReference(value)) return value.columns;
  if (!Array.isArray(value)) return [];
  return [
    ...new Set(
      value
        .slice(0, 100)
        .filter(record)
        .flatMap((row) => Object.keys(row)),
    ),
  ].map((name) => ({ name, type: "" }));
}

export function columnMapping(columns: Column[], mapping: Mapping[], selected: boolean) {
  const first = new Map<string, number>();
  mapping.forEach(({ key }, index) => {
    if (!first.has(key)) first.set(key, index);
  });
  const matched = new Set<number>();
  const projected: Column[] = [];
  const rows = columns.map((input) => {
    const index = first.get(input.name) ?? -1;
    const item = mapping[index];
    if (item) matched.add(index);
    const column = item?.column ?? input.name;
    const checked = !selected || Boolean(item);
    if (checked) projected.push({ ...input, name: column });
    return { index, key: input.name, type: input.type, column, checked, manual: false };
  });
  mapping.forEach((item, index) => {
    if (!matched.has(index)) rows.push({ ...item, index, type: "", manual: true, checked: true });
  });
  // An unmatched or repeated input key would make a partial preview misleading.
  return { rows, projected: matched.size === mapping.length ? projected : [] };
}

const numericTypes = new Set([
  "bigint", "int", "integer", "smallint", "number", "decimal", "numeric",
  "float", "double", "double precision", "real",
]);
const temporalTypes = new Set([
  "date", "datetime", "datetime2", "datetimeoffset", "timestamp", "time",
  "timestamp with time zone", "timestamp without time zone",
]);

export function possibleTypeMismatch(input: string, target: string) {
  const base = target.toLowerCase().split("(")[0].trim();
  if (numericTypes.has(base)) {
    return ["string", "timestamp", "date", "time", "binary", "json"].includes(input);
  }
  return temporalTypes.has(base)
    && ["integer", "decimal", "boolean", "number", "binary", "json"].includes(input);
}
