"use client";

import {
  Button,
  Combobox,
  Flex,
  Group,
  Input,
  InputBase,
  Pill,
  PillsInput,
  Stack,
  Text,
  useCombobox,
  type BoxProps,
  type MantineStyleProp,
} from "@mantine/core";
import { useTranslate } from "@refinedev/core";
import {
  useEffect,
  useState,
  type FocusEventHandler,
  type ReactNode,
} from "react";

import { useViewerScope } from "@/features/identity/useViewerScope";
import { FieldChrome } from "@/components/form/FieldChrome";
import { FieldMode } from "@/components/form/FieldMode";
import { CheckIcon } from "@/components/icons";
import {
  collectNotes,
  joinDescribedBy,
  type FieldChromeProps,
} from "@/components/form/fieldNotes";
import {
  resolutionFailure,
  type Resolution,
  type RecordOption,
  type RecordPickerAdapter,
  type PagedRecordPickerAdapter,
} from "@/components/form/recordPickerAdapters";

export type { RecordOption, RecordPickerAdapter } from "@/components/form/recordPickerAdapters";

export const RECORD_PICKER_DEBOUNCE_MS = 250;

type SearchStatus = "searching" | "ready" | "error";

type FormPassthrough = {
  defaultValue?: unknown;
  checked?: unknown;
  defaultChecked?: unknown;
};

type Chrome = FieldChromeProps & {
  adapter: RecordPickerAdapter | PagedRecordPickerAdapter;
  editable: boolean;
  label?: ReactNode;
  description?: ReactNode;
  required?: boolean;
  error?: ReactNode;
  disabled?: boolean;
  excludeIds?: readonly string[];
  placeholder?: string;
  id?: string;
  w?: BoxProps["w"];
  style?: MantineStyleProp;
  known?: readonly RecordOption[];
  onBlur?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
  onFocus?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
};

type SingleSelection =
  | { clearable?: false; onChange?: (value: string, option: RecordOption) => void }
  | { clearable: true; onChange?: (value: string | null, option: RecordOption | null) => void };

export type RecordPickerProps = Chrome & FormPassthrough & SingleSelection & {
  value?: string | null;
};

export type RecordMultiPickerProps = Chrome &
  FormPassthrough & {
    clearable?: boolean;
    value?: readonly string[];
    onChange?: (value: string[]) => void;
  };

function useResolved(
  adapter: RecordPickerAdapter | PagedRecordPickerAdapter,
  ids: readonly string[],
  known: readonly RecordOption[] | undefined,
) {
  const t = useTranslate();
  const viewer = useViewerScope();
  const [result, setResult] = useState({ adapter, viewer, entries: new Map<string, Resolution>() });
  const entries = result.adapter === adapter && result.viewer === viewer
    ? result.entries : new Map<string, Resolution>();
  const embedded = new Map(known?.map(option => [option.id, option]));
  const selection = JSON.stringify(ids);
  const pending = JSON.stringify([...new Set(ids.filter(id => !embedded.has(id) && !entries.has(id)))]);
  useEffect(() => {
    const selected = new Set<string>(JSON.parse(selection));
    setResult(previous => {
      if (previous.viewer !== viewer || previous.adapter !== adapter) {
        return { adapter, viewer, entries: new Map() };
      }
      const kept = new Map([...previous.entries].filter(([id]) => selected.has(id)));
      return kept.size === previous.entries.size ? previous : { adapter, viewer, entries: kept };
    });
  }, [selection, viewer, adapter]);

  useEffect(() => {
    const missing: string[] = JSON.parse(pending);
    if (!missing.length) return;
    const controller = new AbortController();
    function accept(found: Resolution[]) {
      if (controller.signal.aborted) return;
      const byId = new Map(found.map(item => [item.id, item]));
      setResult(previous => {
        const next = new Map(previous.entries);
        for (const id of missing) next.set(id, byId.get(id) ?? { id, error: "unavailable" });
        return { adapter, viewer, entries: next };
      });
    }
    void adapter.resolve(missing, controller.signal).then(accept, error => {
      accept(missing.map(id => resolutionFailure(id, error)));
    });
    return () => controller.abort();
  }, [adapter, viewer, pending]);

  function get(id: string) {
    const item = embedded.get(id) ?? entries.get(id);
    return item && !("error" in item) ? item : undefined;
  }
  const retryable = ids.filter(id => {
    const item = entries.get(id);
    return !embedded.has(id) && item && "error" in item && item.retry;
  });
  return {
    get,
    label(id: string) {
      const option = get(id);
      if (option) return <OptionLabel option={option} />;
      const item = entries.get(id);
      return item && "error" in item
        ? <span>{t(`recordPicker.${item.error}`)} ({id})</span>
        : <span>{t("common.loading")}</span>;
    },
    retry: retryable.length ? (
      <Button type="button" variant="subtle" size="xs" onClick={() => {
        const next = new Map(entries);
        for (const id of retryable) next.delete(id);
        setResult({ adapter, viewer, entries: next });
      }}>{t("common.retry")}</Button>
    ) : null,
    remember(option: RecordOption) {
      setResult({ adapter, viewer, entries: new Map(entries).set(option.id, option) });
    },
  };
}

