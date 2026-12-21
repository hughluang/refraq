import type { SetupStep } from "./setupLinks";

export type SetupCommand = {
  argv: string[];
  env: string[];
  mount: string | null;
  host: boolean;
};

export type SetupInputKind = "https_origin" | "bootstrap_servers" | "identifier" | "connector_name" | "topic_prefix" | "directory";

export type SetupGuide = {
  connector_version: string;
  compose_service: string;
  site_inputs: { token: string; kind: SetupInputKind }[];
  steps: SetupStep[];
  bounds: {
    poll_interval_seconds_max: number;
    sources_max: number;
    timeout_seconds_max: number;
    max_response_bytes_max: number;
    readiness_max_age_seconds: number;
  };
  patterns: { connector_name: string; topic_prefix: string; bootstrap_servers: string };
  protected_forbidden_bits: number;
  target: {
    schema_version: number;
    schemas: string[];
    roles: string[];
    login_roles: string[];
    setting: string;
    setting_fields: string[];
    driver: string;
    sslmode: string;
    url_template: string;
    bootstrap_env: string;
  };
  commands: Record<string, SetupCommand>;
  runtime_config: Record<string, unknown>;
  runtime: {
    config_keys: string[];
    check_flag: string;
    recovery_flag: string;
    exit_codes: { ready: number; blocked: number };
    fatal_message: string;
    fault_codes: string[];
    readiness_policy_keys: string[];
    credential_file_keys: string[];
    delivery_settings_keys: string[];
    native_types: string[];
  };
  gateway: {
    paths: string[];
    optional_paths: string[];
    connect_paths: string[];
    required_checks: string[];
    signing_trust_keys: string[];
    snapshot_observer_keys: string[];
  };
  transport: { tls_keys: string[]; data_partition: number };
  deployment_owned: string[];
  engines: {
    code: string;
    profile_key: string;
    prerequisites: string[];
    snapshot_prerequisite: string;
    source_entry: Record<string, unknown>;
  }[];
};

// The precheck can judge these rules without a deployment profile. An observed
// version, retention interval or candidate publication still needs comparison.
const AUTOMATIC_REQUIREMENTS: Record<string, readonly string[]> = {
  mssql: ["cdc_enabled", "agent_running"],
  mysql: ["binlog_enabled", "row_format", "full_row_image", "privileges"],
  oracle: ["archivelog", "supplemental_logging", "privileges"],
  postgresql: ["wal_level", "replication_role", "select_privilege"],
};

export function sourceRequirements(engine: SetupGuide["engines"][number], scope: "manual" | "all") {
  const requirements = [...engine.prerequisites, engine.snapshot_prerequisite];
  if (scope === "all") return requirements;
  const automatic = AUTOMATIC_REQUIREMENTS[engine.code];
  return requirements.filter(name => !automatic.includes(name));
}

export const PROMPT_FACT_KEYS = [
  "mirrorSetup.prompt.goal",
  "mirrorSetup.prompt.boundary",
  "mirrorSetup.prompt.source",
  "mirrorSetup.prompt.endpoint",
  "mirrorSetup.prompt.tables",
  "mirrorSetup.prompt.versions",
  "mirrorSetup.prompt.site",
  "mirrorSetup.prompt.missing",
] as const;

export const PROMPT_RULE_KEYS = [
  "mirrorSetup.prompt.rulesTitle",
  "mirrorSetup.prompt.ruleSecrets",
  "mirrorSetup.prompt.ruleNoDefaultUrl",
  "mirrorSetup.prompt.ruleNoLimits",
  "mirrorSetup.prompt.ruleNoDdl",
  "mirrorSetup.prompt.acceptanceTitle",
  "mirrorSetup.prompt.acceptanceRuntime",
  "mirrorSetup.prompt.acceptanceConsole",
] as const;

const TOKEN = /<[A-Z][A-Z0-9_]*>/g;
const ACCESS_KEYS = new Set(["host", "port", "database", "service_name"]);

export type Translate = (key: string, vars?: Record<string, unknown>) => string;

export type SetupSelection = {
  guide: SetupGuide;
  engine: string | null;
  access: Record<string, unknown> | null;
  tables: string[];
  tablesTruncated: boolean;
  sourceId: string;
  sourceName: string;
  site: Record<string, string>;
};

