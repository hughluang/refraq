import type { CaptureTransport, SnapshotWindow, SourceAccess, TransportCheck } from "../../sources/types";
import type { RecordOption, RecordPickerAdapter } from "@/components/form/recordPickerAdapters";
import { apiClient } from "@/lib/api";

export const observers = ["gateway", "receipt", "notification"] as const;
export const identities = ["kafka", "connect", "history", "source", ...observers] as const;
export type Identity = typeof identities[number];
export const transportRoles = ["kafka", "connect", "history"] as const;
export type TransportRole = typeof transportRoles[number];
export type CaUpdates = Partial<Record<TransportRole, string>>;
export type Authority = {
  id: string; name: string; enabled: boolean; revision: number; expired: boolean; expires_at: string;
  certificates: { subject: string; issuer: string; fingerprint: string; expires_at: string }[];
};
export type IdentitySummary = { authority?: Authority; ca: boolean; client: boolean; mechanism?: string; fingerprint?: string; expires_at?: string };
export type RuntimeStatus = {
  online_instances?: string[]; locked?: boolean; instance?: string; state: string; observed_at?: string; stamp: number[]; applied?: number[];
  report?: { transport?: TransportCheck; source?: string; target?: string; gateway?: string; receipt?: string; notification?: string };
};
export type Setup = {
  revision: number; name: string; engine: string; access: SourceAccess; capture_credential_set: boolean;
  capture_credential_updated_at: string | null; snapshot_window: SnapshotWindow | null;
  connector_version: string; enabled_count: number; transport?: CaptureTransport; endpoints?: Record<string, string>;
  instances?: string[]; online_instances: string[]; signal_table?: string; locked: boolean;
  identities: Partial<Record<Identity | "api_kafka" | "api_connect", IdentitySummary>>; status: RuntimeStatus;
};
export type Site = {
  revision: number; target?: Record<string, string | number>; trust?: Record<string, Record<string, string>>;
};

export const picker: RecordPickerAdapter = {
  search: (q, signal) => apiClient<RecordOption[]>("/mirror-setup?q=" + encodeURIComponent(q), { signal }),
  resolve: (ids, signal) => Promise.all(ids.map(async id => {
    const rows = await apiClient<RecordOption[]>("/mirror-setup?source_id=" + encodeURIComponent(id), { signal });
    return rows[0] ?? { id, error: "missing" as const };
  })),
};

export function validOrigin(value: string) {
  if (value.length > 512 || !/^https:\/\/(?:[a-z0-9._-]+|\[[0-9a-f:]+\])(?::[0-9]{1,5})?\/?$/i.test(value)) return false;
  try {
    const url = new URL(value);
    return Boolean(url.hostname.replace(/[.-]/g, "")) && url.port !== "0";
  } catch { return false; }
}

export function validBrokers(value: CaptureTransport) {
  return value.bootstrap_servers.length <= 4096 &&
    value.bootstrap_servers.split(",").every(item => {
      const match = /^([a-z0-9.-]+):([0-9]{1,5})$/i.exec(item);
      return match && /[a-z0-9]/i.test(match[1]) && +match[2] > 0 && +match[2] <= 65535;
    });
}

export const transportValidators = {
  bootstrap_servers: validBrokers,
  connect_origin: (value: CaptureTransport) => validOrigin(value.connect_origin),
  connector_name: (value: CaptureTransport) => /^[a-z0-9_-]{1,128}$/i.test(value.connector_name),
  topic_prefix: (value: CaptureTransport) => /^[a-z0-9_.-]{1,200}$/i.test(value.topic_prefix),
};

export function validTransport(value: CaptureTransport) {
  return Object.values(transportValidators).every(validate => validate(value));
}

export type Fields = Record<string, string>;
export type Draft = Partial<Record<Identity, Fields | null>>;
export function transportPatch(
  draft: Draft, reuse: boolean, saved: Pick<Setup, "identities" | "transport">, values: CaptureTransport,
) {
  const result: Draft & { api_kafka?: null; api_connect?: null } = { ...draft };
  // Previously saved API credentials are bound to their original endpoints.
  if (saved.identities.api_kafka && saved.transport?.bootstrap_servers !== values.bootstrap_servers)
    result.api_kafka = null;
  if (saved.identities.api_connect && saved.transport?.connect_origin !== values.connect_origin)
    result.api_connect = null;
  if (reuse && canCopyTls(draft.kafka) && draft.kafka) {
    const { ca_id, cert, key, key_password } = draft.kafka;
    result.connect = { ca_id, cert, key, key_password };
  }
  return result;
}

export function canCopyTls(value?: Fields | null) {
  return Boolean(value?.ca_id && value.cert && value.key && ![value.cert, value.key].includes("pending"));
}

export function endpointChanged(role: TransportRole, saved: Setup, values: CaptureTransport) {
  const key = role === "connect" ? "connect_origin" : "bootstrap_servers";
  return Boolean(saved.identities[role] && saved.transport?.[key] !== values[key]);
}
