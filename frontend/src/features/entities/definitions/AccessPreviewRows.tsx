"use client";

import { Button, Drawer, Group, NativeSelect, Stack, Table, Text, TextInput, UnstyledButton } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useRef, useState } from "react";
import { ListTable } from "@/components/display/ListTable";
import { ArrowRightIcon, SearchIcon } from "@/components/icons";
import { subjectLabel } from "@/features/identity/subjectLabel";
import type { AccessSummary, DataAttribute, PreviewAccessResponse, PreviewRow } from "./accessTypes";
import {
  parseRuleTree,
  summarizeRuleCompact,
  type AccessWorkbenchSession,
  type SpecimenPin,
  type WorkbenchSelection,
} from "./accessWorkbench";
import { presentationLabel } from "./AccessFieldList";
import { EntityDataColumns } from "./EntityDataResults";
import { attributeTitle } from "./entityPresentation";
import { useEntityValuePresentation } from "./entityValuePresentation";
import classes from "./AccessWorkbench.module.css";

type Props = {
  summary: AccessSummary;
  inspect: (selection: NonNullable<WorkbenchSelection>) => void;
};

export function GrantList({ summary, ids, inspect }: Props & { ids: string[] }) {
  const t = useTranslate();
  const attributes = new Map(summary.ladders.map((item) => [item.attribute_id, item]));
  return (
    <Stack gap={0}>
      {!ids.length && (
        <Text size="sm" c="dimmed" p="sm">
          {t("entities.access.lens.noGrants")}
        </Text>
      )}
      {ids.map((id) => {
        const grant = summary.grants.find((item) => item.id === id);
        if (!grant)
          return (
            <Text key={id} size="sm" p="sm">
              {id}
            </Text>
          );
        const scheme = summary.profiles.find((item) => item.id === grant.profile_id);
        const rule = summarizeRuleCompact(
          parseRuleTree(grant.row_rule),
          t,
          (key) => attributes.get(key)?.attribute_display_name || attributes.get(key)?.attribute_name || key,
          (key) => attributes.get(key)?.type ?? null,
        );
        return (
          <UnstyledButton
            key={id}
            type="button"
            className={classes.grant}
            onClick={() => inspect({ kind: "grant", id })}
          >
            <div>
              <Text size="sm" fw={600}>
                {t("entities.access.subject." + grant.subject.type)} · {subjectLabel(t, grant.subject)}
              </Text>
              <Text size="sm">
                {scheme?.name ?? grant.profile_id} ·{" "}
                {grant.actions.map((action) => t("entities.access.action." + action)).join(" / ")}
              </Text>
              <Text size="xs" c="dimmed">
                {rule}
              </Text>
            </div>
            <ArrowRightIcon size={16} />
          </UnstyledButton>
        );
      })}
    </Stack>
  );
}

type Detail = { row: PreviewRow; attr: DataAttribute; number: number };

