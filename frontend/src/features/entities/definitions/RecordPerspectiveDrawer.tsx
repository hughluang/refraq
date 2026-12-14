"use client";

import {
  ActionIcon,
  Anchor,
  Button,
  Drawer,
  Group,
  Loader,
  Menu,
  Stack,
  Text,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useMemo, useRef, useState } from "react";

import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import {
  ArrowRightIcon,
  CopyIcon,
  NavCollapseIcon,
  NavExpandIcon,
} from "@/components/icons";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import {
  getDataRow,
  loadDataSchema,
  type DataRowLocator,
} from "@/features/entities/definitions/accessApi";
import {
  dataAccessExpired,
  isMaskedPresentation,
  withheldNames,
  type DataSchemaBody,
} from "@/features/entities/definitions/accessLogic";
import type {
  DataAttribute,
  DataReferenceMap,
  DataReferenceResolved,
  DataSchema,
} from "@/features/entities/definitions/accessTypes";
import { stringifyEntityDataJson } from "@/features/entities/definitions/entityDataJson";
import { attributeTitle } from "@/features/entities/definitions/entityPresentation";
import {
  SchemaCache,
  dictionaryCodeLabel,
  indexReferenceGroup,
  presentReferenceCell,
} from "@/features/entities/definitions/referencePresentation";
import { useUserCells } from "./useUserCells";
import { ApiError } from "@/lib/api";
import { copyText } from "@/lib/copy-text";
import { presentConsoleNotification } from "@/providers/notification-provider";

import styles from "./EntityDataResults.module.css";

const MAX_PERSPECTIVE_FRAMES = 32;
const ROW_ID: DataAttribute = { name: "row_id", type: "integer" };

type Row = Record<string, unknown>;
type Translate = (key: string, values?: Record<string, unknown>) => string;

export type PerspectiveSeed = {
  tableName: string;
  entityId?: string;
  entityName?: string;
  locator: DataRowLocator;
  narrow: DataSchemaBody;
  schema?: DataSchema | null;
  previewTitle?: string | null;
};

type PerspectiveFrame = {
  id: number;
  tableName: string;
  entityId?: string;
  entityName?: string;
  locator: DataRowLocator;
  narrow: DataSchemaBody;
  schema: DataSchema | null;
  row: Row | null;
  references?: DataReferenceMap;
  clearUserFields?: string[];
  loading: boolean;
  failed: boolean;
  attempt: number;
  scrollTop: number;
  previewTitle?: string | null;
};

function scopeKeyOf(narrow: DataSchemaBody): string {
  return narrow.narrow ? `${narrow.narrow.type}:${narrow.narrow.id ?? ""}` : "full";
}

function sameLocator(a: DataRowLocator, b: DataRowLocator): boolean {
  if ("row_id" in a && "row_id" in b) return String(a.row_id) === String(b.row_id);
  if ("business_key" in a && "business_key" in b) {
    return typeof a.business_key === typeof b.business_key && String(a.business_key) === String(b.business_key);
  }
  return false;
}

function locatorLabel(locator: DataRowLocator): string {
  if ("row_id" in locator) return `#${String(locator.row_id)}`;
  return String(locator.business_key);
}

function frameShortLabel(frame: PerspectiveFrame): string {
  if (frame.row && frame.schema) {
    const titleField = frame.schema.title_attribute;
    const rawTitle = titleField ? frame.row[titleField] : null;
    if (typeof rawTitle === "string" && rawTitle.trim()) return rawTitle.trim();
    const bkField = frame.schema.business_key;
    const rawBk = bkField ? frame.row[bkField] : null;
    if (rawBk !== null && rawBk !== undefined && rawBk !== "") return String(rawBk);
    if (frame.row.row_id !== undefined) return `#${String(frame.row.row_id)}`;
  }
  if (frame.previewTitle && frame.previewTitle.trim()) return frame.previewTitle.trim();
  return locatorLabel(frame.locator);
}

