import { apiClient } from "@/lib/api";
import type { ScheduledTask } from "@/features/operations/schedules/types";
import type { OffsetPage } from "@/lib/pagination";
import type {
  CaptureCheckResult,
  CaptureCredential,
  CaptureTransport,
  TransportCheck,
  ConnectorSpec,
  Engine,
  SnapshotWindow,
  Source,
  SourceAccess,
} from "@/features/metadata/sources/types";

export function listSources(params?: {
  limit?: number;
  offset?: number;
  q?: string;
  engine?: Engine;
  signal?: AbortSignal;
}) {
  const qs = new URLSearchParams();
  if (params?.q) qs.set("q", params.q);
  if (params?.engine) qs.set("engine", params.engine);
  if (params?.limit != null) qs.set("limit", String(params.limit));
  if (params?.offset != null) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiClient<OffsetPage<Source>>(`/sources${suffix}`, {
    signal: params?.signal,
  });
}

export function getAccessSchema(engine: Engine) {
  return apiClient<{ engine: string; schema: ConnectorSpec }>(
    `/sources/access-schema/${engine}`,
  );
}

export function getSource(sourceId: string, init?: { signal?: AbortSignal }) {
  return apiClient<{ source: Source }>(`/sources/${sourceId}`, {
    signal: init?.signal,
  });
}

export function getSourceAccess(sourceId: string) {
  return apiClient<{ access: SourceAccess }>(`/sources/${sourceId}/access`);
}

export function createSource(body: {
  key: string;
  name: string;
  kind: "database";
  description?: string | null;
  engine: Engine;
  access: SourceAccess;
  capture_credential?: CaptureCredential | null;
  snapshot_window?: SnapshotWindow | null;
}) {
  return apiClient<{ source: Source }>("/sources", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function patchSource(
  sourceId: string,
  body: Partial<{
    name: string;
    description: string | null;
    status: "active" | "disabled";
    engine: Engine;
    access: SourceAccess;
    capture_credential: CaptureCredential | null;
    capture_transport: CaptureTransport | null;
    snapshot_window: SnapshotWindow | null;
  }>,
) {
  return apiClient<{ source: Source; schedules?: ScheduledTask[] }>(
    `/sources/${sourceId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export function checkTransport(sourceId: string, transport: CaptureTransport, signal: AbortSignal) {
  return apiClient<TransportCheck>(`/sources/${encodeURIComponent(sourceId)}/transport-check`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(transport),
    signal,
  });
}

export function deleteSource(sourceId: string) {
  return apiClient<void>(`/sources/${sourceId}`, { method: "DELETE" });
}

export type SourceTestResult = {
  ok: boolean;
  code?: string | null;
  message?: string | null;
};

export function testSourceDraft(body: {
  engine: Engine;
  access: SourceAccess;
}) {
  return apiClient<SourceTestResult>("/sources/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function testSource(
  sourceId: string,
  body: {
    engine?: Engine;
    access?: SourceAccess;
  },
) {
  return apiClient<SourceTestResult>(`/sources/${sourceId}/test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function checkCapture(
  sourceId: string,
  body: {
    engine?: Engine;
    access?: SourceAccess;
    capture_credential?: CaptureCredential;
  },
) {
  return apiClient<CaptureCheckResult>(`/sources/${sourceId}/capture-check`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