function useRecordSearch(
  adapter: RecordPickerAdapter | PagedRecordPickerAdapter,
  query: string,
  active: boolean,
  retryNonce: number,
) {
  const viewer = useViewerScope();
  const [options, setOptions] = useState<RecordOption[]>([]);
  const [status, setStatus] = useState<SearchStatus>("searching");
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setOffset(0);
    setOptions([]);
    setNextOffset(null);
  }, [active, adapter, query, viewer]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const delay = !query.trim() || offset ? 0 : RECORD_PICKER_DEBOUNCE_MS;
    setStatus("searching");
    const timer = window.setTimeout(async () => {
      const { signal } = controller;
      try {
        const page = "searchPage" in adapter
          ? await adapter.searchPage(query.trim(), offset, signal)
          : { items: await adapter.search(query.trim(), signal), nextOffset: null };
        if (signal.aborted) return;
        setOptions(previous => offset ? [...previous, ...page.items] : page.items);
        setNextOffset(page.nextOffset);
        setStatus("ready");
      } catch {
        if (!signal.aborted) setStatus("error");
      }
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [active, adapter, query, retryNonce, offset, viewer]);

  const t = useTranslate();
  const more = status === "ready" && nextOffset != null ? (
    <Combobox.Footer>
      <Button type="button" variant="subtle" size="xs" onMouseDown={e => e.preventDefault()}
        onClick={() => setOffset(nextOffset)}>{t("recordPicker.more")}</Button>
    </Combobox.Footer>
  ) : null;
  return { options, status, more };
}

function OptionLabel({ option }: { option: RecordOption }) {
  return (
    <Flex component="span" gap={6} wrap="nowrap" align="baseline">
      <Text size="sm" component="span">
        {option.name}
      </Text>
      {option.key && option.key !== option.name ? (
        <Text size="xs" c="dimmed" ff="monospace" component="span">{option.key}</Text>
      ) : null}
    </Flex>
  );
}

function SearchState({
  status,
  empty,
  onRetry,
}: {
  status: SearchStatus;
  empty: boolean;
  onRetry: () => void;
}) {
  const t = useTranslate();
  if (status === "searching") {
    return <Combobox.Empty>{t("recordPicker.searching")}</Combobox.Empty>;
  }
  if (status === "error") {
    return (
      <Combobox.Empty>
        <Stack gap={6} align="flex-start">
          <Text size="sm">{t("common.error.loadFailed")}</Text>
          <Button
            type="button"
            size="xs"
            variant="light"
            onMouseDown={(event) => event.preventDefault()}
            onClick={onRetry}
          >
            {t("common.retry")}
          </Button>
        </Stack>
      </Combobox.Empty>
    );
  }
  if (empty) {
    return <Combobox.Empty>{t("recordPicker.empty")}</Combobox.Empty>;
  }
  return null;
}

function visibleOptions(options: readonly RecordOption[], excludeIds: readonly string[] | undefined) {
  if (!excludeIds || excludeIds.length === 0) return options;
  const excluded = new Set(excludeIds);
  return options.filter((option) => !excluded.has(option.id));
}

type Resolved = ReturnType<typeof useResolved>;

export function RecordPicker({
  adapter,
  editable,
  label,
  description,
  helper,
  notes,
  openSignal,
  bare = false,
  required,
  error,
  disabled = false,
  excludeIds,
  placeholder,
  value,
  onBlur,
  onFocus,
  known,
  w,
  style,
  id,
  ...selection
}: RecordPickerProps) {
  const selectedId = value != null && value !== "" ? value : null;
  const resolved = useResolved(adapter, selectedId ? [selectedId] : [], known);
  const merged = bare ? [] : collectNotes(error, notes);
  const field = (
    <FieldMode
      editable={editable}
      label={label}
      description={bare ? undefined : description}
      helper={bare ? undefined : helper}
      notes={merged}
      openSignal={openSignal}
      value={selectedId ? resolved.label(selectedId) : undefined}
      style={style}
      w={w}
    >
      <FieldChrome
        label={label}
        description={description}
        helper={helper}
        notes={merged}
        required={required}
        id={id}
        openSignal={openSignal}
        editSignal={value}
        bare={bare}
      >
        {({ id: controlId, invalid, describedBy }) => (
          <SingleControl
            {...selection}
            id={controlId}
            invalid={invalid}
            describedBy={describedBy}
            adapter={adapter}
            disabled={disabled}
            excludeIds={excludeIds}
            placeholder={placeholder}
            selectedId={selectedId}
            resolved={resolved}
            onBlur={onBlur}
            onFocus={onFocus}
          />
        )}
      </FieldChrome>
    </FieldMode>
  );
  return <>{field}{resolved.retry}</>;
}

