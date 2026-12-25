"use client";

import { Button, Checkbox, Group, Menu, MultiSelect, Table, Text, TextInput, UnstyledButton } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useState } from "react";
import { CheckIcon, EyeOffIcon, KeyIcon, SearchIcon } from "@/components/icons";
import type { AccessLadder, AccessSummary, DataAttribute, PreviewAccessResponse } from "./accessTypes";
import { levelModeKind, levelOptionLabel } from "./accessLogic";
import {
  effectiveCeilingForColumn,
  formatMaskSample,
  type AccessWorkbenchSession,
  type WorkbenchSelection,
} from "./accessWorkbench";
import { attributeTitle } from "./entityPresentation";
import classes from "./AccessWorkbench.module.css";

type Props = {
  summary: AccessSummary;
  inspect: (selection: NonNullable<WorkbenchSelection>) => void;
};
type Translate = (key: string, options?: Record<string, unknown>) => string;

function title(ladder: AccessLadder) {
  return attributeTitle({ name: ladder.attribute_name, display_name: ladder.attribute_display_name });
}

function matches(ladder: AccessLadder, search: string) {
  return [title(ladder), ladder.attribute_name].some((value) =>
    value.toLowerCase().includes(search.trim().toLowerCase()),
  );
}

function FieldSearch({ search, set }: { search: string; set: (search: string) => void }) {
  const t = useTranslate();
  const label = t("entities.data.grid.findColumn");
  return (
    <TextInput
      type="search"
      size="sm"
      value={search}
      aria-label={label}
      placeholder={label}
      onChange={(event) => set(event.currentTarget.value)}
      leftSection={<SearchIcon size={16} />}
    />
  );
}

function FieldName({
  ladder,
  inspect,
  selected,
}: Pick<Props, "inspect"> & { ladder: AccessLadder; selected?: boolean }) {
  const t = useTranslate();
  return (
    <UnstyledButton
      type="button"
      className={classes.fieldName}
      data-selected={selected || undefined}
      title={title(ladder) + " · " + ladder.attribute_name + " · " + t("entities.access.ladders")}
      onClick={() => inspect({ kind: "ladder", attributeId: ladder.attribute_id })}
    >
      <Text size="sm" fw={500} truncate>
        {ladder.business_key && <KeyIcon size={13} />} {title(ladder)}
      </Text>
      {title(ladder) !== ladder.attribute_name && (
        <Text size="xs" c="dimmed" truncate>
          {ladder.attribute_name}
        </Text>
      )}
    </UnstyledButton>
  );
}

function statusOf(attr?: DataAttribute) {
  if (!attr) return "hidden";
  const p = attr.presentation;
  if (p?.row_varying || p?.may_be_withheld) return "varying";
  if (!p?.levels.length) return "visible";
  return p.levels.every((level) => level.mode === "clear") ? "clear" : "masked";
}

function maskLabel(t: Translate, level: { key: string; mode: unknown }) {
  if (level.mode === "clear") return t("entities.access.lens.original");
  if (!level.mode || typeof level.mode !== "object" || !("type" in level.mode)) return level.key;
  const mode = level.mode as Record<string, unknown>;
  const label = t("entities.access.mask." + mode.type);
  if (mode.type === "partial") {
    if (!mode.keep_first) return t("entities.access.lens.last", { count: mode.keep_last });
    if (!mode.keep_last) return t("entities.access.lens.first", { count: mode.keep_first });
    return t("entities.access.lens.partial", { first: mode.keep_first, last: mode.keep_last });
  }
  if (mode.type === "bucket") return label + " · " + mode.width;
  if (mode.type === "truncate_date") {
    const unit = mode.unit === "year" ? t("entities.access.workbench.unitY")
      : mode.unit === "month" ? t("entities.access.workbench.unitM") : t("entities.access.workbench.unitD");
    return label + " · " + unit;
  }
  return label;
}

export function presentationLabel(t: Translate, attr: DataAttribute) {
  const levels = attr.presentation?.levels ?? [];
  return [...new Set(levels.map((level) => maskLabel(t, level)))].join(" / ");
}