function columnState(attribute: DataAttribute, t: Translate): string {
  const labels: string[] = [];
  if (isMaskedPresentation(attribute.presentation?.levels)) labels.push(t("entities.access.cell.masked"));
  if (attribute.presentation?.row_varying) labels.push(t("entities.access.cell.rowVarying"));
  if (attribute.writable === false) labels.push(t("entities.data.readOnly"));
  return labels.join(" · ");
}

function plainCellValue(row: Row, attribute: DataAttribute, withheld: string[], t: Translate) {
  const value = row[attribute.name];
  if (withheld.includes(attribute.name)) return { text: t("entities.access.cell.withheld"), muted: true };
  if (value === null || value === undefined) return { text: "NULL", muted: true };
  if (attribute.type === "json") return { text: stringifyEntityDataJson(value, 2), muted: false };
  if (value === "") return { text: t("entities.data.grid.emptyString"), muted: true };
  if (attribute.type === "reference" && attribute.target == null) {
    return { text: t("entities.access.cell.inaccessibleRecord"), muted: true };
  }
  return { text: String(value), muted: false };
}

type Props = {
  includeClearUserFields: boolean;
  initialSeed: PerspectiveSeed;
  rootTableName: string;
  rootNarrow: DataSchemaBody;
  schemaCache: SchemaCache;
  onClose: () => void;
  onDetailError: (error: unknown) => void;
};

