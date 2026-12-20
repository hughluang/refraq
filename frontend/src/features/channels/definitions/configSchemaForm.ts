export type SchemaObject = {
  type?: string | string[];
  properties?: Record<string, SchemaObject>;
  required?: string[];
  additionalProperties?: boolean | SchemaObject;
  items?: SchemaObject;
  enum?: string[];
  const?: string;
  default?: string | number | boolean;
  description?: string;
  title?: string;
  minimum?: number;
  maximum?: number;
  contentMediaType?: string;
  "x-refraq-dataset-reference"?: boolean;
  allOf?: { if?: SchemaObject; then?: SchemaObject; else?: SchemaObject }[];
  "x-refraq-ref"?: string;
  "x-refraq-resolve"?: string;
  "x-refraq-template"?: SchemaObject | { from: "entity_attribute" | "subchannel_input" };
};

/**
 * `equals`: show the field only while a sibling holds one of `values`.
 * `nullWhile`: hide the field while an `if` forces its value to null.
 * `present` means that `if` requires the sibling, so a missing sibling does not match.
 */
export type FieldWhen =
  | { kind: "equals"; key: string; values: readonly string[] }
  | { kind: "nullWhile"; key: string; values: readonly string[]; present: boolean };

export type FieldSpec = (
  | { kind: "string"; key: string; required: boolean; nullable: boolean }
  | { kind: "enum"; key: string; required: boolean; options: string[]; fallback: string }
  | {
      kind: "entity";
      key: string;
      required: boolean;
      description: string;
      executionResolved?: boolean;
    }
  | { kind: "attribute"; key: string; required: boolean; allowEmpty: boolean }
  | { kind: "objectList"; key: string; required: boolean; description: string; fields: FieldSpec[] }
  | {
      kind: "enumList";
      key: string;
      required: boolean;
      options: string[];
      description: string;
      optionBranches?: EnumListBranch[];
    }
  | { kind: "stringList"; key: string; required: boolean; description: string }
  | {
      kind: "templateList";
      key: string;
      required: boolean;
      description: string;
      valueSchema: SchemaObject | { from: "entity_attribute" | "subchannel_input" };
      itemDescription: string;
    }
  | { kind: "json"; key: string; required: boolean }
  | { kind: "sql_source"; key: string; required: boolean; description: string }
  | { kind: "source"; key: string; required: boolean; description: string }
  | { kind: "webhook"; key: string; required: boolean; description: string }
  | { kind: "email_account"; key: string; required: boolean; description: string }
  | { kind: "http_account"; key: string; required: boolean; description: string }
  | { kind: "python"; key: string; required: boolean; description: string }
  | {
      kind: "integer";
      key: string;
      required: boolean;
      nullable: boolean;
      description: string;
      minimum?: number;
      maximum?: number;
    }
  | {
      kind: "boolean";
      key: string;
      required: boolean;
      fallback: boolean;
      description: string;
    }
  | {
      kind: "template";
      key: string;
      required: boolean;
      valueSchema: SchemaObject | { from: "entity_attribute" | "subchannel_input" };
      description: string;
    }
  | {
      kind: "templateMap";
      key: string;
      required: boolean;
      description: string;
      valueSchema: SchemaObject | { from: "entity_attribute" | "subchannel_input" };
    }
) & { when?: FieldWhen };

export type EnumListBranch = {
  key: string;
  values: readonly string[];
  present: boolean;
  thenOptions?: readonly string[];
  elseOptions?: readonly string[];
};

export function fieldsFromSchema(schema: SchemaObject): FieldSpec[] {
  const properties = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const gates = visibilityGates(schema);
  const branches = enumListBranches(schema);
  return Object.entries(properties).map(([key, property]) => {
    const field = fieldFor(key, property, required.has(key));
    const withBranches =
      field.kind === "enumList" && branches.has(key)
        ? { ...field, optionBranches: branches.get(key) }
        : field;
    const when = gates.get(key);
    return when ? { ...withBranches, when } : withBranches;
  });
}

export function enumListOptions(
  field: Extract<FieldSpec, { kind: "enumList" }>,
  data: Record<string, unknown>,
): string[] {
  if (!field.optionBranches || field.optionBranches.length === 0) {
    return field.options;
  }
  let allowed = [...field.options];
  for (const branch of field.optionBranches) {
    const current = data[branch.key];
    const matched =
      typeof current === "string" ? branch.values.includes(current) : !branch.present;
    const branchOptions = matched ? branch.thenOptions : branch.elseOptions;
    if (branchOptions) {
      const set = new Set(branchOptions);
      allowed = allowed.filter((item) => set.has(item));
    }
  }
  return allowed;
}