export function AccessFieldList({ summary, preview, inspect }: Props & { preview: PreviewAccessResponse }) {
  const t = useTranslate();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [writable, setWritable] = useState(false);
  const attrs = new Map(preview.schema.attributes.map((attr) => [attr.name, attr]));
  const rows = summary.ladders.map((ladder) => {
    const attr = attrs.get(ladder.attribute_name);
    return { ladder, attr, state: statusOf(attr) };
  });
  const filtered = rows.filter(
    (row) =>
      matches(row.ladder, search) &&
      (status === "all" || (status === "visible" ? !!row.attr : row.state === status)) &&
      (!writable || row.attr?.writable),
  );
  const filters = ["all", "visible", "clear", "masked", "varying", "hidden"];
  const count = (key: string) => {
    if (key === "all") return rows.length;
    if (key === "visible") return attrs.size;
    return rows.filter((row) => row.state === key).length;
  };
  const clear = () => {
    setSearch("");
    setStatus("all");
    setWritable(false);
  };

  return (
    <>
      <div className={classes.filterRow}>
        <FieldSearch search={search} set={setSearch} />
        <Group gap={4}>
          {filters.map((key) => (
            <button
              type="button"
              key={key}
              className={classes.filter}
              data-state={key}
              aria-pressed={status === key}
              onClick={() => setStatus(key === status ? "all" : key)}
            >
              {t("entities.access.lens." + key)}
              <b>{count(key)}</b>
            </button>
          ))}
        </Group>
        <Checkbox
          label={t("entities.access.lens.writableOnly")}
          size="xs"
          checked={writable}
          onChange={(event) => setWritable(event.currentTarget.checked)}
        />
      </div>
      {!filtered.length ? (
        <div className={classes.lensMessage}>
          {t(rows.length ? "common.noMatch" : "entities.access.ladders.empty")}
          {!!rows.length && (
            <Button type="button" variant="subtle" onClick={clear}>
              {t("common.filters.clear")}
            </Button>
          )}
        </div>
      ) : (
        <div className={classes.lensScroll}>
          <Table stickyHeader highlightOnHover className={classes.lensTable} miw={590}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w="26%">{t("entities.data.grid.columns")}</Table.Th>
                <Table.Th w="20%">{t("entities.access.lens.type")}</Table.Th>
                <Table.Th w="18%">{t("entities.access.lens.visibility")}</Table.Th>
                <Table.Th>{t("entities.access.ladders.mask")}</Table.Th>
                <Table.Th w="12%">{t("entities.access.action.write")}</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {filtered.map(({ ladder, attr, state }) => (
                <Table.Tr key={ladder.attribute_id}>
                  <Table.Td>
                    <FieldName ladder={ladder} inspect={inspect} />
                  </Table.Td>
                  <Table.Td>
                    {t("entities.attributeType." + ladder.type)}
                    {attr?.target && (
                      <Text size="xs" c="dimmed">
                        {attr.target.name || attr.target.table_name}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <span className={classes.status} data-state={state}>
                      {state === "hidden" && <EyeOffIcon size={13} />}
                      {t("entities.access.lens." + state)}
                    </span>
                  </Table.Td>
                  <Table.Td>
                    {(attr && presentationLabel(t, attr)) || "—"}
                    {attr?.presentation?.may_be_withheld && (
                      <Text size="xs" c="dimmed">
                        {t("entities.access.lens.mayWithhold")}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{attr?.writable ? t("entities.access.lens.writable") : "—"}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </div>
      )}
    </>
  );
}

export function AccessMatrix({
  summary,
  inspect,
  selection,
  dispatch,
  busy,
}: Props & {
  selection: WorkbenchSelection;
  dispatch: AccessWorkbenchSession["dispatch"];
  busy: boolean;
}) {
  const t = useTranslate();
  const [search, setSearch] = useState("");
  const [profileIds, setProfileIds] = useState<string[]>([]);
  const [different, setDifferent] = useState(false);
  const profiles = summary.profiles
    .filter((p) => !profileIds.length || profileIds.includes(p.id))
    .map((p) => ({ ...p, values: new Map(p.columns.map((c) => [c.attribute_id, c.level])) }));
  const ladders = summary.ladders.filter(
    (ladder) =>
      matches(ladder, search) &&
      (!different ||
        profiles.length < 2 ||
        new Set(profiles.map((p) => p.values.get(ladder.attribute_id))).size > 1),
  );

  return (
    <>
      <div className={classes.filterRow}>
        <FieldSearch search={search} set={setSearch} />
        <MultiSelect
          size="sm"
          searchable
          clearable
          aria-label={t("entities.access.profiles")}
          placeholder={profileIds.length ? undefined : t("entities.access.lens.allProfiles")}
          data={summary.profiles.map((p) => ({ value: p.id, label: p.name }))}
          value={profileIds}
          onChange={setProfileIds}
        />
        <Checkbox
          size="xs"
          disabled={profiles.length < 2}
          checked={profiles.length > 1 && different}
          label={t("entities.access.lens.differences")}
          onChange={(event) => setDifferent(event.currentTarget.checked)}
        />
      </div>
      {!ladders.length || !profiles.length ? (
        <div className={classes.lensMessage}>
          {t(
            !summary.ladders.length
              ? "entities.access.ladders.empty"
              : !summary.profiles.length
                ? "entities.access.profiles.empty"
                : "common.noMatch",
          )}
        </div>
      ) : (
        <div className={classes.lensScroll}>
          <Table className={classes.lensTable} stickyHeader highlightOnHover miw={220 + profiles.length * 175}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={220}>
                  {t("entities.data.grid.columns")} · {ladders.length}
                </Table.Th>
                {profiles.map((profile) => (
                  <Table.Th key={profile.id}>
                    <UnstyledButton
                      type="button"
                      className={classes.fieldName}
                      data-selected={(selection?.kind === "profile" && selection.id === profile.id) || undefined}
                      onClick={() => inspect({ kind: "profile", id: profile.id })}
                    >
                      <Text size="sm" fw={600} truncate title={profile.name}>
                        {profile.name}
                      </Text>
                      <Text size="xs" c="dimmed" truncate>
                        {profile.key}
                      </Text>
                    </UnstyledButton>
                  </Table.Th>
                ))}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {ladders.map((ladder) => {
                const attributeId = ladder.attribute_id;
                const cap = effectiveCeilingForColumn(summary.restrictions, attributeId);
                return (
                  <Table.Tr key={attributeId}>
                    <Table.Td>
                      <FieldName
                        inspect={inspect}
                        ladder={ladder}
                        selected={selection?.kind === "ladder" && selection.attributeId === attributeId}
                      />
                      {(cap.denied || cap.ceilingLevel) && (
                        <Text size="xs" c="orange">
                          {t("entities.access.lens.restricted")}
                        </Text>
                      )}
                    </Table.Td>
                    {profiles.map((profile) => {
                      const key = profile.values.get(attributeId);
                      const active = ladder.levels.find((level) => level.key === key);
                      const set = (level: string) => {
                        if (level !== (key ?? ""))
                          void dispatch({ kind: "set_profile_cell", profileId: profile.id, attributeId, level });
                      };
                      const label = (level: typeof active) =>
                        level
                          ? levelOptionLabel(t("entities.access.mask." + levelModeKind(level.mode)), level.key)
                          : t("entities.access.profiles.notInProfile");
                      return (
                        <Table.Td key={profile.id}>
                          <Menu position="bottom-start" withinPortal>
                            <Menu.Target>
                              <UnstyledButton
                                type="button"
                                className={classes.swatchCell}
                                disabled={busy}
                                data-state={!active ? "hidden" : active.mode === "clear" ? "clear" : "masked"}
                                aria-label={profile.name + " " + ladder.attribute_name}
                                title={label(active)}
                              >
                                <Text size="sm" truncate>
                                  {label(active)}
                                </Text>
                                {active && active.mode !== "clear" && (
                                  <Text size="xs" c="dimmed" truncate>
                                    {formatMaskSample(ladder, active.mode)}
                                  </Text>
                                )}
                              </UnstyledButton>
                            </Menu.Target>
                            <Menu.Dropdown>
                              <Menu.Item leftSection={!key && <CheckIcon size={14} />} onClick={() => set("")}>
                                {label(undefined)}
                              </Menu.Item>
                              {ladder.levels.map((level) => (
                                <Menu.Item
                                  key={level.key}
                                  leftSection={key === level.key && <CheckIcon size={14} />}
                                  rightSection={
                                    <Text size="xs" c="dimmed">
                                      {formatMaskSample(ladder, level.mode)}
                                    </Text>
                                  }
                                  onClick={() => set(level.key)}
                                >
                                  {label(level)}
                                </Menu.Item>
                              ))}
                            </Menu.Dropdown>
                          </Menu>
                        </Table.Td>
                      );
                    })}
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </div>
      )}
    </>
  );
}
