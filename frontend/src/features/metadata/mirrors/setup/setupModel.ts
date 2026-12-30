import type { SourceAccess } from "../../sources/types";
import type { RecordPickerAdapter } from "@/components/form/recordPickerAdapters";
import { RECORD_PICKER_LIMIT, resolveEach } from "@/components/form/recordPickerAdapters";
import { getSource, listSources } from "@/features/metadata/sources/api/sources";
import { apiClient } from "@/lib/api";

export const transportRoles = ["kafka", "connect", "history"] as const;
export type TransportRole = typeof transportRoles[number];

export type Authority = {
  id: string; name: string; enabled: boolean; revision: number; expired: boolean; expires_at: string;
  certificates: { subject: string; issuer: string; fingerprint: string; expires_at: string }[];
};
export type IdentitySummary = { authority?: Authority; ca: boolean; client: boolean; mechanism?: string; fingerprint?: string; expires_at?: string };
export type Setup = {
  revision: number; name: string; engine: string; access: SourceAccess; capture_credential_set: boolean;
  capture_credential_updated_at: string | null;
  identities: { source?: IdentitySummary };
  enabled_count: number;
  credential_delivery: {
    state: "saved" | "pending" | "applied" | "failed" | "unknown";
    observed_at: string | null;
    error_code: string | null;
    first_at?: string | null;
    retry_at?: string | null;
    http_status?: number | null;
  };
  capture_fault?: {
    state: string;
    observed_at: string | null;
    error_code: string | null;
    first_at?: string | null;
    retry_at?: string | null;
    http_status?: number | null;
  } | null;
  connector_name?: string | null;
};
export type Site = {
  connector_version: string;
  revision: number; configured: boolean; bound?: boolean; bootstrap_servers?: string; connect_origin?: string;
  identities: Partial<Record<TransportRole, IdentitySummary>>;
  credential_store: "pass" | "fail" | "unknown";
  credential_read?: "pass" | "fail" | "unknown";
  credential_error?: "credential_store" | "credential_receiver_unavailable";
  runtime_online: boolean;
  runtime_reason?: "never_seen" | "stale";
};
export type SiteCause = {
  code: string;
  missing?: string[];
  topic_prefix?: string;
  group_prefix?: string;
  principal?: string;
  paths?: string[];
  status?: number;
};
export type SiteCheck = {
  unverified?: string[];
  ready: boolean; kafka: boolean; connect: boolean; cluster: boolean; credential_store: Site["credential_store"]; runtime: boolean;
  storage: boolean; plugins: Record<string, boolean>;
  runtime_reason?: Site["runtime_reason"];
  storage_reason?: "not_provisioned" | "unreachable";
  credential_read?: Site["credential_store"];
  credential_error?: "credential_store" | "credential_receiver_unavailable";
  shared_history_identity?: boolean;
  causes?: { kafka?: SiteCause; connect?: SiteCause };
};
export type SiteTodo = {
  key: string;
  node: "kafka" | "connect" | "runtime" | "storage";
  title: string;
  reason: string;
  action: string;
  owner: "deployer" | "admin";
  params?: Record<string, string>;
};

function kafkaTodo(report: SiteCheck): SiteTodo {
  const cause = report.causes?.kafka;
  if (report.unverified?.includes("kafka") && !cause) return {
    key: "kafka", node: "kafka", owner: "admin", title: "cdc.check.kafka",
    reason: "cdc.map.unverified", action: "cdc.fix.kafka",
  };
  if (cause?.code === "permission_denied") {
    const missing = cause.missing?.includes("topic") && cause.missing.includes("group") ? "both"
      : cause.missing?.includes("group") ? "group" : "topic";
    return {
      key: "kafka", node: "kafka", owner: "deployer",
      title: "cdc.cause.kafka.permission_denied.title",
      reason: "cdc.cause.kafka.permission_denied.reason",
      action: cause.principal ? "cdc.cause.kafka.permission_denied.action" : "cdc.cause.kafka.permission_denied.actionAnonymous",
      params: {
        missing: "cdc.cause.kafka.missing." + missing,
        topic_prefix: cause.topic_prefix ?? "refraq_",
        group_prefix: cause.group_prefix ?? "refraq-",
        principal: cause.principal ?? "",
      },
    };
  }
  if (cause?.code) return {
    key: "kafka", node: "kafka", owner: "admin",
    title: "cdc.cause.kafka." + cause.code + ".title",
    reason: "cdc.cause.kafka." + cause.code + ".reason",
    action: "cdc.cause.kafka." + cause.code + ".action",
  };
  return {
    key: "kafka", node: "kafka", owner: "admin", title: "cdc.check.kafka",
    reason: report.unverified?.includes("kafka") ? "cdc.map.unverified" : "cdc.todo.kafka.reason",
    action: "cdc.fix.kafka",
  };
}