export function PreviewRows({
  summary,
  inspect,
  pin,
  preview,
  dispatch,
  fields,
  setFields,
  search,
  setSearch,
}: Props & {
  pin: Extract<SpecimenPin, { kind: "user" }>;
  preview: PreviewAccessResponse & { rows: NonNullable<PreviewAccessResponse["rows"]> };
  dispatch: AccessWorkbenchSession["dispatch"];
  search: string;
  setSearch: (value: string) => void;
  fields: string[] | null;
  setFields: (fields: string[] | null) => void;
}) {
  const t = useTranslate();
  const [detail, setDetail] = useState<Detail | null>(null);
  const detailTop = useRef<HTMLDivElement>(null);
  const { schema, rows } = preview;
  const items = rows.items;
  const presentation = useEntityValuePresentation({ kind: "preview", schema, rows: items });
  const query = search.trim().toLowerCase();
  const selected = fields ? new Set(fields) : null;
  const visible = schema.attributes.filter(attr => !selected || selected.has(attr.name));
  const keyName = summary.ladders.find(ladder => ladder.business_key)?.attribute_name;
  const businessKey = visible.find(attr => attr.name === keyName);
  const matches = visible.filter(attr =>
    [attr.name, attributeTitle(attr)].some(value => value.toLowerCase().includes(query)),
  );
  // Keep the record identifiable while searching for a field across many rows.
  const columns = matches.length && businessKey
    ? [businessKey, ...matches.filter(attr => attr !== businessKey)]
    : matches;
  const total = rows.total;
  const offset = rows.offset ?? (pin.page - 1) * pin.pageSize;
  function select(detail: Detail | null) {
    setDetail(detail);
    void dispatch({
      kind: "hover",
      hover: detail
        ? {
            kind: "cell",
            rowIndex: detail.number - offset - 1,
            attributeName: detail.attr.name,
            sources: detail.row.__sources?.[detail.attr.name] ?? [],
            withheld: presentation.cell(detail.row, detail.attr).status === "withheld",
          }
        : null,
    });
  }
  const close = () => select(null);
  const statusLabel = (status?: string) =>
    status === "inaccessible"
      ? t("entities.access.cell.inaccessibleRecord")
      : status === "unavailable"
        ? t("entities.access.lens.unavailable")
        : null;

  function showValue(row: PreviewRow, attr: DataAttribute) {
    const cell = presentation.cell(row, attr, true);
    const info = statusLabel(cell.status);
    return (
      <>
        <Text size="sm" c={cell.muted ? "dimmed" : undefined} className={classes.detailValue}>
          {cell.text}
        </Text>
        {cell.stored && cell.text !== cell.stored && (
          <Text size="xs" c="dimmed">
            {cell.stored}
          </Text>
        )}
        {info && (
          <Text size="xs" c="dimmed">
            {info}
          </Text>
        )}
      </>
    );
  }

  return (
    <>
      <div className={classes.filterRow}>
        <TextInput
          type="search"
          size="sm"
          leftSection={<SearchIcon size={16} />}
          aria-label={t("entities.data.grid.findColumn")}
          placeholder={t("entities.data.grid.findColumn")}
          value={search}
          onChange={(e) => setSearch(e.currentTarget.value)}
        />
        <EntityDataColumns schema={schema} visibleFields={fields} onChange={setFields} />
        <Text size="xs" c="dimmed">
          {t("entities.access.lens.sourceHint")}
        </Text>
      </div>
      {!columns.length && schema.attributes.length > 0 ? (
        <div className={classes.lensMessage}>
          {t("common.noMatch")}
          <Button
            type="button"
            variant="subtle"
            onClick={() => {
              setSearch("");
              setFields(null);
            }}
          >
            {t("common.filters.clear")}
          </Button>
        </div>
      ) : (
        <div className={classes.rowGrid} data-key={!!businessKey || undefined}>
          <ListTable
            columnCount={columns.length + 1}
            minWidth={80 + columns.length * 165}
            list={{
              page: pin.page,
              pageSize: pin.pageSize,
              total,
              setPage: (page) => void dispatch({ kind: "preview_page", page }),
              reload: () => void dispatch({ kind: "refresh_preview" }),
              presentation: { state: total === 0 ? "empty" : "ready", refreshing: false },
            }}
            pageSizeControl={
              <NativeSelect
                size="xs"
                aria-label={t("entities.data.grid.pageSize")}
                data={["25", "50"]}
                value={String(pin.pageSize)}
                onChange={(e) =>
                  void dispatch({
                    kind: "preview_page",
                    page: 1,
                    pageSize: e.currentTarget.value === "50" ? 50 : 25,
                  })
                }
              />
            }
            head={
              <Table.Tr>
                <Table.Th w={80}>#</Table.Th>
                {columns.map((attr) => (
                  <Table.Th key={attr.name}>
                    <Text size="sm" fw={600} truncate title={attributeTitle(attr)}>
                      {attributeTitle(attr)}
                    </Text>
                    {attributeTitle(attr) !== attr.name && (
                      <Text size="xs" c="dimmed" truncate title={attr.name}>
                        {attr.name}
                      </Text>
                    )}
                    {attr.presentation?.row_varying ? (
                      <Text size="xs" c="orange">
                        {t("entities.access.lens.varying")}
                      </Text>
                    ) : (
                      attr.presentation?.levels.some((level) => level.mode !== "clear") && (
                        <Text size="xs" c="blue">
                          {t("entities.access.cell.masked")}
                        </Text>
                      )
                    )}
                  </Table.Th>
                ))}
              </Table.Tr>
            }
          >
            {items.map((row, index) => {
              const number = offset + index + 1;
              return (
                <Table.Tr key={number}>
                  <Table.Td>{number}</Table.Td>
                  {columns.map((attr) => {
                    const cell = presentation.cell(row, attr);
                    const info = statusLabel(cell.status);
                    return (
                      <Table.Td key={attr.name}>
                        <UnstyledButton
                          type="button"
                          className={classes.dataCell}
                          title={cell.hint ?? cell.text}
                          aria-label={
                            number + " · " + attributeTitle(attr) + " · " + cell.text + (info ? " · " + info : "")
                          }
                          onClick={() => select({ row, attr, number })}
                        >
                          <Text size="sm" truncate c={cell.muted ? "dimmed" : undefined}>
                            {cell.text}
                          </Text>
                          {info && (
                            <Text size="xs" truncate c="dimmed">
                              {info}
                            </Text>
                          )}
                        </UnstyledButton>
                      </Table.Td>
                    );
                  })}
                </Table.Tr>
              );
            })}
            {total > 0 && !items.length && (
              <Table.Tr>
                <Table.Td colSpan={columns.length + 1}>
                  <Button
                    type="button"
                    variant="subtle"
                    onClick={() => void dispatch({ kind: "preview_page", page: 1 })}
                  >
                    {t("entities.access.lens.firstPage")}
                  </Button>
                </Table.Td>
              </Table.Tr>
            )}
          </ListTable>
        </div>
      )}
      <Drawer
        opened={!!detail}
        onClose={close}
        position="right"
        size="min(30rem, 100vw)"
        title={t("entities.access.lens.detail") + " #" + (detail?.number ?? "")}
      >
        {detail && (
          <Stack gap="sm">
            <div ref={detailTop} className={classes.selectedCell}>
              <Group justify="space-between" align="baseline">
                <Text size="sm" fw={600}>
                  {attributeTitle(detail.attr)}
                </Text>
                <Text size="xs" c="dimmed">
                  {detail.attr.name}
                </Text>
              </Group>
              {showValue(detail.row, detail.attr)}
              <Text size="xs" mt="xs" c="dimmed">
                {detail.attr.presentation?.row_varying && t("entities.access.lens.varying") + " · "}
                {presentationLabel(t, detail.attr)}
              </Text>
            </div>
            <Text size="sm" fw={600}>
              {t("entities.access.lens.sources")}
            </Text>
            <GrantList
              summary={summary}
              ids={detail.row.__sources?.[detail.attr.name] ?? []}
              inspect={(selection) => {
                close();
                inspect(selection);
              }}
            />
            <Text size="sm" fw={600} mt="sm">
              {t("entities.access.lens.record")}
            </Text>
            <div>
              {schema.attributes.map((attr) => (
                <UnstyledButton
                  type="button"
                  key={attr.name}
                  className={classes.detailRow}
                  aria-pressed={attr.name === detail.attr.name}
                  onClick={() => {
                    select({ ...detail, attr });
                    detailTop.current?.scrollIntoView({ block: "center" });
                  }}
                >
                  <div>
                    <Text size="sm">{attributeTitle(attr)}</Text>
                    <Text size="xs" c="dimmed">
                      {attr.name}
                    </Text>
                  </div>
                  <div>{showValue(detail.row, attr)}</div>
                </UnstyledButton>
              ))}
            </div>
          </Stack>
        )}
      </Drawer>
    </>
  );
}
