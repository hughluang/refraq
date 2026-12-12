import type {
  CaptureCheckItem,
  CaptureCheckResult,
  CaptureCheckSnippet,
  CaptureCheckStage,
  CaptureCheckTable,
  CaptureCheckTables,
  SourceAccess,
} from "@/features/metadata/sources/types";

export type PrecheckTranslate = (key: string, options?: Record<string, unknown>) => string;

export type PrecheckBriefInput = {
  result: CaptureCheckResult;
  engine: string;
  sourceId?: string;
  sourceName?: string;
  endpointAccess?: SourceAccess | null;
};

const MAX_LISTED_TABLES = 20;

function formatBriefSnippets(snippets: CaptureCheckSnippet[] | undefined, t: PrecheckTranslate): string[] {
  if (!snippets?.length) return [];
  const lines: string[] = [];
  for (const item of snippets) {
    const lang = item.kind === "shell" ? "bash" : item.kind === "config" ? "ini" : "sql";
    const kindLabel = t(`sources.precheck.snippet.kind.${item.kind}`);
    const platformLabel = item.platform ? ` (${t(`sources.precheck.snippet.platform.${item.platform}`)})` : "";
    lines.push(`  - ${kindLabel}${platformLabel}:`);
    lines.push(`    \`\`\`${lang}`);
    for (const codeLine of item.text.split("\n")) {
      lines.push(`    ${codeLine}`);
    }
    lines.push("    ```");
  }
  return lines;
}

export function hasPrecheckFailures(stages: CaptureCheckStage[]): boolean {
  return stages.some(
    (stage) =>
      stage.status === "fail"
      || stage.items.some((item) => item.result === "fail")
      || Boolean(stage.tables?.items.some((table) => table.result === "fail")),
  );
}