export function httpsOrigin(value: string) {
  // URL normalizes missing slashes and paths such as /connectors/.. before validation.
  if (!/^https:\/\/[^\s/\\?#@]+\/?$/i.test(value)) return false;
  try {
    const url = new URL(value);
    return url.port !== "0";
  } catch {
    return false;
  }
}

export function acceptSiteValue(kind: SetupInputKind, value: string, patterns: SetupGuide["patterns"]) {
  const trimmed = value.trim();
  if (!trimmed) return false;
  if (kind === "https_origin") return httpsOrigin(trimmed);
  if (kind === "bootstrap_servers") {
    return new RegExp(`^(?:${patterns.bootstrap_servers})$`).test(trimmed)
      && trimmed.split(",").every(server => {
        const port = Number(server.slice(server.lastIndexOf(":") + 1));
        return port > 0 && port <= 65535;
      });
  }
  if (kind === "connector_name") return new RegExp(`^(?:${patterns.connector_name})$`).test(trimmed);
  if (kind === "topic_prefix") return new RegExp(`^(?:${patterns.topic_prefix})$`).test(trimmed);
  return true;
}

export function acceptedSite(guide: SetupGuide, values: Record<string, string>) {
  const site: Record<string, string> = {};
  for (const input of guide.site_inputs) {
    const value = values[input.token]?.trim() ?? "";
    if (acceptSiteValue(input.kind, value, guide.patterns)) site[input.token] = value;
  }
  return site;
}

export function substitute<T>(value: T, site: Record<string, string>): T {
  if (typeof value === "string") {
    return value.replace(TOKEN, token => site[token.slice(1, -1)] || token) as T;
  }
  if (Array.isArray(value)) return value.map(item => substitute(item, site)) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, substitute(item, site)])) as T;
  }
  return value;
}

function overlay(value: unknown, access: Record<string, unknown> | null, tables: string[], sourceId: string): unknown {
  if (Array.isArray(value)) return value.map(item => overlay(item, access, tables, sourceId));
  if (!value || typeof value !== "object") return value;
  const result: Record<string, unknown> = {};
  for (const [key, item] of Object.entries(value)) {
    if (key === "source_id" && sourceId) result[key] = sourceId;
    else if (access && ACCESS_KEYS.has(key) && (typeof access[key] === "string" || typeof access[key] === "number") && access[key] !== "") result[key] = access[key];
    else if (key === "tables" && tables.length > 0) result[key] = tables;
    else result[key] = overlay(item, access, tables, sourceId);
  }
  return result;
}

export function runtimeConfig(selection: SetupSelection) {
  const engine = selection.guide.engines.find(item => item.code === selection.engine);
  const config = substitute(selection.guide.runtime_config, selection.site);
  const entry = engine
    ? overlay(substitute(engine.source_entry, selection.site), selection.access, selection.tables, selection.sourceId)
    : null;
  return { ...config, sources: entry ? [entry] : [] };
}

export function targetSetting(guide: SetupGuide) {
  const [gateway, applier] = guide.target.login_roles;
  const fields: Record<string, string> = {};
  for (const field of guide.target.setting_fields) {
    if (field.endsWith("gateway_url")) fields[field] = guide.target.url_template.replace("<ROLE>", gateway);
    else if (field === "applier_url") fields[field] = guide.target.url_template.replace("<ROLE>", applier);
    else fields[field] = `<${field.toUpperCase()}>`;
  }
  return JSON.stringify(fields, null, 2);
}