function SingleControl({
  id,
  invalid,
  describedBy,
  adapter,
  disabled,
  clearable,
  excludeIds,
  placeholder,
  selectedId,
  resolved,
  onChange,
  onBlur,
  onFocus,
}: SingleSelection & {
  id: string;
  invalid: boolean;
  describedBy?: string;
  adapter: RecordPickerAdapter | PagedRecordPickerAdapter;
  disabled: boolean;
  excludeIds?: readonly string[];
  placeholder?: string;
  selectedId: string | null;
  resolved: Resolved;
  onBlur?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
  onFocus?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
}) {
  const t = useTranslate();
  const [search, setSearch] = useState("");
  const [active, setActive] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);
  const combobox = useCombobox({
    onDropdownOpen: () => {
      setActive(true);
      combobox.selectFirstOption();
    },
    onDropdownClose: () => {
      setActive(false);
      setSearch("");
      combobox.resetSelectedOption();
    },
  });
  const { options, status, more } = useRecordSearch(adapter, search, active, retryNonce);
  const shown = visibleOptions(options, excludeIds);
  const showClear = clearable && selectedId != null && !disabled;
  const prompt = placeholder ?? t("recordPicker.placeholder");

  return (
    <Combobox
      store={combobox}
      withinPortal
      onOptionSubmit={(next) => {
        const option = shown.find(item => item.id === next)!;
        resolved.remember(option);
        onChange?.(next, option);
        combobox.closeDropdown();
      }}
    >
      <Combobox.Target targetType="button">
        <InputBase
          id={id}
          component="button"
          type="button"
          pointer
          disabled={disabled}
          error={invalid || undefined}
          aria-describedby={describedBy}
          rightSection={
            showClear ? (
              <Combobox.ClearButton
                onClear={() => {
                  onChange?.(null, null);
                  setSearch("");
                }}
              />
            ) : (
              <Combobox.Chevron />
            )
          }
          rightSectionPointerEvents={showClear ? "all" : "none"}
          onClick={() => {
            if (!disabled) combobox.toggleDropdown();
          }}
          onFocus={onFocus}
          onBlur={onBlur}
        >
          {selectedId ? resolved.label(selectedId) : (
            <Input.Placeholder>{prompt}</Input.Placeholder>
          )}
        </InputBase>
      </Combobox.Target>
      <Combobox.Dropdown>
        <Combobox.Search
          value={search}
          placeholder={prompt}
          aria-label={prompt}
          onChange={(event) => {
            setSearch(event.currentTarget.value);
            combobox.updateSelectedOptionIndex();
          }}
        />
        <Combobox.Options>
          <SearchState
            status={status}
            empty={!shown.length && !more}
            onRetry={() => setRetryNonce((value) => value + 1)}
          />
          {status === "ready"
            ? shown.map((option) => (
                <Combobox.Option value={option.id} key={option.id} active={option.id === selectedId}>
                  <OptionLabel option={option} />
                </Combobox.Option>
              ))
            : null}
        </Combobox.Options>
        {more}
      </Combobox.Dropdown>
    </Combobox>
  );
}

export function RecordMultiPicker({
  adapter,
  editable,
  label,
  description,
  helper,
  notes,
  openSignal,
  bare = false,
  required,
  error,
  disabled = false,
  clearable = false,
  excludeIds,
  placeholder,
  value,
  onChange,
  onBlur,
  onFocus,
  known,
  w,
  style,
  id,
}: RecordMultiPickerProps) {
  const ids = (value ?? []).filter((item) => item !== "");
  const resolved = useResolved(adapter, ids, known);
  const merged = bare ? [] : collectNotes(error, notes);
  const display =
    ids.length === 0 ? undefined : (
      <Stack gap={4}>
        {ids.map((item, index) => <div key={`${index}:${item}`}>{resolved.label(item)}</div>)}
      </Stack>
    );
  const field = (
    <FieldMode
      editable={editable}
      label={label}
      description={bare ? undefined : description}
      helper={bare ? undefined : helper}
      notes={merged}
      openSignal={openSignal}
      value={display}
      style={style}
      w={w}
    >
      <FieldChrome
        label={label}
        description={description}
        helper={helper}
        notes={merged}
        required={required}
        id={id}
        openSignal={openSignal}
        editSignal={value}
        bare={bare}
      >
        {({ id: controlId, invalid, describedBy }) => (
          <MultiControl
            id={controlId}
            invalid={invalid}
            describedBy={describedBy}
            adapter={adapter}
            disabled={disabled}
            clearable={clearable}
            excludeIds={excludeIds}
            placeholder={placeholder}
            ids={ids}
            resolved={resolved}
            onChange={onChange}
            onBlur={onBlur}
            onFocus={onFocus}
          />
        )}
      </FieldChrome>
    </FieldMode>
  );
  return <>{field}{resolved.retry}</>;
}