export function fieldVisible(
  field: { when?: FieldWhen },
  data: Record<string, unknown>,
): boolean {
  const when = field.when;
  if (!when) return true;
  if (when.kind === "nullWhile") return !nullWhileMatches(when, data);
  const current = data[when.key];
  const text = typeof current === "string" ? current : "";
  return when.values.includes(text);
}

/** Apply the catalog rules to one editor object, including each independently controlled row. */
export function normalizeConfig(
  config: Record<string, unknown>,
  fields: readonly FieldSpec[],
): Record<string, unknown> {
  const next = { ...config };
  for (const field of fields) {
    const { key, when } = field;
    if (!Object.hasOwn(config, key)) continue;
    const value = config[key];
    if (when?.kind === "nullWhile" && nullWhileMatches(when, config)) {
      next[key] = null;
    } else if (field.kind === "integer" && !field.nullable && value === null) {
      delete next[key];
    } else if (field.kind === "template" && when?.kind === "equals" && !fieldVisible(field, config)) {
      // Preserve incomplete drafts until the controlling operation is known.
      const control = fields.find((other) => other.key === when.key);
      const choice = config[when.key];
      if (control?.kind === "enum" && typeof choice === "string" && control.options.includes(choice)) {
        delete next[key];
      }
    } else if (field.kind === "objectList" && Array.isArray(value)) {
      next[key] = value.map((row) =>
        row && typeof row === "object" && !Array.isArray(row)
          ? normalizeConfig(row, field.fields)
          : row,
      );
    }
  }
  return next;
}

export function defaultConfig(schema: SchemaObject): Record<string, unknown> {
  return emptyRow(fieldsFromSchema(schema).filter((field) => field.kind !== "boolean" || field.required));
}

function fieldFor(key: string, schema: SchemaObject, required: boolean): FieldSpec {
  if (schema["x-refraq-ref"] === "sql_source") {
    return { kind: "sql_source", key, required, description: schema.description ?? "" };
  }
  const template = schema["x-refraq-template"];
  if (template) {
    return {
      kind: "template",
      key,
      required,
      valueSchema: template,
      description: schema.description ?? "",
    };
  }
  const ref = schema["x-refraq-ref"];
  if (ref === "json") return { kind: "json", key, required };
  if (ref === "entity") {
    return {
      kind: "entity",
      key,
      required,
      description: schema.description ?? "",
      executionResolved: schema["x-refraq-resolve"] === "execution",
    };
  }
  if (ref === "source") {
    return { kind: "source", key, required, description: schema.description ?? "" };
  }
  if (ref === "webhook") {
    return { kind: "webhook", key, required, description: schema.description ?? "" };
  }
  if (ref === "email_account") {
    return { kind: "email_account", key, required, description: schema.description ?? "" };
  }
  if (ref === "http_account") {
    return { kind: "http_account", key, required, description: schema.description ?? "" };
  }
  if (ref === "entity_attribute" || ref === "match_key") {
    return { kind: "attribute", key, required, allowEmpty: ref === "match_key" };
  }
  if (schema.enum && schema.enum.length > 0) {
    const fallback =
      typeof schema.default === "string" && schema.enum.includes(schema.default)
        ? schema.default
        : (schema.enum[0] ?? "");
    return { kind: "enum", key, required, options: schema.enum, fallback };
  }
  const typeName = schemaType(schema);
  if (typeName === "integer" || typeName === "number") {
    return {
      kind: "integer",
      key,
      required,
      nullable: allowsNull(schema),
      description: schema.description ?? "",
      minimum: typeof schema.minimum === "number" ? schema.minimum : undefined,
      maximum: typeof schema.maximum === "number" ? schema.maximum : undefined,
    };
  }
  if (typeName === "boolean") {
    return {
      kind: "boolean",
      key,
      required,
      fallback: typeof schema.default === "boolean" ? schema.default : false,
      description: schema.description ?? "",
    };
  }
  if (typeName === "array") {
    return arrayField(key, schema, required);
  }
  const extra = schema.additionalProperties;
  if (extra && typeof extra === "object" && extra["x-refraq-template"] && schema.properties == null) {
    return {
      kind: "templateMap",
      key,
      required,
      description: schema.description ?? "",
      valueSchema: extra["x-refraq-template"],
    };
  }
  if (schema.contentMediaType === "text/x-python" && (typeName === "string" || typeName === null)) {
    return { kind: "python", key, required, description: schema.description ?? "" };
  }
  return { kind: "string", key, required, nullable: allowsNull(schema) };
}