function quote(token: string) {
  if (/^[A-Za-z0-9_./:=@<>+-]+$/.test(token)) return token;
  return `'${token.replaceAll("'", `'\\''`)}'`;
}

export function shellCommand(service: string, command: SetupCommand, site: Record<string, string>) {
  const argv = (substitute(command.argv, site) as string[]).map(quote);
  if (command.host) return argv.join(" ");
  const env = command.env.map(name => `-e ${quote(name)}`).join(" ");
  const mounted = command.mount ? substitute(command.mount, site) as string : "";
  const mount = mounted ? `-v ${quote(mounted)}:${quote(mounted)}:ro` : "";
  return ["docker compose run --rm --no-deps", env, mount, service, ...argv].filter(Boolean).join(" ");
}

export function collectPlaceholders(value: unknown) {
  const found = new Set<string>();
  const visit = (item: unknown) => {
    if (typeof item === "string") {
      for (const match of item.matchAll(TOKEN)) found.add(match[0]);
    } else if (Array.isArray(item)) item.forEach(visit);
    else if (item && typeof item === "object") Object.values(item).forEach(visit);
  };
  visit(value);
  return [...found].sort();
}

export function endpointText(access: Record<string, unknown> | null) {
  if (!access || (typeof access.host !== "string" && typeof access.host !== "number")) return "";
  const port = typeof access.port === "number" || typeof access.port === "string" ? `:${access.port}` : "";
  const name = typeof access.database === "string" ? access.database
    : typeof access.service_name === "string" ? access.service_name : "";
  return `${access.host}${port}${name ? `/${name}` : ""}`;
}

export function instructionVariables(t: Translate, selection: SetupSelection) {
  const guide = selection.guide;
  const config = runtimeConfig(selection);
  const setting = targetSetting(guide);
  const commands = Object.fromEntries(Object.entries(guide.commands).map(([name, command]) => [name, shellCommand(guide.compose_service, command, selection.site)]));
  const missing = collectPlaceholders({ config, setting, commands });
  const siteValues = Object.entries(selection.site).map(([key, value]) => `${key}=${value}`).join(", ");
  const totalInputs = guide.site_inputs.length;
  const filledInputs = guide.site_inputs.filter(input => Boolean(selection.site[input.token])).length;
  const remainingInputs = Math.max(0, totalInputs - filledInputs);
  return {
    vars: {
      source: selection.sourceName || t("mirrorSetup.noSource"),
      sourceId: selection.sourceId || t("mirrorSetup.noSource"),
      engine: selection.engine || t("mirrorSetup.noSource"),
      endpoint: endpointText(selection.access) || t("mirrorSetup.endpointUnknown"),
      tables: selection.tablesTruncated
        ? t("mirrorSetup.tablesTruncated", { tables: selection.tables.join(", ") })
        : selection.tables.join(", ") || t("mirrorSetup.tablesEmpty"),
      connectorVersion: guide.connector_version,
      schemaVersion: guide.target.schema_version,
      schemas: guide.target.schemas.join(", "),
      roles: guide.target.roles.join(", "),
      loginRoles: guide.target.login_roles.join(", "),
      setting: guide.target.setting,
      bootstrapEnv: guide.target.bootstrap_env,
      sslmode: guide.target.sslmode,
      historyTopic: `${selection.site.TOPIC_PREFIX || "<TOPIC_PREFIX>"}.schema`,
      partition: guide.transport.data_partition,
      paths: guide.gateway.paths.join(", "),
      optionalPath: guide.gateway.optional_paths[0] ?? "",
      checks: guide.gateway.required_checks.join(", "),
      maxAge: guide.bounds.readiness_max_age_seconds,
      pollMax: guide.bounds.poll_interval_seconds_max,
      sourcesMax: guide.bounds.sources_max,
      timeoutMax: guide.bounds.timeout_seconds_max,
      responseMax: guide.bounds.max_response_bytes_max,
      exitReady: guide.runtime.exit_codes.ready,
      exitBlocked: guide.runtime.exit_codes.blocked,
      fatalMessage: guide.runtime.fatal_message,
      nativeTypes: guide.runtime.native_types.join(", "),
      siteValues: siteValues || t("mirrorSetup.noneMissing"),
      missing: missing.join(", ") || t("mirrorSetup.noneMissing"),
      filledInputs,
      totalInputs,
      remainingInputs,
      missingCount: missing.length,
    },
    config,
    setting,
    commands,
    missing,
  };
}

export function agentInstruction(t: Translate, selection: SetupSelection) {
  const { vars, config, setting, commands } = instructionVariables(t, selection);
  const engine = selection.guide.engines.find(item => item.code === selection.engine);
  const lines = PROMPT_FACT_KEYS.map(key => t(key, vars));
  for (const step of selection.guide.steps) {
    lines.push(t(`mirrorSetup.step.${step}.title`, vars), t(`mirrorSetup.step.${step}.body`, vars));
    if (step === "source" && engine) {
      for (const name of sourceRequirements(engine, "all")) {
        lines.push(t(`mirrorSetup.prerequisite.${engine.code}.${name}`));
      }
    }
    if (step === "transport" && usesSchemaHistory(selection.engine)) {
      lines.push(t("mirrorSetup.transport.history", vars));
    }
    if (step === "target") lines.push(commands.bootstrap, setting);
    if (step === "config") {
      lines.push(commands.directories);
      for (const key of selection.guide.deployment_owned) lines.push(t(`mirrorSetup.owned.${key}`));
    }
    if (step === "runtime") {
      lines.push(commands.check, commands.start);
      for (const code of selection.guide.runtime.fault_codes) lines.push(`${code}: ${t(`mirrorSetup.fault.${code}`)}`);
    }
  }
  lines.push(...PROMPT_RULE_KEYS.map(key => t(key, vars)));
  lines.push(t("mirrorSetup.config.title"), JSON.stringify(config, null, 2));
  return lines.filter(line => line !== "").join("\n");
}

export type SiteInputMeta = {
  originTagKey: string;
  placeholder: string;
  helperKey?: string;
  errorKey?: string;
};

const DEFAULT_INPUT_META: SiteInputMeta = {
  originTagKey: "mirrorSetup.originTag.customName",
  placeholder: "",
};

const SITE_INPUT_META: Record<string, SiteInputMeta> = {
  KAFKA_BOOTSTRAP_SERVERS: {
    originTagKey: "mirrorSetup.originTag.opsHostPort",
    placeholder: "kafka-1:9093,kafka-2:9093",
    helperKey: "mirrorSetup.transport.kafkaHelp",
    errorKey: "mirrorSetup.transport.kafkaError",
  },
  CONNECT_ORIGIN: {
    originTagKey: "mirrorSetup.originTag.opsHttps",
    placeholder: "https://connect.internal:8443",
    helperKey: "mirrorSetup.transport.connectHelp",
    errorKey: "mirrorSetup.transport.connectError",
  },
  CONNECTOR_NAME: {
    originTagKey: "mirrorSetup.originTag.assigned",
    placeholder: "sales-cdc",
    helperKey: "mirrorSetup.transport.nameHelp",
    errorKey: "mirrorSetup.transport.nameError",
  },
  TOPIC_PREFIX: {
    originTagKey: "mirrorSetup.originTag.assigned",
    placeholder: "refraq.sales",
    helperKey: "mirrorSetup.transport.prefixHelp",
    errorKey: "mirrorSetup.transport.prefixError",
  },
  GATEWAY_ORIGIN: {
    originTagKey: "mirrorSetup.originTag.opsHttps",
    placeholder: "https://evidence-gateway.internal",
  },
  RECEIPT_OBSERVER_ORIGIN: {
    originTagKey: "mirrorSetup.originTag.opsHttps",
    placeholder: "https://receipt-observer.internal",
  },
  NOTIFICATION_OBSERVER_ORIGIN: {
    originTagKey: "mirrorSetup.originTag.opsHttps",
    placeholder: "https://notification-observer.internal",
  },
  RUNTIME_INSTANCE_ID: {
    originTagKey: "mirrorSetup.originTag.customName",
    placeholder: "capture-runtime-01",
  },
  CONFIG_DIRECTORY: {
    originTagKey: "mirrorSetup.originTag.hostPath",
    placeholder: "/etc/refraq/capture",
  },
};

export const STEP_INPUT_TOKENS: Partial<Record<SetupStep, readonly string[]>> = {
  transport: ["KAFKA_BOOTSTRAP_SERVERS", "CONNECT_ORIGIN", "CONNECTOR_NAME", "TOPIC_PREFIX"],
  gateway: ["GATEWAY_ORIGIN"],
  config: ["RUNTIME_INSTANCE_ID", "CONFIG_DIRECTORY"],
};

export const GATEWAY_OBSERVER_TOKENS: readonly string[] = [
  "RECEIPT_OBSERVER_ORIGIN",
  "NOTIFICATION_OBSERVER_ORIGIN",
];

export function siteInputMeta(token: string): SiteInputMeta {
  return SITE_INPUT_META[token] ?? DEFAULT_INPUT_META;
}

export function stepSiteInputs(guide: SetupGuide, step: SetupStep) {
  const tokens = STEP_INPUT_TOKENS[step] ?? [];
  const byToken = new Map(guide.site_inputs.map(item => [item.token, item]));
  return tokens.flatMap(token => {
    const item = byToken.get(token);
    return item ? [item] : [];
  });
}

export function gatewayObserverInputs(guide: SetupGuide) {
  const byToken = new Map(guide.site_inputs.map(item => [item.token, item]));
  return GATEWAY_OBSERVER_TOKENS.flatMap(token => {
    const item = byToken.get(token);
    return item ? [item] : [];
  });
}

export function stepInputStats(guide: SetupGuide, site: Record<string, string>, step: SetupStep) {
  const inputs = stepSiteInputs(guide, step);
  const total = inputs.length;
  const filled = inputs.filter(item => Boolean(site[item.token])).length;
  return { filled, total };
}

export function resolveActiveStep(rawStep: string, steps: readonly SetupStep[]): SetupStep {
  return steps.find(step => step === rawStep) ?? "source";
}

function usesSchemaHistory(engine: string | null) {
  return engine === "mysql" || engine === "mssql" || engine === "oracle";
}

export function transportPreview(selection: SetupSelection) {
  const { site, engine, guide } = selection;
  const origin = site.CONNECT_ORIGIN?.replace(/\/$/, "");
  const statusPath = guide.gateway.connect_paths.find(path => path.endsWith("/status"));
  const table = selection.tables[0];
  const database = selection.access?.database;
  const entry = guide.engines.find(item => item.code === engine)?.source_entry;
  // Only SQL Server inserts the database before the registered schema.table.
  const parts = engine === "mssql" ? [site.TOPIC_PREFIX, database, table] : [site.TOPIC_PREFIX, table];
  return {
    statusUrl: origin && site.CONNECTOR_NAME && statusPath
      ? origin + statusPath.replace("{name}", site.CONNECTOR_NAME)
      : null,
    dataTopic: entry && parts.every(part => typeof part === "string" && part.length > 0) ? parts.join(".") : null,
    historyTopic: site.TOPIC_PREFIX && usesSchemaHistory(engine) ? `${site.TOPIC_PREFIX}.schema` : null,
    connectTls: entry?.connect_tls ? substitute(entry.connect_tls, site) : null,
  };
}

export function transportCommands(site: SetupSelection["site"], { statusUrl, dataTopic }: ReturnType<typeof transportPreview>) {
  const origin = site.CONNECT_ORIGIN?.replace(/\/$/, "");
  const brokers = site.KAFKA_BOOTSTRAP_SERVERS;
  if (!origin || !brokers) return null;
  const kafka = `--bootstrap-server ${quote(brokers)} --command-config "\${KAFKA_CLIENT_CONFIG:?}"`;
  const curl = 'curl -q -fsS --globoff --cacert "${CONNECT_DIR:?}/ca.pem" --cert "$CONNECT_DIR/client.pem" --key "$CONNECT_DIR/client.key"';
  // Kafka treats --topic as a regular expression. Only emit a literal Kafka topic.
  const topic = dataTopic && /^[A-Za-z0-9._-]{1,249}$/.test(dataTopic)
    ? quote(dataTopic.replaceAll(".", "\\.")) : null;
  return {
    before: [
      `kafka-broker-api-versions.sh ${kafka}`,
      `${curl} ${quote(origin + "/connector-plugins")}`,
    ].join("\n"),
    after: statusUrl ? [
      `${curl} ${quote(statusUrl)} | jq '{connector: .connector.state, tasks: [.tasks[].state]}'`,
      topic && `kafka-topics.sh ${kafka} --describe --topic ${topic}`,
    ].filter(Boolean).join("\n") : "",
  };
}

export function gatewayPreview(selection: SetupSelection): string {
  const config = runtimeConfig(selection);
  const firstSource = config.sources[0] as Record<string, unknown> | undefined;
  const dir = selection.site.CONFIG_DIRECTORY || "<CONFIG_DIRECTORY>";
  const gatewayOrigin = selection.site.GATEWAY_ORIGIN || "<GATEWAY_ORIGIN>";
  const signalsTls = firstSource?.signals_tls ?? {
    origin: gatewayOrigin,
    ca_file: `${dir}/ca.pem`,
    cert_file: `${dir}/client.pem`,
    key_file: `${dir}/client.key`,
  };
  const signingTrust = firstSource?.signing_trust ?? {
    public_key_files: { "<SIGNING_KEY_ID>": `${dir}/gateway.pub` },
    issuer: "<SIGNING_ISSUER>",
    audience: "<SIGNING_AUDIENCE>",
  };
  return JSON.stringify({ signals_tls: signalsTls, signing_trust: signingTrust }, null, 2);
}

export function directoryTreePreview(site: Record<string, string>): string {
  const root = `${site.CONFIG_DIRECTORY || "<CONFIG_DIRECTORY>"}/`;
  return [
    root,
    "├── runtime.json",
    "├── management_database_url",
    "├── state/",
    "├── credentials/",
    "└── ca.pem · client.pem · client.key · gateway.pub",
  ].join("\n");
}
