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
};
export type Site = {
  revision: number; enabled: boolean; bootstrap_servers?: string; connect_origin?: string;
  identities: Partial<Record<TransportRole, IdentitySummary>>;
  agent: { paired: boolean; online: boolean };
  runtime_online: boolean;
};
export type SiteCheck = {
  ready: boolean; kafka: boolean; connect: boolean; cluster: boolean; agent: boolean; runtime: boolean;
  storage: boolean; storage_error?: string; plugins: Record<string, boolean>;
};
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

export function draftError(saved: Site, addresses: Addresses, identities: Draft) {
  if (addresses.bootstrap_servers && !validBrokers(addresses.bootstrap_servers)) return "mirrorGuide.invalid.bootstrap_servers";
  if (addresses.connect_origin && !validOrigin(addresses.connect_origin)) return "mirrorGuide.invalid.connect_origin";
  for (const role of transportRoles) {
    const value = identities[role];
    if (endpointChanged(role, saved, addresses) && value === undefined) return "problems.MIRROR_REPLACE_IDENTITY";
    if (!value) continue;
    if (Object.values(value).includes("pending")) return "cdc.chooseValidPem";
    if (!value.ca && !value.ca_id) return "mirrorCa.choose";
    if ((role === "connect" || "cert" in value || value.key || value.key_password) && !(value.cert && value.key))
      return "mirrorGuide.pairRequired";
    if (value.mechanism && !(value.username && value.password)) return "mirrorGuide.saslRequired";
  }
}