function arrayField(key: string, schema: SchemaObject, required: boolean): FieldSpec {
  const item = schema.items;
  const template = item?.["x-refraq-template"];
  if (item && template) {
    return {
      kind: "templateList",
      key,
      required,
      description: schema.description ?? "",
      valueSchema: template,
      itemDescription: item.description ?? "",
    };
  }
  if (item && (item.type === "object" || item.properties)) {
    return {
      kind: "objectList",
      key,
      required,
      description: schema.description ?? "",
      fields: fieldsFromSchema(item),
    };
  }
  if (item && schemaType(item) === "string") {
    if (Array.isArray(item.enum) && item.enum.length > 0) {
      return {
        kind: "enumList",
        key,
        required,
        options: item.enum,
        description: schema.description ?? "",
      };
    }
    return { kind: "stringList", key, required, description: schema.description ?? "" };
  }
  return {
    kind: "objectList",
    key,
    required,
    description: schema.description ?? "",
    fields: [],
  };
}

/**
 * A property that an `if`/`then` adds to `required` is shown only while that `if` matches.
 * A property that the same `then` forces to null is hidden while that `if` matches.
 */
function visibilityGates(schema: SchemaObject): Map<string, FieldWhen> {
  const gates = new Map<string, FieldWhen>();
  const baseRequired = new Set(schema.required ?? []);
  for (const clause of schema.allOf ?? []) {
    const test = clause.if;
    const thenRequired = clause.then?.required ?? [];
    if (!test?.properties) continue;
    const entries = Object.entries(test.properties);
    if (entries.length !== 1) continue;
    const [control, rule] = entries[0] ?? [];
    if (!control || !rule) continue;
    const values = ruleValues(rule);
    if (!values) continue;
    for (const prop of thenRequired) {
      if (prop === control || baseRequired.has(prop) || gates.has(prop)) continue;
      gates.set(prop, { kind: "equals", key: control, values });
    }
    const present = (test.required ?? []).includes(control);
    for (const [prop, forced] of Object.entries(clause.then?.properties ?? {})) {
      if (forced.type !== "null") continue;
      if (prop === control || baseRequired.has(prop) || gates.has(prop)) continue;
      gates.set(prop, { kind: "nullWhile", key: control, values, present });
    }
  }
  return gates;
}

function enumListBranches(schema: SchemaObject): Map<string, EnumListBranch[]> {
  const map = new Map<string, EnumListBranch[]>();
  for (const clause of schema.allOf ?? []) {
    const test = clause.if;
    if (!test?.properties) continue;
    const entries = Object.entries(test.properties);
    if (entries.length !== 1) continue;
    const [control, rule] = entries[0] ?? [];
    if (!control || !rule) continue;
    const values = ruleValues(rule);
    if (!values) continue;
    const present = (test.required ?? []).includes(control);
    const thenProps = clause.then?.properties ?? {};
    const elseProps = clause.else?.properties ?? {};
    const targets = new Set([...Object.keys(thenProps), ...Object.keys(elseProps)]);
    for (const prop of targets) {
      const thenEnum = thenProps[prop]?.items?.enum;
      const elseEnum = elseProps[prop]?.items?.enum;
      if (!thenEnum && !elseEnum) continue;
      const list = map.get(prop) ?? [];
      list.push({
        key: control,
        values,
        present,
        thenOptions: thenEnum,
        elseOptions: elseEnum,
      });
      map.set(prop, list);
    }
  }
  return map;
}

function nullWhileMatches(
  when: Extract<FieldWhen, { kind: "nullWhile" }>,
  data: Record<string, unknown>,
): boolean {
  const current = data[when.key];
  if (typeof current !== "string") return !when.present;
  return when.values.includes(current);
}

function ruleValues(rule: SchemaObject): string[] | null {
  if (rule.enum && rule.enum.length > 0) return [...rule.enum];
  if (typeof rule.const === "string") return [rule.const];
  return null;
}

function schemaType(schema: SchemaObject): string | null {
  if (typeof schema.type === "string") return schema.type;
  if (Array.isArray(schema.type)) {
    return schema.type.find((item) => item !== "null") ?? null;
  }
  return null;
}

function allowsNull(schema: SchemaObject): boolean {
  return Array.isArray(schema.type) && schema.type.includes("null");
}

export function emptyRow(fields: FieldSpec[]): Record<string, unknown> {
  const row: Record<string, unknown> = {};
  for (const field of fields) {
    if (field.kind === "integer" && !field.nullable) continue;
    row[field.key] = defaultValue(field);
  }
  return normalizeConfig(row, fields);
}

function defaultValue(field: FieldSpec): unknown {
  switch (field.kind) {
    case "enum":
      return field.fallback;
    case "entity":
      return "";
    case "string":
      return field.nullable ? null : "";
    case "attribute":
      return field.allowEmpty ? null : "";
    case "objectList":
    case "enumList":
    case "stringList":
    case "templateList":
      return [];
    case "json":
      return {};
    case "template":
      return "";
    case "sql_source":
      return null;
    case "source":
    case "webhook":
    case "email_account":
      return "";
    case "http_account":
      return null;
    case "python":
      return "";
    case "integer":
      return null;
    case "boolean":
      return field.fallback;
    case "templateMap":
      return {};
  }
}