function readSafeString(access: SourceAccess | null | undefined, key: string): string | null {
  if (!access) return null;
  const value = access[key];
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

function formatEndpointScope(access: SourceAccess | null | undefined, t: PrecheckTranslate): string {
  const host = readSafeString(access, "host");
  const port = readSafeString(access, "port");
  const database = readSafeString(access, "database");
  const serviceName = readSafeString(access, "service_name");
  const schema = readSafeString(access, "schema");
  const owner = readSafeString(access, "owner");

  const parts: string[] = [];
  if (host) parts.push(port ? `${host}:${port}` : host);
  if (database) parts.push(`database=${database}`);
  if (serviceName) parts.push(`service_name=${serviceName}`);
  if (schema) parts.push(`schema=${schema}`);
  if (owner) parts.push(`owner=${owner}`);
  return parts.length > 0 ? parts.join(" · ") : t("sources.precheck.brief.endpoint_unknown");
}

function formatObservedFacts(stages: CaptureCheckStage[], t: PrecheckTranslate): string[] {
  const lines: string[] = [];
  for (const stage of stages) {
    for (const entry of stage.items) {
      if (entry.observed == null || entry.observed === "") continue;
      if (entry.result !== "not_applicable" && entry.key !== "edition") continue;
      lines.push(`- ${t(`sources.precheck.item.${entry.key}`)}: ${entry.observed}`);
    }
  }
  return lines;
}

function formatTableGroups(tables: CaptureCheckTable[], t: PrecheckTranslate): string[] {
  const failing = tables.filter((row) => row.result === "fail");
  if (failing.length === 0) return [];
  const grouped = new Map<string, string[]>();
  for (const row of failing) {
    const key = row.cause ?? "other";
    const list = grouped.get(key) ?? [];
    list.push(row.name);
    grouped.set(key, list);
  }
  const lines: string[] = [];
  for (const [cause, names] of grouped.entries()) {
    const label = cause === "permission" || cause === "schema"
      ? t(`sources.precheck.cause.${cause}`)
      : t("sources.precheck.brief.table_other");
    const shown = names.slice(0, MAX_LISTED_TABLES).join(", ");
    const suffix = names.length > MAX_LISTED_TABLES
      ? t("sources.precheck.brief.table_more", { count: names.length - MAX_LISTED_TABLES })
      : "";
    lines.push(`- ${label} (${names.length}): ${shown}${suffix}`);
  }
  return lines;
}

export function buildPrecheckReadinessBrief(
  t: PrecheckTranslate,
  input: PrecheckBriefInput,
): string {
  const stages = input.result.stages ?? [];
  const lines: string[] = [];

  lines.push(`# ${t("sources.precheck.brief.doc_title")}`);
  lines.push("");

  // 1. Target & Scope
  lines.push(`## 1. ${t("sources.precheck.brief.section_target")}`);
  const sourceLabel = input.sourceName && input.sourceId
    ? `${input.sourceName} (${input.sourceId})`
    : input.sourceId || input.sourceName || t("sources.precheck.brief.draft_source");
  lines.push(`- ${t("sources.precheck.brief.field_source")}: ${sourceLabel}`);
  lines.push(`- ${t("sources.precheck.brief.field_engine")}: ${input.engine}`);
  lines.push(`- ${t("sources.precheck.brief.field_scope")}: ${formatEndpointScope(input.endpointAccess, t)}`);
  if (input.result.credential) {
    const credText = t(`sources.precheck.credential.${input.result.credential}`);
    const accessNote = input.result.credential === "access"
      ? ` (${t("sources.precheck.note.access_credential")})`
      : "";
    lines.push(`- ${t("sources.precheck.brief.field_credential")}: ${credText}${accessNote}`);
  }
  lines.push("");

  // 2. Observed Server Facts
  const observedFacts = formatObservedFacts(stages, t);
  if (observedFacts.length > 0) {
    lines.push(`## 2. ${t("sources.precheck.brief.section_observed")}`);
    lines.push(...observedFacts);
    lines.push("");
  }

  // 3. Unmet Root Prerequisites
  const failingItems: Array<{ stageKey: string; item: CaptureCheckItem }> = [];
  const blockedItems: CaptureCheckItem[] = [];
  const allTables: CaptureCheckTable[] = [];
  const tableSnippets: CaptureCheckSnippet[] = [];

  for (const stage of stages) {
    for (const entry of stage.items) {
      if (entry.result === "fail") failingItems.push({ stageKey: stage.key, item: entry });
      else if (entry.result === "blocked") blockedItems.push(entry);
    }
    if (stage.tables?.items.length) {
      allTables.push(...stage.tables.items);
    }
    const cs = (stage.tables as CaptureCheckTables | null | undefined)?.cause_snippets;
    if (cs) {
      if (cs.permission?.length) tableSnippets.push(...cs.permission);
      if (cs.schema?.length) tableSnippets.push(...cs.schema);
    }
  }

  lines.push(`## 3. ${t("sources.precheck.brief.section_unmet")}`);
  if (failingItems.length === 0) {
    lines.push(`- ${t("sources.precheck.brief.none")}`);
  } else {
    for (const { stageKey, item } of failingItems) {
      const stageLabel = t(`sources.precheck.stage.${stageKey}`);
      const itemLabel = t(`sources.precheck.item.${item.key}`);
      const actionLabel = item.action ? t(`sources.precheck.action.${item.action}`) : "";
      const details: string[] = [];
      if (actionLabel) details.push(actionLabel);
      if (item.expected != null && item.expected !== "") {
        details.push(t("sources.precheck.expected", { value: item.expected }));
      }
      if (item.observed != null && item.observed !== "") {
        details.push(t("sources.precheck.observed", { value: item.observed }));
      }
      lines.push(`- [${stageLabel}] ${itemLabel}${details.length ? `: ${details.join(" | ")}` : ""}`);
      lines.push(...formatBriefSnippets(item.snippets, t));
    }
  }
  lines.push("");

  // 4. Failing Tables
  const tableLines = formatTableGroups(allTables, t);
  if (tableLines.length > 0) {
    lines.push(`## 4. ${t("sources.precheck.brief.section_tables")}`);
    lines.push(...tableLines);
    lines.push(...formatBriefSnippets(tableSnippets, t));
    lines.push("");
  }

  // 5. Blocked Checks Pending Rerun
  const blockedTablesCount = allTables.filter((row) => row.result === "blocked").length;
  if (blockedItems.length > 0 || blockedTablesCount > 0) {
    lines.push(`## 5. ${t("sources.precheck.brief.section_blocked")}`);
    for (const blocked of blockedItems) {
      const itemLabel = t(`sources.precheck.item.${blocked.key}`);
      const blockerLabel = blocked.blocked_by
        ? t("sources.precheck.blocked_by", { item: t(`sources.precheck.item.${blocked.blocked_by}`) })
        : "";
      lines.push(`- ${itemLabel}${blockerLabel ? ` (${blockerLabel})` : ""}`);
    }
    if (blockedTablesCount > 0) {
      lines.push(`- ${t("sources.precheck.brief.blocked_tables", { count: blockedTablesCount })}`);
    }
    lines.push("");
  }

  // 6. Boundaries & Acceptance
  lines.push(`## 6. ${t("sources.precheck.brief.section_acceptance")}`);
  lines.push(`- ${t("sources.precheck.brief.boundary")}`);
  lines.push(`- ${t("sources.precheck.brief.acceptance")}`);

  return lines.join("\n");
}
