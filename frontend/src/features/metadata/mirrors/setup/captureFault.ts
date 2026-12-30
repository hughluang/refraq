export const CAPTURE_FAULTS = {
  source_tls_hostname: { owner: "dba", step: "source" as const },
  source_tls_untrusted: { owner: "admin", step: "source" as const },
  source_login_rejected: { owner: "dba", step: "source" as const },
  source_unreachable: { owner: "dba", step: "source" as const },
  connect_credential_unreadable: { owner: "deployer", step: "site" as const, node: "connect" },
  connect_paths_denied: { owner: "deployer", step: "site" as const, node: "connect" },
  connect_unreachable: { owner: "deployer", step: "site" as const, node: "connect" },
  connector_rejected: { owner: "deployer", step: "site" as const, node: "connect" },
  capture_signal_missing: { owner: "dba", step: "source" as const },
  table_prerequisite: { owner: "dba", step: "source" as const },
  delivery_blocked: { owner: "deployer", step: "site" as const, node: "runtime" },
  mirror_storage_unavailable: { owner: "deployer", step: "site" as const, node: "storage" },
  credential_receiver_unavailable: { owner: "deployer", step: "site" as const, node: "connect" },
  credential_store: { owner: "deployer", step: "site" as const, node: "connect" },
  connector_failed: { owner: "deployer", step: "site" as const, node: "connect" },
  capture_profile_unavailable: { owner: "admin", step: "source" as const },
  history_tls_identity_required: { owner: "admin", step: "site" as const, node: "history" },
  credential_revision_conflict: { owner: "deployer", step: "site" as const, node: "runtime" },
} as const;

export type CaptureFaultCode = keyof typeof CAPTURE_FAULTS;

export function isCaptureFault(code: string | null | undefined): code is CaptureFaultCode {
  return Boolean(code && code in CAPTURE_FAULTS);
}
