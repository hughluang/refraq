import type {
  DataAttribute,
  DataReferenceGroup,
  DataReferenceMap,
  DataReferenceResolved,
  DataSchema,
} from "./accessTypes";

export function referenceKeyToken(value: unknown): string | null {
  if (typeof value === "string") {
    return value === "" ? null : `s:${value}`;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return `i:${String(value)}`;
  }
  if (typeof value === "bigint") {
    return `i:${String(value)}`;
  }
  return null;
}

export function isStrictlyMaskedAttribute(attribute: DataAttribute): boolean {
  const levels = attribute.presentation?.levels;
  if (!levels || levels.length === 0) return false;
  return !levels.some((level) => level.mode === "clear");
}

export function isRowVaryingMasked(attribute: DataAttribute): boolean {
  const levels = attribute.presentation?.levels;
  if (!levels || levels.length === 0) return false;
  return Boolean(attribute.presentation?.row_varying) && levels.some((l) => l.mode !== "clear");
}

export function indexReferenceGroup(
  group: DataReferenceGroup | undefined,
): Map<string, DataReferenceResolved> {
  const map = new Map<string, DataReferenceResolved>();
  if (!group) return map;
  for (const item of group.resolved) {
    const token = referenceKeyToken(item.business_key);
    if (token !== null) {
      map.set(token, item);
    }
  }
  return map;
}

export type ReferenceCellPresentation =
  | {
      kind: "resolved";
      keyText: string;
      titleText: string | null;
      entry: DataReferenceResolved;
      targetTable: string;
      targetName: string;
      targetEntityId: string;
    }
  | {
      kind: "inaccessible";
      keyText: string;
      targetName: string;
    }
  | {
      kind: "raw";
      keyText: string;
      clickable: boolean;
      targetTable: string;
      targetName: string;
      targetEntityId: string;
    };

export function presentReferenceCell(input: {
  attribute: DataAttribute;
  value: unknown;
  references: DataReferenceMap | undefined;
  indexedByTable?: Map<string, Map<string, DataReferenceResolved>>;
}): ReferenceCellPresentation | null {
  const { attribute, value, references, indexedByTable } = input;
  if (attribute.type !== "reference" || attribute.target == null) return null;
  if (value === null || value === undefined || value === "") return null;

  const keyText = String(value);
  const target = attribute.target;
  const targetName = target.name || target.table_name;

  if (isStrictlyMaskedAttribute(attribute)) {
    return {
      kind: "raw",
      keyText,
      clickable: false,
      targetTable: target.table_name,
      targetName,
      targetEntityId: target.entity_id,
    };
  }

  const group = references?.[target.table_name];
  if (!group || !group.available) {
    return {
      kind: "raw",
      keyText,
      clickable: Boolean(group ? group.available : true),
      targetTable: target.table_name,
      targetName,
      targetEntityId: target.entity_id,
    };
  }

  const token = referenceKeyToken(value);
  const byKey = indexedByTable?.get(target.table_name) ?? indexReferenceGroup(group);
  const entry = token !== null ? byKey.get(token) : undefined;

  if (entry) {
    const title =
      entry.label && entry.label !== keyText ? entry.label : null;
    return {
      kind: "resolved",
      keyText,
      titleText: title,
      entry,
      targetTable: target.table_name,
      targetName,
      targetEntityId: target.entity_id,
    };
  }

  // If the source column can mask some rows (row-varying), a masked value won't match
  // a target key; keep it as non-clickable raw text instead of falsely claiming inaccessible.
  if (isRowVaryingMasked(attribute)) {
    return {
      kind: "raw",
      keyText,
      clickable: false,
      targetTable: target.table_name,
      targetName,
      targetEntityId: target.entity_id,
    };
  }

  return {
    kind: "inaccessible",
    keyText,
    targetName,
  };
}

export function dictionaryCodeLabel(
  attribute: DataAttribute,
  value: unknown,
): { code: string; label: string | null } | null {
  if (attribute.type !== "dictionary" || typeof value !== "string" || value === "") {
    return null;
  }
  const found = attribute.codes?.find((item) => item.code === value);
  if (!found || !found.label || found.label === value) return null;
  return { code: value, label: found.label };
}

export class SchemaCache {
  private readonly maxEntries: number;
  private readonly entries = new Map<string, DataSchema>();

  constructor(maxEntries = 64) {
    this.maxEntries = maxEntries;
  }

  private key(scopeKey: string, tableName: string): string {
    return `${scopeKey}::${tableName}`;
  }

  get(scopeKey: string, tableName: string): DataSchema | undefined {
    const fullKey = this.key(scopeKey, tableName);
    const existing = this.entries.get(fullKey);
    if (!existing) return undefined;
    this.entries.delete(fullKey);
    this.entries.set(fullKey, existing);
    return existing;
  }

  set(scopeKey: string, tableName: string, schema: DataSchema): void {
    const fullKey = this.key(scopeKey, tableName);
    if (this.entries.has(fullKey)) {
      this.entries.delete(fullKey);
    } else if (this.entries.size >= this.maxEntries) {
      const oldest = this.entries.keys().next().value;
      if (oldest !== undefined) this.entries.delete(oldest);
    }
    this.entries.set(fullKey, schema);
  }

  clear(): void {
    this.entries.clear();
  }
}