function connectTodo(report: SiteCheck): SiteTodo {
  const cause = report.causes?.connect;
  if (cause?.code === "connector_paths_denied") return {
    key: "connect", node: "connect", owner: "deployer",
    title: "cdc.cause.connect.connector_paths_denied.title",
    reason: "cdc.cause.connect.connector_paths_denied.reason",
    action: "cdc.cause.connect.connector_paths_denied.action",
    params: { status: String(cause.status ?? 403), paths: (cause.paths ?? []).join("|") },
  };
  if (cause?.code) return {
    key: "connect", node: "connect", owner: "admin",
    title: "cdc.cause.connect." + cause.code + ".title",
    reason: "cdc.cause.connect." + cause.code + ".reason",
    action: "cdc.cause.connect." + cause.code + ".action",
    params: cause.status ? { status: String(cause.status) } : undefined,
  };
  return {
    key: "connect", node: "connect", owner: "admin", title: "cdc.check.connect",
    reason: report.unverified?.includes("connect") ? "cdc.map.unverified" : "cdc.todo.connect.reason",
    action: "cdc.fix.connect",
  };
}

export function siteTodos(
  site: Pick<Site, "runtime_online" | "credential_store" | "credential_read" | "credential_error" | "runtime_reason" | "configured">,
  report?: SiteCheck,
): SiteTodo[] {
  const items: SiteTodo[] = [];
  const runtime = (reason?: Site["runtime_reason"]): SiteTodo => {
    const code = reason === "stale" ? "stale" : "never_seen";
    return {
      key: "runtime", node: "runtime", owner: "deployer",
      title: "cdc.runtime." + code + ".title",
      reason: "cdc.runtime." + code + ".reason",
      action: "cdc.runtime." + code + ".action",
    };
  };
  const store = (status: Site["credential_store"]): SiteTodo =>
    (report ?? site).credential_error === "credential_receiver_unavailable" ? {
      key: "credential_store", node: "connect", owner: "deployer",
      title: "cdc.fault.credential_receiver_unavailable.title",
      reason: "cdc.fault.credential_receiver_unavailable.reason", action: "cdc.fix.credential_receiver_unavailable",
    } : ({
    key: "credential_store", node: "connect", owner: "deployer",
    title: "cdc.todo.store.title",
    reason: status === "fail" ? "cdc.fix.credential_store" : "cdc.storeUnknown",
    action: status === "fail" ? "cdc.todo.store.action" : "cdc.storeUnknown",
  });
  const reader = (status: Site["credential_read"]): SiteTodo => ({
    key: "credential_read", node: "connect", owner: "deployer",
    title: "cdc.check.credential_read",
    reason: status === "fail" ? "cdc.readFailed" : "cdc.credentialReadUnverified",
    action: "cdc.fix.credential_read",
  });
  if (!report) {
    if (!site.runtime_online) items.push(runtime(site.runtime_reason));
    else if (site.configured && site.credential_store !== "pass") items.push(store(site.credential_store));
    else if (site.configured && site.credential_read !== "pass") items.push(reader(site.credential_read));
    return items;
  }
  if (!report.runtime) items.push(runtime(report.runtime_reason));
  else if (report.connect && report.cluster) {
    if (report.credential_store !== "pass") items.push(store(report.credential_store));
    else if (report.credential_read !== "pass") items.push(reader(report.credential_read));
  }
  if (!report.storage) {
    const code = report.storage_reason;
    items.push(code === "not_provisioned" || code === "unreachable" ? {
      key: "storage", node: "storage", owner: "deployer",
      title: "cdc.storage." + code + ".title",
      reason: "cdc.storage." + code + ".reason",
      action: "cdc.storage." + code + ".action",
    } : {
      key: "storage", node: "storage", owner: "deployer",
      title: "cdc.check.storage", reason: "cdc.fix.storage", action: "cdc.fix.storage",
    });
  }
  if (!report.kafka) items.push(kafkaTodo(report));
  if (!report.connect) items.push(connectTodo(report));
  else {
    if (!report.cluster) items.push({
      key: "cluster", node: "connect", owner: "admin",
      title: report.unverified?.includes("cluster") ? "cdc.map.clusterUnknown" : "cdc.map.cluster",
      reason: report.unverified?.includes("cluster") ? "cdc.map.unverified" : "cdc.todo.cluster.reason",
      action: "cdc.fix.cluster",
    });
    if (report.unverified?.includes("plugins")) items.push({
      key: "plugin", node: "connect", owner: "deployer", title: "cdc.check.plugin",
      reason: "cdc.map.install", action: "cdc.map.install",
    });
    else if (!Object.values(report.plugins).some(Boolean)) items.push({
      key: "plugin", node: "connect", owner: "deployer", title: "cdc.check.plugin",
      reason: "cdc.todo.plugin.reason", action: "cdc.map.noPlugin",
    });
  }
  return items;
}
export type Addresses = { bootstrap_servers: string; connect_origin: string };
export type Fields = Record<string, string>;
export type Draft = Partial<Record<TransportRole, Fields | null>>;