export function RecordPerspectiveDrawer({
  includeClearUserFields,
  initialSeed,
  rootTableName,
  rootNarrow,
  schemaCache,
  onClose,
  onDetailError,
}: Props) {
  const t = useTranslate();
  const nextId = useRef(1);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const callbacks = useRef({ onDetailError, onClose, t });
  callbacks.current = { onDetailError, onClose, t };

  const makeFrame = (seed: PerspectiveSeed): PerspectiveFrame => {
    const cachedSchema =
      seed.schema ?? schemaCache.get(scopeKeyOf(seed.narrow), seed.tableName) ?? null;
    return {
      id: nextId.current++,
      tableName: seed.tableName,
      entityId: seed.entityId ?? cachedSchema?.entity.id,
      entityName: seed.entityName ?? cachedSchema?.entity.name,
      locator: seed.locator,
      narrow: seed.narrow,
      schema: cachedSchema,
      row: null,
      loading: true,
      failed: false,
      attempt: 0,
      scrollTop: 0,
      previewTitle: seed.previewTitle,
    };
  };

  const [frames, setFrames] = useState<PerspectiveFrame[]>(() => [makeFrame(initialSeed)]);
  const active = frames[frames.length - 1]!;
  const isRootFrame = frames.length === 1;
  const rows = useMemo(() => active.row ? [active.row] : [], [active.row]);
  const userLabel = useUserCells(rows, active.schema?.attributes ?? [], active.clearUserFields);

  useEffect(() => {
    if (!active.loading) return;
    let current = true;
    const frameId = active.id;
    const scopeKey = scopeKeyOf(active.narrow);
    const cached = active.schema ?? schemaCache.get(scopeKey, active.tableName) ?? null;

    const schemaPromise = cached
      ? Promise.resolve(cached)
      : loadDataSchema(active.tableName, active.narrow).then((loaded) => {
          schemaCache.set(scopeKey, active.tableName, loaded);
          return loaded;
        });

    const rowPromise = getDataRow(active.tableName, {
      ...active.locator,
      ...active.narrow,
      resolve_references: true,
      ...(includeClearUserFields ? { include_clear_user_fields: true } : {}),
    });

    void Promise.all([schemaPromise, rowPromise])
      .then(([loadedSchema, rowRes]) => {
        if (!current) return;
        setFrames((prev) =>
          prev.map((item) =>
            item.id === frameId
              ? {
                  ...item,
                  schema: loadedSchema,
                  entityId: item.entityId ?? loadedSchema.entity.id,
                  entityName: item.entityName ?? loadedSchema.entity.name,
                  row: rowRes.row,
                  references: rowRes.references,
                  clearUserFields: rowRes.clear_user_fields,
                  loading: false,
                  failed: false,
                }
              : item,
          ),
        );
      })
      .catch((err: unknown) => {
        if (!current) return;
        if (isRootFrame && dataAccessExpired(err)) {
          callbacks.current.onClose();
          callbacks.current.onDetailError(err);
          return;
        }
        setFrames((prev) =>
          prev.map((item) =>
            item.id === frameId
              ? { ...item, loading: false, failed: true }
              : item,
          ),
        );
        if (!(err instanceof ApiError && err.code === "ENTITY_ROW_NOT_FOUND")) {
          presentProblemNotification(callbacks.current.t, err);
        }
      });

    return () => {
      current = false;
    };
  }, [includeClearUserFields, active.id, active.loading, active.attempt, active.tableName, active.narrow, active.locator, active.schema, isRootFrame, schemaCache]);

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const targetScroll = active.scrollTop;
    window.requestAnimationFrame(() => {
      if (bodyRef.current) bodyRef.current.scrollTop = targetScroll;
    });
  }, [active.id, active.scrollTop]);

  function captureScroll(list: PerspectiveFrame[]): PerspectiveFrame[] {
    const topScroll = bodyRef.current?.scrollTop ?? 0;
    if (list.length === 0) return list;
    const last = list[list.length - 1]!;
    if (last.scrollTop === topScroll) return list;
    return [...list.slice(0, -1), { ...last, scrollTop: topScroll }];
  }

  function pushFrame(seed: PerspectiveSeed) {
    if (
      active.tableName === seed.tableName &&
      sameLocator(active.locator, seed.locator)
    ) {
      return;
    }
    setFrames((prev) => {
      const saved = captureScroll(prev);
      const next = makeFrame(seed);
      const combined = [...saved, next];
      if (combined.length > MAX_PERSPECTIVE_FRAMES) {
        return [combined[0]!, ...combined.slice(-(MAX_PERSPECTIVE_FRAMES - 1))];
      }
      return combined;
    });
  }

  function jumpTo(index: number) {
    if (index < 0 || index >= frames.length - 1) return;
    setFrames((prev) => prev.slice(0, index + 1));
  }

  function goBack() {
    if (frames.length <= 1) return;
    jumpTo(frames.length - 2);
  }

  function retryActive() {
    const frameId = active.id;
    setFrames((prev) =>
      prev.map((item) =>
        item.id === frameId
          ? { ...item, loading: true, failed: false, attempt: item.attempt + 1 }
          : item,
      ),
    );
  }

  const indexedByTable = useMemo(() => {
    const map = new Map<string, Map<string, DataReferenceResolved>>();
    if (!active.references) return map;
    for (const [table, group] of Object.entries(active.references)) {
      map.set(table, indexReferenceGroup(group));
    }
    return map;
  }, [active.references]);

  async function copy(text: string) {
    try {
      await copyText(text);
      presentConsoleNotification({ type: "success", title: t("common.copy.success") });
    } catch {
      presentConsoleNotification({ type: "error", title: t("common.copy.failed") });
    }
  }

  const entityLabel = active.schema?.entity.name ?? active.entityName ?? active.tableName;
  const entityId = active.entityId ?? active.schema?.entity.id;
  const withheld = active.row ? withheldNames(active.row, active.schema?.withheld_field ?? null) : [];
  const columns = active.schema ? [ROW_ID, ...active.schema.attributes] : [ROW_ID];
  const hiddenMiddle = frames.length > 3 ? frames.slice(1, -2) : [];
  const tailStartIndex = frames.length > 3 ? frames.length - 2 : 1;

  return (
    <Drawer
      opened
      onClose={onClose}
      position="right"
      size="min(36rem, 100vw)"
      onKeyDown={(event) => {
        if (event.altKey && event.key === "ArrowLeft" && frames.length > 1) {
          event.preventDefault();
          goBack();
        }
      }}
      title={
        <Stack gap={4} className={styles.perspectiveHeader}>
          {frames.length > 1 && (
            <Group gap={4} wrap="nowrap" className={styles.breadcrumbs}>
              <Tooltip label={t("entities.data.perspective.back")}>
                <ActionIcon
                  type="button"
                  size="xs"
                  variant="subtle"
                  color="gray"
                  aria-label={t("entities.data.perspective.back")}
                  onClick={goBack}
                >
                  <NavCollapseIcon size={14} />
                </ActionIcon>
              </Tooltip>
              <UnstyledButton
                type="button"
                className={styles.crumbButton}
                onClick={() => jumpTo(0)}
              >
                {frameShortLabel(frames[0]!)}
              </UnstyledButton>
              {hiddenMiddle.length > 0 && (
                <>
                  <NavExpandIcon size={12} className={styles.crumbSep} aria-hidden />
                  <Menu position="bottom-start" withinPortal>
                    <Menu.Target>
                      <UnstyledButton
                        type="button"
                        className={styles.crumbButton}
                        aria-label={t("entities.data.perspective.moreSteps")}
                      >
                        …
                      </UnstyledButton>
                    </Menu.Target>
                    <Menu.Dropdown>
                      {hiddenMiddle.map((frame, offset) => (
                        <Menu.Item
                          key={frame.id}
                          onClick={() => jumpTo(offset + 1)}
                        >
                          {frame.schema?.entity.name ?? frame.tableName}: {frameShortLabel(frame)}
                        </Menu.Item>
                      ))}
                    </Menu.Dropdown>
                  </Menu>
                </>
              )}
              {frames.slice(tailStartIndex).map((frame, idx) => {
                const realIndex = tailStartIndex + idx;
                const isLast = realIndex === frames.length - 1;
                return (
                  <Group key={frame.id} gap={4} wrap="nowrap" style={{ minWidth: 0 }}>
                    <NavExpandIcon size={12} className={styles.crumbSep} aria-hidden />
                    {isLast ? (
                      <Text size="xs" fw={600} truncate>
                        {frameShortLabel(frame)}
                      </Text>
                    ) : (
                      <UnstyledButton
                        type="button"
                        className={styles.crumbButton}
                        onClick={() => jumpTo(realIndex)}
                      >
                        {frameShortLabel(frame)}
                      </UnstyledButton>
                    )}
                  </Group>
                );
              })}
            </Group>
          )}
          <Group gap="xs" wrap="nowrap" justify="space-between">
            <Text fw={600} size="md" truncate>
              {frameShortLabel(active)}
            </Text>
            {entityId && (
              <Anchor
                component={ConsoleLink}
                href={`/console/entities/${entityId}?tab=data`}
                size="xs"
                style={{ flexShrink: 0 }}
              >
                {t("entities.data.perspective.openEntity")}
              </Anchor>
            )}
          </Group>
          <Group gap={6} wrap="nowrap">
            <Text size="xs" c="dimmed" truncate>
              {entityLabel}
            </Text>
            <Text size="xs" c="dimmed" ff="monospace" truncate>
              {active.tableName}
            </Text>
          </Group>
        </Stack>
      }
      closeButtonProps={{ "aria-label": t("form.dialog.close") }}
    >
      <div ref={bodyRef} className={styles.perspectiveBody}>
        {active.failed ? (
          <Stack gap="sm" py="sm">
            <Text size="sm" c="dimmed">
              {t("entities.data.perspective.loadFailed")}
            </Text>
            <Group gap="xs">
              <Button type="button" size="xs" variant="default" onClick={retryActive}>
                {t("common.retry")}
              </Button>
              {frames.length > 1 && (
                <Button type="button" size="xs" variant="subtle" onClick={goBack}>
                  {t("entities.data.perspective.back")}
                </Button>
              )}
            </Group>
          </Stack>
        ) : active.loading || !active.row ? (
          <Loader
            size="sm"
            role="status"
            aria-label={t("entities.data.grid.loadingRecord")}
          />
        ) : (
          <dl className={styles.details}>
            {columns
              .filter((attribute) => Object.hasOwn(active.row!, attribute.name))
              .map((attribute) => {
                const row = active.row!;
                const rawVal = row[attribute.name];
                const plain = plainCellValue(row, attribute, withheld, t);
                const state = columnState(attribute, t);
                const title = attributeTitle(attribute);
                const hasDisplayName = Boolean(attribute.display_name?.trim());
                const isWithheld = withheld.includes(attribute.name);
                const refCell =
                  !isWithheld && attribute.type === "reference"
                    ? presentReferenceCell({
                        attribute,
                        value: rawVal,
                        references: active.references,
                        indexedByTable,
                      })
                    : null;
                const dictLabel = !isWithheld
                  ? dictionaryCodeLabel(attribute, rawVal)
                  : null;

                return (
                  <div key={attribute.name} className={styles.detailField}>
                    <dt>
                      <Text span size="sm" fw={600}>
                        {title}
                      </Text>
                      {hasDisplayName && (
                        <Text span size="xs" c="dimmed" ff="monospace">
                          {attribute.name}
                        </Text>
                      )}
                      {state && (
                        <Text span size="xs" c="dimmed">
                          {state}
                        </Text>
                      )}
                      {!plain.muted && (
                        <Tooltip label={t("entities.data.grid.copyValue", { field: title })}>
                          <ActionIcon
                            type="button"
                            variant="subtle"
                            size="sm"
                            color="gray"
                            aria-label={t("entities.data.grid.copyValue", { field: title })}
                            onClick={() => void copy(plain.text)}
                          >
                            <CopyIcon />
                          </ActionIcon>
                        </Tooltip>
                      )}
                    </dt>
                    <dd
                      data-json={attribute.type === "json" || undefined}
                      data-muted={plain.muted || undefined}
                    >
                      {refCell ? (
                        refCell.kind === "resolved" ? (
                          <UnstyledButton
                            type="button"
                            className={styles.drawerRefLink}
                            title={
                              refCell.titleText
                                ? `${refCell.titleText} · ${refCell.keyText} (${refCell.targetName})`
                                : `${refCell.keyText} (${refCell.targetName})`
                            }
                            onClick={() =>
                              pushFrame({
                                tableName: refCell.targetTable,
                                entityId: refCell.targetEntityId,
                                entityName: refCell.targetName,
                                locator: { row_id: refCell.entry.row_id },
                                narrow: rootNarrow,
                                previewTitle: refCell.titleText,
                              })
                            }
                          >
                            <span className={styles.refContent}>
                              <span className={styles.refTitle}>{refCell.titleText ?? refCell.keyText}</span>
                              <ArrowRightIcon size={13} className={styles.refArrow} aria-hidden />
                            </span>
                          </UnstyledButton>
                        ) : refCell.kind === "inaccessible" ? (
                          <span className={styles.refInaccessible}>
                            <span className={styles.refKey}>{refCell.keyText}</span>
                            <span className={styles.refMutedTag}>
                              {t("entities.access.cell.inaccessibleRecord")}
                            </span>
                          </span>
                        ) : refCell.clickable ? (
                          <UnstyledButton
                            type="button"
                            className={styles.drawerRefLink}
                            onClick={() =>
                              pushFrame({
                                tableName: refCell.targetTable,
                                entityId: refCell.targetEntityId,
                                entityName: refCell.targetName,
                                locator: {
                                  business_key: rawVal as string | number | bigint,
                                },
                                narrow: rootNarrow,
                              })
                            }
                          >
                            <span className={styles.refContent}>
                              <span className={styles.refTitle}>{refCell.keyText}</span>
                              <ArrowRightIcon size={13} className={styles.refArrow} aria-hidden />
                            </span>
                          </UnstyledButton>
                        ) : (
                          plain.text
                        )
                      ) : dictLabel ? (
                        <span title={`${dictLabel.label} (${dictLabel.code})`}>{dictLabel.label}</span>
                      ) : (
                        userLabel(row, attribute) ?? plain.text
                      )}
                    </dd>
                  </div>
                );
              })}
          </dl>
        )}
      </div>
    </Drawer>
  );
}