function MultiControl({
  id,
  invalid,
  describedBy,
  adapter,
  disabled,
  clearable,
  excludeIds,
  placeholder,
  ids,
  resolved,
  onChange,
  onBlur,
  onFocus,
}: {
  id: string;
  invalid: boolean;
  describedBy?: string;
  adapter: RecordPickerAdapter | PagedRecordPickerAdapter;
  disabled: boolean;
  clearable: boolean;
  excludeIds?: readonly string[];
  placeholder?: string;
  ids: readonly string[];
  resolved: Resolved;
  onChange?: (value: string[]) => void;
  onBlur?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
  onFocus?: FocusEventHandler<HTMLButtonElement | HTMLInputElement>;
}) {
  const t = useTranslate();
  const [search, setSearch] = useState("");
  const [active, setActive] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);
  const combobox = useCombobox({
    onDropdownOpen: () => {
      setActive(true);
      combobox.selectFirstOption();
    },
    onDropdownClose: () => {
      setActive(false);
      setSearch("");
      combobox.resetSelectedOption();
    },
  });
  const { options, status, more } = useRecordSearch(adapter, search, active, retryNonce);
  const shown = visibleOptions(options, excludeIds);
  const prompt = placeholder ?? t("recordPicker.placeholder");
  const showClear = clearable && ids.length > 0 && !disabled;

  function toggle(next: string) {
    if (ids.includes(next)) {
      onChange?.(ids.filter(item => item !== next));
      return;
    }
    resolved.remember(shown.find(item => item.id === next)!);
    onChange?.([...ids, next]);
  }

  return (
    <Combobox store={combobox} withinPortal onOptionSubmit={toggle}>
      <Combobox.DropdownTarget>
        <PillsInput
          id={id}
          disabled={disabled}
          error={invalid || undefined}
          pointer
          onClick={() => {
            if (!disabled) combobox.openDropdown();
          }}
          rightSection={
            showClear ? (
              <Combobox.ClearButton
                onClear={() => {
                  onChange?.([]);
                  setSearch("");
                }}
              />
            ) : (
              <Combobox.Chevron />
            )
          }
          rightSectionPointerEvents={showClear ? "all" : "none"}
        >
          <Pill.Group>
            {ids.map((item, index) => {
              const option = resolved.get(item);
              return (
                <Pill
                  key={`${index}:${item}`}
                  withRemoveButton={!disabled}
                  onRemove={() => onChange?.(ids.filter((current) => current !== item))}
                  removeButtonProps={{
                    "aria-label": `${t("recordPicker.remove")} ${option?.name ?? item}`,
                    "aria-hidden": false,
                  }}
                >
                  {resolved.label(item)}
                </Pill>
              );
            })}
            <Combobox.EventsTarget>
              <PillsInput.Field
                id={id}
                disabled={disabled}
                value={search}
                placeholder={ids.length === 0 ? prompt : undefined}
                aria-describedby={joinDescribedBy(describedBy)}
                onFocus={(event) => {
                  onFocus?.(event);
                  if (!disabled) combobox.openDropdown();
                }}
                onBlur={(event) => {
                  onBlur?.(event);
                  combobox.closeDropdown();
                }}
                onChange={(event) => {
                  setSearch(event.currentTarget.value);
                  combobox.openDropdown();
                  combobox.updateSelectedOptionIndex();
                }}
                onKeyDown={(event) => {
                  if (event.key === "Backspace" && search.length === 0 && ids.length > 0) {
                    event.preventDefault();
                    onChange?.(ids.slice(0, -1));
                  }
                }}
              />
            </Combobox.EventsTarget>
          </Pill.Group>
        </PillsInput>
      </Combobox.DropdownTarget>
      <Combobox.Dropdown>
        <Combobox.Options>
          <SearchState
            status={status}
            empty={!shown.length && !more}
            onRetry={() => setRetryNonce((value) => value + 1)}
          />
          {status === "ready"
            ? shown.map((option) => (
                <Combobox.Option
                  value={option.id}
                  key={option.id}
                  active={ids.includes(option.id)}
                >
                  <Group gap="sm" wrap="nowrap">
                    {ids.includes(option.id) ? <CheckIcon size={12} /> : null}
                    <OptionLabel option={option} />
                  </Group>
                </Combobox.Option>
              ))
            : null}
        </Combobox.Options>
        {more}
      </Combobox.Dropdown>
    </Combobox>
  );
}