export const picker: RecordPickerAdapter = {
  async search(q, signal) {
    const page = await listSources({ q: q.trim() || undefined, limit: RECORD_PICKER_LIMIT, offset: 0, signal });
    return page.items.filter(source => source.engine).map(source => ({ id: source.id, name: source.name, key: source.key }));
  },
  resolve(ids, signal) {
    return resolveEach(ids, async id => {
      const { source } = await getSource(id, { signal });
      return { id: source.id, name: source.name, key: source.key };
    });
  },
};

export function validOrigin(value: string) {
  if (value.length > 512 || !/^https:\/\/(?:[a-z0-9._-]+|\[[0-9a-f:]+\])(?::[0-9]{1,5})?\/?$/i.test(value)) return false;
  try {
    const url = new URL(value);
    return Boolean(url.hostname.replace(/[.-]/g, "")) && url.port !== "0";
  } catch { return false; }
}

export function validBrokers(address: string) {
  return address.length <= 4096 && address.split(",").every(item => {
    const match = /^([a-z0-9.-]+):([0-9]{1,5})$/i.exec(item);
    return match && /[a-z0-9]/i.test(match[1]) && +match[2] > 0 && +match[2] <= 65535;
  });
}

export function canCopyTls(value?: Fields | null) {
  return Boolean((value?.ca_id || value?.ca) && value.cert && value.key && !Object.values(value).includes("pending"));
}

export function transportPatch(draft: Draft, reuse: boolean): Draft {
  if (!reuse || !draft.kafka || !canCopyTls(draft.kafka)) return draft;
  const { ca_id, ca, cert, key, key_password } = draft.kafka;
  return { ...draft, connect: { ca_id, ca, cert, key, key_password } };
}

export function endpointChanged(role: TransportRole, saved: Site, values: Addresses) {
  const key = role === "connect" ? "connect_origin" : "bootstrap_servers";
  return Boolean(saved.identities[role] && saved[key] !== values[key]);
}

export function draftError(saved: Site, addresses: Addresses, identities: Draft, panel?: "kafka" | "connect") {
  if (panel !== "connect" && addresses.bootstrap_servers && !validBrokers(addresses.bootstrap_servers)) return "mirrorGuide.invalid.bootstrap_servers";
  if (panel !== "kafka" && addresses.connect_origin && !validOrigin(addresses.connect_origin)) return "mirrorGuide.invalid.connect_origin";
  for (const role of transportRoles) {
    if (panel && panel !== (role === "history" ? "kafka" : role)) continue;
    const value = identities[role];
    if (endpointChanged(role, saved, addresses) && value === undefined) return "problems.MIRROR_REPLACE_IDENTITY";
    if (!value) continue;
    if (Object.values(value).includes("pending")) return "cdc.chooseValidPem";
    if (!value.ca && !value.ca_id) return "mirrorCa.choose";
    if (value.rotate) {
      if (!saved.identities[role] || endpointChanged(role, saved, addresses)) return "problems.MIRROR_REPLACE_IDENTITY";
      continue;
    }
    if ((role === "connect" || "cert" in value || value.key || value.key_password) && !(value.cert && value.key))
      return "mirrorGuide.pairRequired";
    if (value.mechanism && !(value.username && value.password)) return "mirrorGuide.saslRequired";
  }
}

export function identityChanges(draft: Draft) {
  const identities: Draft = {}, rotate_ca: Draft = {};
  for (const role of transportRoles) {
    const value = draft[role];
    if (value?.rotate) rotate_ca[role] = { ca: value.ca, ca_id: value.ca_id };
    else if (value !== undefined) identities[role] = value;
  }
  return Object.keys(rotate_ca).length ? { identities, rotate_ca } : { identities };
}
