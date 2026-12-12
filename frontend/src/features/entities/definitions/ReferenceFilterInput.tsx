"use client";

import { Combobox, Loader, Text, TextInput, useCombobox } from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { queryDataRows } from "@/features/entities/definitions/accessApi";
import type { DataAttribute } from "@/features/entities/definitions/accessTypes";
import type { DataSchemaBody } from "@/features/entities/definitions/accessLogic";
import type { DataFilter } from "@/features/entities/definitions/entityDataQuery";

type Option = {
  key: string;
  label: string | null;
};

type Props = {
  field: DataAttribute;
  label: string;
  value: string;
  onChange: (value: string) => void;
  submit: () => void;
  compact?: boolean;
  disabled?: boolean;
  narrow?: DataSchemaBody;
};

export function ReferenceFilterInput({
  field,
  label,
  value,
  onChange,
  submit,
  compact,
  disabled,
  narrow,
}: Props) {
  const t = useTranslate();
  const combobox = useCombobox({
    onDropdownClose: () => combobox.resetSelectedOption(),
  });
  const [options, setOptions] = useState<Option[]>([]);
  const [loading, setLoading] = useState(false);
  const [lookupFailed, setLookupFailed] = useState(false);
  const [focused, setFocused] = useState(false);
  const requestId = useRef(0);

  const target = field.target;
  const targetTable = target?.table_name ?? null;
  const bk = target?.business_key ?? null;
  const titleAttr = target?.title_attribute ?? null;
  const isIntegerKey = field.operators?.includes("gt") && !field.operators?.includes("contains");

  useEffect(() => {
    if (!focused || disabled || !targetTable || !bk) return;
    const trimmed = value.trim();
    const id = ++requestId.current;

    const timer = window.setTimeout(() => {
      setLoading(true);
      setLookupFailed(false);
      const fields = ["row_id", bk, ...(titleAttr && titleAttr !== bk ? [titleAttr] : [])];
      let filters: DataFilter | undefined;
      if (trimmed) {
        const clauses: DataFilter[] = [];
        if (titleAttr) {
          clauses.push({ field: titleAttr, op: "contains", value: trimmed });
        }
        if (isIntegerKey) {
          if (/^-?\d+$/.test(trimmed)) {
            clauses.push({ field: bk, op: "eq", value: Number(trimmed) });
          }
        } else {
          clauses.push({ field: bk, op: "contains", value: trimmed });
        }
        if (clauses.length === 1) filters = clauses[0];
        else if (clauses.length > 1) filters = { any: clauses };
      }

      void queryDataRows(targetTable, {
        fields,
        filters,
        limit: 20,
        include_total: false,
        ...narrow,
      })
        .then((res) => {
          if (requestId.current !== id) return;
          const next: Option[] = [];
          for (const row of res.items) {
            const rawKey = row[bk];
            if (rawKey === null || rawKey === undefined || rawKey === "") continue;
            const keyStr = String(rawKey);
            const rawTitle = titleAttr ? row[titleAttr] : null;
            const labelStr =
              rawTitle !== null && rawTitle !== undefined && String(rawTitle) !== "" && String(rawTitle) !== keyStr
                ? String(rawTitle)
                : null;
            next.push({ key: keyStr, label: labelStr });
          }
          setLookupFailed(false);
          setOptions(next);
          setLoading(false);
        })
        .catch(() => {
          if (requestId.current !== id) return;
          setLookupFailed(true);
          setOptions([]);
          setLoading(false);
        });
    }, 200);

    return () => window.clearTimeout(timer);
  }, [bk, disabled, focused, isIntegerKey, narrow, targetTable, titleAttr, value]);

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter" && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.stopPropagation();
      combobox.closeDropdown();
      submit();
    }
  }

  return (
    <Combobox
      store={combobox}
      withinPortal
      onOptionSubmit={(selectedKey) => {
        onChange(selectedKey);
        combobox.closeDropdown();
      }}
    >
      <Combobox.Target>
        <TextInput
          type="text"
          label={compact ? undefined : label}
          aria-label={label}
          placeholder={compact ? label : undefined}
          value={value}
          disabled={disabled}
          error={lookupFailed ? t("entities.data.query.referenceLookupFailed") : undefined}
          rightSection={loading ? <Loader size="xs" /> : undefined}
          onFocus={() => {
            setFocused(true);
            combobox.openDropdown();
          }}
          onBlur={() => {
            setFocused(false);
            combobox.closeDropdown();
          }}
          onChange={(event) => {
            onChange(event.currentTarget.value);
            combobox.openDropdown();
          }}
          onKeyDown={handleKeyDown}
        />
      </Combobox.Target>
      {(options.length > 0 || loading) && (
        <Combobox.Dropdown>
          <Combobox.Options mah={220} style={{ overflowY: "auto" }}>
            {options.map((opt) => (
              <Combobox.Option key={opt.key} value={opt.key}>
                {opt.label ? (
                  <div>
                    <Text size="sm" truncate>
                      {opt.label}
                    </Text>
                    <Text size="xs" c="dimmed" ff="monospace" truncate>
                      {opt.key}
                    </Text>
                  </div>
                ) : (
                  <Text size="sm" ff="monospace" truncate>
                    {opt.key}
                  </Text>
                )}
              </Combobox.Option>
            ))}
          </Combobox.Options>
        </Combobox.Dropdown>
      )}
    </Combobox>
  );
}
