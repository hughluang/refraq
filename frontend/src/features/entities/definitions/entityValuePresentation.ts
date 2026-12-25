"use client";

import { useTranslate } from "@refinedev/core";
import { useMemo } from "react";
import { isMaskedPresentation, withheldNames } from "./accessLogic";
import type { DataAttribute, DataReferenceMap, DataSchema, PreviewRow } from "./accessTypes";
import { stringifyEntityDataJson } from "./entityDataJson";
import { dictionaryCodeLabel, indexReferenceGroup, presentReferenceCell } from "./referencePresentation";
import { useUserCells } from "./useUserCells";
import type { DataRowLocator } from "./accessApi";

type Row = Record<string, unknown>;
type Page = {
  rows: Row[];
  schema: Pick<DataSchema, "attributes" | "withheld_field"> | null;
} & (
  | { kind: "preview" }
  | { kind: "data"; references?: DataReferenceMap; clearUserFields?: string[]; fields?: DataAttribute[] }
);

type PresentedValue = {
  text: string;
  stored?: string;
  hint?: string;
  muted?: boolean;
  status?: "withheld" | "inaccessible" | "unavailable";
  link?: {
    tableName: string;
    entityId: string;
    entityName: string;
    locator: DataRowLocator;
    previewTitle?: string | null;
  };
};

export function columnState(attribute: DataAttribute, t: (key: string) => string): string {
  const labels: string[] = [];
  if (isMaskedPresentation(attribute.presentation?.levels)) labels.push(t("entities.access.cell.masked"));
  if (attribute.presentation?.row_varying) labels.push(t("entities.access.cell.rowVarying"));
  if (attribute.writable === false) labels.push(t("entities.data.readOnly"));
  return labels.join(" · ");
}

export function useEntityValuePresentation(page: Page) {
  const t = useTranslate();
  const { rows, schema } = page;
  const fields = (page.kind === "data" && page.fields) || schema?.attributes || [];
  // Only the response containing these rows can certify clear User fields.
  const clear =
    page.kind === "data"
      ? page.clearUserFields
      : fields
          .filter((attr) => {
            const levels = attr.presentation?.levels;
            return levels?.length && levels.every((level) => level.mode === "clear");
          })
          .map((attr) => attr.name);
  const userLabel = useUserCells(rows, fields, clear);
  const references = page.kind === "data" ? page.references : undefined;
  const indexedByTable = useMemo(
    () => new Map(Object.entries(references ?? {}).map(([table, group]) => [table, indexReferenceGroup(group)])),
    [references],
  );
  const hidden = useMemo(
    () => new Map(rows.map((row) => [row, new Set(withheldNames(row, schema?.withheld_field ?? null))])),
    [rows, schema?.withheld_field],
  );

  function cell(row: Row, attribute: DataAttribute, expanded = false): PresentedValue {
    const { name, type, target } = attribute;
    if (hidden.get(row)?.has(name)) {
      return { text: t("entities.access.cell.withheld"), muted: true, status: "withheld" };
    }
    const raw = row[name];
    if (raw == null) return { text: "NULL", muted: true };
    if (type === "json") {
      const text = stringifyEntityDataJson(raw, expanded ? 2 : undefined);
      return { text, stored: text };
    }
    if (raw === "") return { text: t("entities.data.grid.emptyString"), muted: true };
    const stored = String(raw);
    if (type === "reference") {
      const inaccessible = t("entities.access.cell.inaccessibleRecord");
      if (page.kind === "data" && !target) {
        return { text: inaccessible, muted: true, status: "inaccessible" };
      }
      const ref =
        page.kind === "data"
          ? presentReferenceCell({ attribute, value: raw, references, indexedByTable })
          : (row as PreviewRow).__references?.[name];
      if (!ref) return { text: stored, stored };
      const status = "kind" in ref ? ref.kind : ref.status;
      if (status === "inaccessible") {
        return { text: stored, stored, status, hint: stored + " — " + inaccessible };
      }
      if (status === "unavailable") {
        return { text: stored, stored, status, hint: t("entities.access.lens.unavailable") };
      }
      const title = "kind" in ref ? (ref.kind === "resolved" ? ref.titleText : null) : ref.label;
      const text = title && title !== stored ? title : stored;
      const targetName = target?.name || target?.table_name;
      const hint = (text === stored ? stored : text + " · " + stored) + (targetName ? " (" + targetName + ")" : "");
      if ("kind" in ref && (ref.kind === "resolved" || (ref.kind === "raw" && ref.clickable))) {
        return {
          text,
          stored,
          hint,
          link: {
            tableName: ref.targetTable,
            entityId: ref.targetEntityId,
            entityName: ref.targetName,
            locator:
              ref.kind === "resolved"
                ? { row_id: ref.entry.row_id }
                : { business_key: raw as string | number | bigint },
            previewTitle: title,
          },
        };
      }
      return { text, stored, hint };
    }
    const label = dictionaryCodeLabel(attribute, raw)?.label ?? userLabel(row, attribute);
    return { text: label ?? stored, stored, hint: label ? label + " (" + stored + ")" : undefined };
  }

  return { cell };
}
