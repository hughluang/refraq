import { CAPTURE_FAULTS, type CaptureFaultCode } from "./captureFault";

const sourceIssues = new Set([
  "capture_profile_unavailable", "capture_admission", "capture_credential_missing", "table_unqualified", "mirror_permission_blocked", "mirror_schema_blocked",
  "source_tls_hostname", "source_tls_untrusted", "source_login_rejected", "source_unreachable",
  "capture_signal_missing", "table_prerequisite",
]);

const siteNodes = new Map([
  ["runtime_stale", "runtime"], ["runtime_never_seen", "runtime"], ["credential_store", "connect"],
  ["credential_revision_conflict", "runtime"], ["connector_failed", "connect"],
  ["history_tls_identity_required", "history"], ["unconfirmed", "runtime"],
  ["connect_credential_unreadable", "connect"], ["connect_paths_denied", "connect"],
  ["connect_unreachable", "connect"], ["connector_rejected", "connect"],
  ["delivery_blocked", "runtime"], ["mirror_storage_unavailable", "storage"],
]);

function captureFault(key: string) {
  return key in CAPTURE_FAULTS ? CAPTURE_FAULTS[key as CaptureFaultCode] : undefined;
}

export function setupStepForReadiness(key: string) {
  const fault = captureFault(key);
  if (fault) return fault.step;
  if (key === "site_unconfigured" || siteNodes.has(key)) return "site";
  return sourceIssues.has(key) ? "source" : null;
}

function siteNodeFor(readinessKey?: string) {
  if (!readinessKey) return;
  const mapped = siteNodes.get(readinessKey);
  if (mapped) return mapped;
  const fault = captureFault(readinessKey);
  return fault && "node" in fault ? fault.node : undefined;
}

export function setupHref(sourceId?: string | null, step?: "source" | "site", readinessKey?: string) {
  const query = new URLSearchParams();
  if (sourceId) query.set("source_id", sourceId);
  if (step) query.set("step", step);
  const node = siteNodeFor(readinessKey);
  if (node) query.set("node", node);
  return "/console/mirrors/setup" + (query.size ? "?" + query : "");
}
