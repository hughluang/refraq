"use client";

import { Accordion, Button, Code, Group, Pagination, Paper, SegmentedControl, Stack, Text, TextInput, UnstyledButton } from "@mantine/core";
import { useNotification, useTranslate } from "@refinedev/core";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { StatusBadge } from "@/components/display/StatusBadge";
import { checkCapture } from "@/features/sources/api/sources";
import {
  buildPrecheckReadinessBrief,
  hasPrecheckFailures,
  precheckConstraintKey,
} from "@/features/sources/precheckReadinessBrief";
import {
  getPrecheckRemediation,
  getTableCauseRemediationKey,
} from "@/features/sources/precheckRemediation";
import { copyText } from "@/lib/copy-text";
import type { Tone } from "@/components/display/statusTone";
import type {
  CaptureCheckItem,
  CaptureCheckResult,
  CaptureCheckStage,
  CaptureCheckStageStatus,
  CaptureCheckTable,
  CaptureCheckTables,
  CaptureCredential,
  Engine,
  SourceAccess,
} from "@/features/sources/types";

type Props = {
  sourceId: string;
  sourceName?: string;
  engine: Engine;
  endpointAccess?: SourceAccess | null;
  captureCredential?: CaptureCredential;
  disabled: boolean;
  validate: () => boolean;
  buttonLabel?: string;
};

const TONE: Record<CaptureCheckItem["result"], Tone> = {
  pass: "success",
  fail: "danger",
  blocked: "neutral",
  not_applicable: "neutral",
};

