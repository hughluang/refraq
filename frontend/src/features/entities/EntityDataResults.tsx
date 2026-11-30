"use client";

import {
  Button, Checkbox, Group, NativeSelect, Popover, Stack, Table, Text, TextInput, UnstyledButton,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { ListTable, type ListTableList } from "@/components/display/ListTable";
import { ArrowRightIcon, AdjustmentsIcon, SearchIcon, SortAscIcon, SortDescIcon, SortIcon } from "@/components/icons";
import {
  isMaskedPresentation, withheldNames, type DataSchemaBody,
} from "@/features/entities/accessLogic";
import type {
  DataAttribute,
  DataReferenceMap,
  DataReferenceResolved,
  DataSchema,
  DataSort,
} from "@/features/entities/accessTypes";
import { attributeDisplayLabel, attributeTitle } from "@/features/entities/entityPresentation";
import { stringifyEntityDataJson } from "@/features/entities/entityDataJson";
import {
  RecordPerspectiveDrawer,
  type PerspectiveSeed,
} from "@/features/entities/RecordPerspectiveDrawer";
import {
  SchemaCache,
  dictionaryCodeLabel,
  indexReferenceGroup,
  presentReferenceCell,
} from "@/features/entities/referencePresentation";

import styles from "./EntityDataResults.module.css";

type Row = Record<string, unknown>;
type RowId = number | bigint;
type Translate = (key: string, values?: Record<string, unknown>) => string;
const ROW_ID: DataAttribute = { name: "row_id", type: "integer" };

function cellValue(row: Row, attribute: DataAttribute, withheld: string[], t: Translate, expanded = false) {
  const value = row[attribute.name];
  if (withheld.includes(attribute.name)) return { text: t("entities.access.cell.withheld"), muted: true };
  if (value === null || value === undefined) return { text: "NULL", muted: true };
  if (attribute.type === "json") return { text: stringifyEntityDataJson(value, expanded ? 2 : undefined), muted: false };
  if (value === "") return { text: t("entities.data.grid.emptyString"), muted: true };
  if (attribute.type === "reference" && attribute.target == null) {
    return { text: t("entities.access.cell.inaccessibleRecord"), muted: true };
  }
  return { text: String(value), muted: false };
}

type ColumnProps = {
  schema: DataSchema | null;
  visibleFields: string[] | null;
  onChange: (fields: string[] | null) => void;
};

export function EntityDataColumns({ schema, visibleFields, onChange }: ColumnProps) {
  const t = useTranslate();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const attributes = schema?.attributes ?? [];
  const selected = new Set(visibleFields ?? attributes.map((attribute) => attribute.name));
  const needle = search.trim().toLowerCase();
  const matches = attributes.filter(
    ({ name, display_name }) =>
      name.toLowerCase().includes(needle) ||
      (display_name?.toLowerCase().includes(needle) ?? false),
  );

  function toggle(name: string) {
    if (selected.has(name)) selected.delete(name);
    else selected.add(name);
    const next = attributes.map((attribute) => attribute.name).filter((field) => selected.has(field));
    onChange(next.length === attributes.length ? null : next);
  }

  return (
    <Popover opened={open} onDismiss={() => setOpen(false)} position="bottom-end" width="min(20rem, calc(100vw - 2rem))" trapFocus withRoles>
      <Popover.Target>
        <Button type="button" size="sm" variant="default" leftSection={<AdjustmentsIcon />} disabled={!attributes.length}
          aria-expanded={open} onClick={() => { setSearch(""); setOpen(!open); }}>
          {t("entities.data.grid.columns")}
        </Button>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap="sm">
          <TextInput aria-label={t("entities.data.grid.findColumn")} placeholder={t("entities.data.grid.findColumn")}
            leftSection={<SearchIcon />} value={search} onChange={(e) => setSearch(e.currentTarget.value)} data-autofocus />
          <Stack gap="xs" mah="min(19rem, 45dvh)" style={{ overflowY: "auto" }} py={2}>
            {matches.map((attribute) => (
              <Checkbox key={attribute.name} label={attributeDisplayLabel(attribute)} checked={selected.has(attribute.name)} onChange={() => toggle(attribute.name)} />
            ))}
            {!matches.length && <Text size="sm" c="dimmed">{t("entities.data.grid.noColumns")}</Text>}
          </Stack>
          {visibleFields !== null && (
            <Button type="button" size="compact-sm" variant="subtle" onClick={() => onChange(null)}>{t("entities.data.grid.showAll")}</Button>
          )}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}

function columnState(attribute: DataAttribute, t: Translate): string {
  const labels: string[] = [];
  if (isMaskedPresentation(attribute.presentation?.levels)) labels.push(t("entities.access.cell.masked"));
  if (attribute.presentation?.row_varying) labels.push(t("entities.access.cell.rowVarying"));
  if (attribute.writable === false) labels.push(t("entities.data.readOnly"));
  return labels.join(" · ");
}

type ResultsProps = {
  schema: DataSchema | null;
  rows: Row[];
  references?: DataReferenceMap;
  list: ListTableList;
  tableName: string;
  narrow: DataSchemaBody;
  visibleFields: string[] | null;
  sort: DataSort | null;
  initialRowId?: RowId | null;
  onOpenRow?: (rowId: RowId | null) => void;
  onSort: (sort: DataSort | null) => void;
  onPageSize: (size: number) => void;
  onDetailError: (error: unknown) => void;
  noMatchMessage?: string;
  noMatchAction?: ReactNode;
};

export function EntityDataResults({
  schema, rows, references, list, tableName, narrow, visibleFields, sort,
  initialRowId, onOpenRow, onSort, onPageSize, onDetailError, noMatchMessage, noMatchAction,
}: ResultsProps) {
  const t = useTranslate();
  const [perspective, setPerspective] = useState<{ seed: PerspectiveSeed; nonce: number } | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const schemaCacheRef = useRef<SchemaCache>(new SchemaCache());
  const nextNonce = useRef(1);
  const pageSizeId = useId();
  const selected = visibleFields && new Set(visibleFields);
  const fields = (schema?.attributes ?? []).filter(({ name }) => !selected || selected.has(name));
  const primary = fields.find((attr) => attr.name === schema?.business_key) ?? ROW_ID;
  const columns = [primary, ...fields.filter((attr) => attr.name !== primary.name)];
  const currentSort = sort ?? { field: "row_id", direction: "asc" };
  const limit = schema?.limits?.page_limit_max ?? 50;
  const sizes = [...new Set([25, 50, 100, 200, list.pageSize])].filter((n) => n <= limit).sort((a, b) => a - b);
  const scopeKey = JSON.stringify([tableName, narrow.narrow?.type, narrow.narrow?.id, schema?.access?.policy_revision]);

  useEffect(() => {
    schemaCacheRef.current.clear();
  }, [scopeKey]);

  useEffect(() => {
    if (!schema || initialRowId == null) return;
    setPerspective((current) => {
      if (
        current &&
        current.seed.tableName === tableName &&
        "row_id" in current.seed.locator &&
        String(current.seed.locator.row_id) === String(initialRowId)
      ) {
        return current;
      }
      return {
        nonce: nextNonce.current++,
        seed: {
          tableName,
          entityId: schema.entity.id,
          entityName: schema.entity.name,
          locator: { row_id: initialRowId },
          narrow,
          schema,
        },
      };
    });
  }, [initialRowId, narrow, schema, tableName]);

  const indexedByTable = useMemo(() => {
    const map = new Map<string, Map<string, DataReferenceResolved>>();
    if (!references) return map;
    for (const [table, group] of Object.entries(references)) {
      map.set(table, indexReferenceGroup(group));
    }
    return map;
  }, [references]);

  function openSeed(seed: PerspectiveSeed, trigger: HTMLButtonElement | null, rootRowId?: RowId) {
    opener.current = trigger;
    if (rootRowId != null) onOpenRow?.(rootRowId);
    setPerspective({ seed, nonce: nextNonce.current++ });
  }

  function closeDetails() {
    setPerspective(null);
    onOpenRow?.(null);
    window.requestAnimationFrame(() => {
      if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
    });
  }

  return (
    <div className={styles.frame}>
      <ListTable list={list} columnCount={columns.length} minWidth={Math.max(200, columns.length * 155)}
        emptyMessage={t("entities.data.empty")} noMatchMessage={noMatchMessage} noMatchAction={noMatchAction}
        pageSizeControl={schema && (
          <Group gap={6}>
            <Text component="label" htmlFor={pageSizeId} size="xs" c="dimmed">
              {t("entities.data.grid.pageSize")}
            </Text>
            <NativeSelect id={pageSizeId} size="xs" w={66} value={String(list.pageSize)}
              data={sizes.map(String)} onChange={(e) => onPageSize(Number(e.currentTarget.value))} />
          </Group>
        )}
        head={<Table.Tr>{columns.map((attribute) => {
          const sortable = attribute.type !== "json" && schema != null;
          const direction = currentSort.field === attribute.name ? currentSort.direction : null;
          const nextSort = direction === "asc" ? { field: attribute.name, direction: "desc" as const } :
            direction === "desc" ? null : { field: attribute.name, direction: "asc" as const };
          const SortIndicator = direction === "asc" ? SortAscIcon : direction === "desc" ? SortDescIcon : SortIcon;
          const state = columnState(attribute, t);
          const title = attributeTitle(attribute);
          const hasDisplayName = Boolean(attribute.display_name?.trim());
          return (
            <Table.Th key={attribute.name} scope="col" aria-sort={direction ? (direction === "asc" ? "ascending" : "descending") : undefined}>
              {sortable ? (
                <UnstyledButton type="button" className={styles.heading} onClick={() => onSort(nextSort)}
                  title={t(nextSort ? (nextSort.direction === "asc" ? "entities.data.grid.sortAsc" : "entities.data.grid.sortDesc") : "entities.data.grid.clearSort", { field: title })}>
                  <span>{title}</span><SortIndicator size={14} aria-hidden />
                </UnstyledButton>
              ) : <span className={styles.fieldName}>{title}</span>}
              {hasDisplayName && <Text component="div" size="xs" c="dimmed" ff="monospace" truncate fw={400}>{attribute.name}</Text>}
              {state && <Text component="div" size="xs" c="dimmed" truncate title={state} fw={400}>{state}</Text>}
            </Table.Th>
          );
        })}</Table.Tr>}
      >
        {rows.map((row) => {
          const rowId = row.row_id as RowId;
          const withheld = withheldNames(row, schema?.withheld_field ?? null);
          return (
            <Table.Tr key={String(rowId)}>
              {columns.map((attribute, index) => {
                const value = cellValue(row, attribute, withheld, t);
                const isWithheld = withheld.includes(attribute.name);
                const rawVal = row[attribute.name];
                const refCell =
                  !isWithheld && attribute.type === "reference"
                    ? presentReferenceCell({
                        attribute,
                        value: rawVal,
                        references,
                        indexedByTable,
                      })
                    : null;
                const dictLabel = !isWithheld
                  ? dictionaryCodeLabel(attribute, rawVal)
                  : null;

                return <Table.Td key={attribute.name}>
                  {index === 0 ? (
                    <UnstyledButton type="button" className={styles.recordLink}
                      title={t("entities.data.grid.openRecord", { id: String(rowId) })} onClick={(event) => {
                        const titleAttr = schema?.title_attribute;
                        const rawTitle = titleAttr ? row[titleAttr] : null;
                        openSeed(
                          {
                            tableName,
                            entityId: schema?.entity.id,
                            entityName: schema?.entity.name,
                            locator: { row_id: rowId },
                            narrow,
                            schema,
                            previewTitle:
                              typeof rawTitle === "string" && rawTitle.trim()
                                ? rawTitle.trim()
                                : null,
                          },
                          event.currentTarget,
                          rowId,
                        );
                      }}>
                      {value.text}
                    </UnstyledButton>
                  ) : refCell ? (
                    refCell.kind === "resolved" ? (
                      <UnstyledButton
                        type="button"
                        className={styles.refCellButton}
                        title={
                          refCell.titleText
                            ? `${refCell.titleText} · ${refCell.keyText} (${refCell.targetName})`
                            : `${refCell.keyText} (${refCell.targetName})`
                        }
                        onClick={(event) =>
                          openSeed(
                            {
                              tableName: refCell.targetTable,
                              entityId: refCell.targetEntityId,
                              entityName: refCell.targetName,
                              locator: { row_id: refCell.entry.row_id },
                              narrow: refCell.targetTable === tableName ? narrow : {},
                              previewTitle: refCell.titleText,
                            },
                            event.currentTarget,
                          )
                        }
                      >
                        <span className={styles.refContent}>
                          {refCell.titleText ? (
                            <>
                              <span className={styles.refTitle}>{refCell.titleText}</span>
                              <span className={styles.refKey} data-secondary="true">
                                {refCell.keyText}
                              </span>
                            </>
                          ) : (
                            <span className={styles.refTitle}>{refCell.keyText}</span>
                          )}
                          <ArrowRightIcon size={12} className={styles.refArrow} aria-hidden />
                        </span>
                      </UnstyledButton>
                    ) : refCell.kind === "inaccessible" ? (
                      <span
                        className={styles.refInaccessible}
                        title={`${refCell.keyText} — ${t("entities.access.cell.inaccessibleRecord")}`}
                      >
                        <span className={styles.refKey}>{refCell.keyText}</span>
                        <span className={styles.refMutedTag}>
                          {t("entities.access.cell.inaccessibleRecord")}
                        </span>
                      </span>
                    ) : refCell.clickable ? (
                      <UnstyledButton
                        type="button"
                        className={styles.refCellButton}
                        title={`${refCell.keyText} (${refCell.targetName})`}
                        onClick={(event) =>
                          openSeed(
                            {
                              tableName: refCell.targetTable,
                              entityId: refCell.targetEntityId,
                              entityName: refCell.targetName,
                              locator: { business_key: rawVal as string | number | bigint },
                              narrow: refCell.targetTable === tableName ? narrow : {},
                            },
                            event.currentTarget,
                          )
                        }
                      >
                        <span className={styles.refContent}>
                          <span className={styles.refTitle}>{refCell.keyText}</span>
                          <ArrowRightIcon size={12} className={styles.refArrow} aria-hidden />
                        </span>
                      </UnstyledButton>
                    ) : (
                      <span className={styles.cell}>{refCell.keyText}</span>
                    )
                  ) : dictLabel ? (
                    <span className={styles.refContent} title={`${dictLabel.label} (${dictLabel.code})`}>
                      <span className={styles.refTitle}>{dictLabel.label}</span>
                      <span className={styles.refKey} data-secondary="true">
                        {dictLabel.code}
                      </span>
                    </span>
                  ) : (
                    <span className={styles.cell} data-muted={value.muted || undefined}
                      data-number={["integer", "number", "decimal"].includes(attribute.type) || undefined}>{value.text}</span>
                  )}
                </Table.Td>;
              })}
            </Table.Tr>
          );
        })}
      </ListTable>
      {schema && perspective != null && (
        <RecordPerspectiveDrawer
          key={`${scopeKey}:${perspective.nonce}`}
          initialSeed={perspective.seed}
          rootTableName={tableName}
          rootNarrow={narrow}
          schemaCache={schemaCacheRef.current}
          onClose={closeDetails}
          onDetailError={onDetailError}
        />
      )}
    </div>
  );
}