export function SourceCapturePrecheck({
  sourceId,
  sourceName,
  engine,
  endpointAccess,
  captureCredential,
  disabled,
  validate,
  buttonLabel,
}: Props) {
  const t = useTranslate();
  const { open } = useNotification();
  const generation = useRef(0);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<"failed" | "timeout" | "unavailable" | null>(null);
  const [result, setResult] = useState<CaptureCheckResult | null>(null);
  const [reportKey, setReportKey] = useState(0);
  const fingerprint = JSON.stringify({ sourceId, engine, captureCredential });

  useLayoutEffect(() => {
    setResult(null);
    setFailure(null);
    return () => { generation.current += 1; };
  }, [fingerprint]);

  async function check() {
    if (!validate()) return;
    const attempt = ++generation.current;
    setPending(true);
    setFailure(null);
    setResult(null);
    const body = captureCredential ? { capture_credential: captureCredential } : {};
    try {
      const next = await checkCapture(sourceId, body);
      if (attempt !== generation.current) return;
      if (next.stages?.length) {
        setReportKey((key) => key + 1);
        setResult(next);
        return;
      }
      const code = next.code === "SOURCE_CAPTURE_CHECK_TIMEOUT" ? "timeout" : next.ok ? "unavailable" : "failed";
      setFailure(code);
      open?.({ type: "error", message: t(`sources.precheck.${code}`) });
    } catch {
      if (attempt !== generation.current) return;
      setFailure("unavailable");
      open?.({ type: "error", message: t("sources.precheck.unavailable") });
    } finally {
      if (attempt === generation.current) setPending(false);
    }
  }

  const report = result?.stages?.length ? result : null;
  const reportNode = report?.stages ? (
    <CaptureCheckReport
      key={reportKey}
      result={report}
      stages={report.stages}
      engine={report.engine ?? engine}
      sourceId={sourceId}
      sourceName={sourceName}
      endpointAccess={endpointAccess}
    />
  ) : null;

  return (
    <Stack gap="sm">
      <Group gap="sm" align="center">
        <Button type="button" size="sm" variant="light" disabled={disabled} loading={pending} onClick={() => void check()}>
          {buttonLabel ?? t("sources.precheck.check")}
        </Button>
        <span role="status" aria-live="polite">
          {failure && <StatusBadge tone="danger" labelKey={`sources.precheck.${failure}`} />}
        </span>
      </Group>
      {reportNode && (
        <Paper withBorder p="md" radius="sm" aria-label={t("sources.precheck.title")}>
          <Stack gap="sm">
            <Group justify="space-between" align="center" gap="sm">
              <Text fw={600} size="sm">{t("sources.precheck.title")}</Text>
              <Button type="button" size="compact-xs" variant="subtle" onClick={() => setResult(null)}>
                {t("form.dialog.close")}
              </Button>
            </Group>
            {reportNode}
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}

function CaptureCheckReport({
  result, stages, engine, sourceId, sourceName, endpointAccess,
}: {
  result: CaptureCheckResult;
  stages: CaptureCheckStage[];
  engine: string;
  sourceId: string;
  sourceName?: string;
  endpointAccess?: SourceAccess | null;
}) {
  const t = useTranslate();
  const { open: notify } = useNotification();
  const [open, setOpen] = useState<string[]>(() =>
    stages
      .filter((stage) => stage.status === "fail")
      .map((stage) => stage.key),
  );
  const [previewOpen, setPreviewOpen] = useState(false);

  const hasFailures = hasPrecheckFailures(stages);
  const brief = hasFailures
    ? buildPrecheckReadinessBrief(t, {
      result,
      engine,
      sourceId,
      sourceName,
      endpointAccess,
    })
    : null;

  async function copyBrief() {
    if (!brief) return;
    try {
      await copyText(brief);
      notify?.({ type: "success", message: t("sources.precheck.brief.copied") });
    } catch {
      notify?.({ type: "error", message: t("sources.precheck.brief.copy_failed") });
    }
  }

  return (
    <Stack gap="sm">
      {!result.ok && (
        <Text size="sm" c="red">
          {t(result.code === "SOURCE_CAPTURE_CHECK_TIMEOUT" ? "sources.precheck.timeout" : "sources.precheck.failed")}
        </Text>
      )}
      <Text size="sm" c="dimmed">{t("sources.precheck.advisory")}</Text>
      {result.credential && <Text size="sm">{t(`sources.precheck.credential.${result.credential}`)}</Text>}
      {result.credential === "access" && (
        <Text size="sm">{t("sources.precheck.note.access_credential")}</Text>
      )}
      {brief && (
        <Paper withBorder p="xs" radius="sm">
          <Stack gap="xs">
            <Group justify="space-between" align="center" gap="sm" wrap="wrap">
              <Stack gap={2} style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm" fw={500}>{t("sources.precheck.brief.title")}</Text>
                <Text size="xs" c="dimmed">{t("sources.precheck.brief.help")}</Text>
              </Stack>
              <Group gap="xs" wrap="wrap">
                <Button
                  type="button"
                  size="compact-xs"
                  variant="subtle"
                  aria-expanded={previewOpen}
                  onClick={() => setPreviewOpen((value) => !value)}
                >
                  {t(previewOpen ? "sources.precheck.brief.preview_hide" : "sources.precheck.brief.preview_show")}
                </Button>
                <Button
                  type="button"
                  size="compact-xs"
                  variant="default"
                  onClick={() => void copyBrief()}
                >
                  {t("sources.precheck.brief.copy")}
                </Button>
              </Group>
            </Group>
            {previewOpen && (
              <Code block style={{ maxWidth: "100%", overflowX: "auto", whiteSpace: "pre-wrap" }}>
                {brief}
              </Code>
            )}
          </Stack>
        </Paper>
      )}
      <Accordion multiple value={open} onChange={setOpen}>
        {stages.map((stage, index) => (
          <Accordion.Item key={stage.key} value={stage.key}>
            <Accordion.Control>
              <Group justify="space-between" wrap="nowrap" gap="sm">
                <Text size="sm">{index + 1}. {t(`sources.precheck.stage.${stage.key}`)}</Text>
                <StatusBadge size="sm" tone={TONE[stage.status]} labelKey={`sources.precheck.result.${stage.status}`} />
              </Group>
            </Accordion.Control>
            <Accordion.Panel>
              {open.includes(stage.key) && (
                <StageBody stage={stage} engine={engine} endpointAccess={endpointAccess} />
              )}
            </Accordion.Panel>
          </Accordion.Item>
        ))}
      </Accordion>
    </Stack>
  );
}

function StageBody({
  stage, engine, endpointAccess,
}: {
  stage: CaptureCheckStage;
  engine: string;
  endpointAccess?: SourceAccess | null;
}) {
  const t = useTranslate();
  const active = stage.items.filter((entry) => entry.result !== "blocked");
  const blocked = stage.items.filter((entry) => entry.result === "blocked");

  return (
    <Stack gap="xs">
      {stage.status === "blocked" && stage.blocked_by && (
        <Text size="sm">{t("sources.precheck.blocked_by", { item: t(`sources.precheck.item.${stage.blocked_by}`) })}</Text>
      )}
      {active.map((entry) => (
        <FactRow key={entry.key} entry={entry} engine={engine} endpointAccess={endpointAccess} />
      ))}
      {blocked.length > 0 && active.length > 0 && (
        <Disclosure label={t("sources.precheck.blocked_items", { count: blocked.length })}>
          {blocked.map((entry) => (
            <FactRow key={entry.key} entry={entry} engine={engine} endpointAccess={endpointAccess} />
          ))}
        </Disclosure>
      )}
      {blocked.length > 0 && active.length === 0 && blocked.map((entry) => (
        <FactRow key={entry.key} entry={entry} engine={engine} endpointAccess={endpointAccess} />
      ))}
      {stage.tables && <TableSection tables={stage.tables} stageStatus={stage.status} engine={engine} />}
    </Stack>
  );
}

function FactRow({
  entry, engine, endpointAccess,
}: {
  entry: CaptureCheckItem;
  engine: string;
  endpointAccess?: SourceAccess | null;
}) {
  const t = useTranslate();
  const { open: notify } = useNotification();
  const [snippetOpen, setSnippetOpen] = useState(false);
  const comparison: string[] = [];
  if (entry.expected != null && entry.expected !== "") {
    comparison.push(t("sources.precheck.expected", { value: entry.expected }));
  }
  if (entry.observed != null && entry.observed !== "") {
    comparison.push(t("sources.precheck.observed", { value: entry.observed }));
  }
  const constraintKey = entry.result === "fail" ? precheckConstraintKey(engine, entry) : null;
  const remediation = entry.result === "fail" ? getPrecheckRemediation(engine, entry, endpointAccess) : null;

  async function copySnippet(snippet: string) {
    try {
      await copyText(snippet);
      notify?.({ type: "success", message: t("sources.precheck.remediation.copied") });
    } catch {
      notify?.({ type: "error", message: t("sources.precheck.remediation.copyFailed") });
    }
  }

  return (
    <Group gap="sm" align="flex-start" wrap="nowrap">
      <StatusBadge tone={TONE[entry.result]} labelKey={`sources.precheck.result.${entry.result}`} />
      <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
        <Text size="sm">{t(`sources.precheck.item.${entry.key}`)}</Text>
        {comparison.length > 0 && (
          <Text size="xs" c="dimmed">{comparison.join(" · ")}</Text>
        )}
        {entry.action && <Text size="xs">{t(`sources.precheck.action.${entry.action}`)}</Text>}
        {constraintKey && (
          <Text size="xs" c="dimmed">{t(`sources.precheck.constraint.${constraintKey}`)}</Text>
        )}
        {remediation && (
          <Paper withBorder p="xs" radius="sm">
            <Stack gap={4}>
              <Text size="xs" fw={500}>{t("sources.precheck.remediation.title")}</Text>
              <Text size="xs">{t(remediation.stepsKey)}</Text>
              {remediation.noteKey && (
                <Text size="xs" c="dimmed">{t(remediation.noteKey)}</Text>
              )}
              {remediation.snippet && (
                <Stack gap={4}>
                  <Group gap="xs" wrap="wrap">
                    <Button
                      type="button"
                      size="compact-xs"
                      variant="subtle"
                      aria-expanded={snippetOpen}
                      onClick={() => setSnippetOpen((value) => !value)}
                    >
                      {t(snippetOpen ? "sources.precheck.remediation.hideSnippet" : "sources.precheck.remediation.showSnippet")}
                    </Button>
                    <Button
                      type="button"
                      size="compact-xs"
                      variant="default"
                      onClick={() => void copySnippet(remediation.snippet!)}
                    >
                      {t("sources.precheck.remediation.copySnippet")}
                    </Button>
                  </Group>
                  {snippetOpen && (
                    <Code block style={{ maxWidth: "100%", overflowX: "auto", whiteSpace: "pre-wrap" }}>
                      {remediation.snippet}
                    </Code>
                  )}
                </Stack>
              )}
            </Stack>
          </Paper>
        )}
        {entry.blocked_by && (
          <Text size="xs">{t("sources.precheck.blocked_by", { item: t(`sources.precheck.item.${entry.blocked_by}`) })}</Text>
        )}
      </Stack>
    </Group>
  );
}

const TABLE_PAGE_SIZE = 10;
const TABLE_FILTERS = ["all", "fail", "blocked", "pass"] as const;
type TableStatusFilter = (typeof TABLE_FILTERS)[number];

const TABLE_SEVERITY: Record<CaptureCheckTable["result"], number> = {
  fail: 0,
  blocked: 1,
  pass: 2,
};

type CauseGroup = {
  key: string;
  result: CaptureCheckTable["result"];
  cause: CaptureCheckTable["cause"];
  observed: string | null;
  blockedBy: string | null;
  count: number;
};

function isTableFilter(value: string): value is TableStatusFilter {
  return (TABLE_FILTERS as readonly string[]).includes(value);
}

function causeGroups(tables: CaptureCheckTable[]) {
  const groups = new Map<string, CauseGroup>();
  for (const table of tables) {
    if (table.result === "pass") continue;
    const cause = table.cause ?? null;
    const observed = table.observed != null && table.observed !== "" ? table.observed : null;
    const blockedBy = table.blocked_by ?? null;
    const key = [table.result, cause ?? "", observed ?? "", blockedBy ?? ""].join("\u0000");
    const current = groups.get(key);
    if (current) current.count += 1;
    else groups.set(key, { key, result: table.result, cause, observed, blockedBy, count: 1 });
  }
  return [...groups.values()].sort((left, right) =>
    TABLE_SEVERITY[left.result] - TABLE_SEVERITY[right.result]
    || right.count - left.count
    || left.key.localeCompare(right.key));
}

function TableSection({
  tables, stageStatus, engine,
}: {
  tables: CaptureCheckTables;
  stageStatus: CaptureCheckStageStatus;
  engine: string;
}) {
  const t = useTranslate();
  const rows = tables.items;
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [filter, setFilter] = useState<TableStatusFilter>("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const allPassed = rows.length > 0
    ? rows.every((table) => table.result === "pass")
    : stageStatus === "pass";
  const counts: Record<TableStatusFilter, number> = {
    all: rows.length,
    fail: rows.filter((table) => table.result === "fail").length,
    blocked: rows.filter((table) => table.result === "blocked").length,
    pass: rows.filter((table) => table.result === "pass").length,
  };
  const groups = causeGroups(rows);
  const needle = query.trim().toLowerCase();
  const filtered = rows.filter((table) => {
    if (filter !== "all" && table.result !== filter) return false;
    return needle.length === 0 || table.name.toLowerCase().includes(needle);
  });
  const pageCount = Math.max(1, Math.ceil(filtered.length / TABLE_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const visible = filtered.slice((currentPage - 1) * TABLE_PAGE_SIZE, currentPage * TABLE_PAGE_SIZE);
  if (rows.length === 0 && stageStatus !== "pass") return null;

  function showCause(result: CaptureCheckTable["result"]) {
    setDetailsOpen(true);
    setFilter(result);
    setQuery("");
    setPage(1);
  }

  return (
    <Stack gap="xs">
      <Text size="sm">{t("sources.precheck.tables.summary", {
        failing: counts.fail,
        blocked: counts.blocked,
        passing: counts.pass,
      })}</Text>
      {tables.truncated && (
        <Text size="xs" c="dimmed">
          {t("sources.precheck.tables.truncated", { shown: rows.length, total: tables.total })}
        </Text>
      )}
      {allPassed && <Text size="sm" c="dimmed">{t("sources.precheck.tables.none")}</Text>}
      {groups.length > 0 && (
        <Stack gap={4}>
          <Text size="xs" c="dimmed">{t("sources.precheck.tables.causes")}</Text>
          <Stack
            component="ul"
            role="list"
            aria-label={t("sources.precheck.tables.causes")}
            gap={4}
            style={{ listStyle: "none", margin: 0, padding: 0 }}
          >
            {groups.map((group) => {
              const causeHintKey = group.result === "fail" ? getTableCauseRemediationKey(engine, group.cause) : null;
              return (
                <li key={group.key}>
                  <Stack gap={2}>
                    <CauseGroupRow group={group} onSelect={showCause} />
                    {causeHintKey && (
                      <Text size="xs" c="dimmed">{t(causeHintKey)}</Text>
                    )}
                  </Stack>
                </li>
              );
            })}
          </Stack>
        </Stack>
      )}
      {rows.length > 0 && (
        <Stack gap="xs">
          <Button
            type="button"
            variant="subtle"
            size="compact-sm"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((open) => !open)}
          >
            {detailsOpen
              ? t("sources.precheck.tables.details.hide")
              : t("sources.precheck.tables.details.show", { count: rows.length })}
          </Button>
          {detailsOpen && (
            <Stack gap="xs">
              <SegmentedControl
                fullWidth
                size="xs"
                value={filter}
                data={TABLE_FILTERS.filter((value) => value === "all" || counts[value] > 0).map((value) => ({
                  value,
                  label: t(`sources.precheck.tables.filter.${value}`, { count: counts[value] }),
                }))}
                onChange={(value) => {
                  if (!isTableFilter(value)) return;
                  setFilter(value);
                  setPage(1);
                }}
              />
              <TextInput
                size="xs"
                value={query}
                placeholder={t("sources.precheck.tables.search")}
                aria-label={t("sources.precheck.tables.search")}
                onChange={(event) => {
                  setQuery(event.currentTarget.value);
                  setPage(1);
                }}
              />
              {filtered.length === 0
                ? <Text size="sm" c="dimmed">{t("sources.precheck.tables.empty")}</Text>
                : visible.map((table) => <TableRow key={table.name} table={table} />)}
              <Pagination
                hideWithOnePage
                withControls={false}
                size="xs"
                value={currentPage}
                total={pageCount}
                onChange={setPage}
                getItemProps={(pageNumber) => ({
                  "aria-label": t("sources.precheck.tables.page", { page: pageNumber }),
                })}
              />
            </Stack>
          )}
        </Stack>
      )}
    </Stack>
  );
}

function Disclosure({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <Stack gap="xs">
      <Button type="button" variant="subtle" size="compact-sm" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        {label}
      </Button>
      {open && <Stack gap="xs">{children}</Stack>}
    </Stack>
  );
}

function CauseGroupRow({
  group, onSelect,
}: {
  group: CauseGroup;
  onSelect: (result: CaptureCheckTable["result"]) => void;
}) {
  const t = useTranslate();
  const detail = factText({ cause: group.cause, observed: group.observed, blocked_by: group.blockedBy }, t);
  return (
    <UnstyledButton type="button" onClick={() => onSelect(group.result)} style={{ display: "block", width: "100%", textAlign: "left" }}>
      <Group justify="space-between" wrap="nowrap" gap="sm">
        <Group gap="xs" wrap="wrap" align="center">
          <StatusBadge size="xs" tone={TONE[group.result]} labelKey={`sources.precheck.result.${group.result}`} />
          {detail && <Text size="xs">{detail}</Text>}
        </Group>
        <Text size="xs" c="dimmed">{t("sources.precheck.tables.causeCount", { count: group.count })}</Text>
      </Group>
    </UnstyledButton>
  );
}

function factText(
  facts: { cause?: CaptureCheckTable["cause"]; observed?: string | null; blocked_by?: string | null },
  t: (key: string, options?: Record<string, unknown>) => string,
) {
  const parts: string[] = [];
  if (facts.cause) parts.push(t(`sources.precheck.cause.${facts.cause}`));
  if (facts.observed) parts.push(t("sources.precheck.observed", { value: facts.observed }));
  if (facts.blocked_by) {
    parts.push(t("sources.precheck.blocked_by", { item: t(`sources.precheck.item.${facts.blocked_by}`) }));
  }
  return parts.join(" · ");
}

function TableRow({ table }: { table: CaptureCheckTable }) {
  const t = useTranslate();
  const detail = factText(table, t);
  return (
    <Group gap="xs" wrap="wrap" align="center">
      <StatusBadge size="xs" tone={TONE[table.result]} labelKey={`sources.precheck.result.${table.result}`} />
      <Text size="sm">{table.name}</Text>
      {detail && <Text size="xs" c="dimmed">{detail}</Text>}
    </Group>
  );
}
