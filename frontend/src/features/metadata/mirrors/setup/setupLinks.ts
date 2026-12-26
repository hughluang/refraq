const sourceIssues = new Set([
  "capture_admission", "capture_credential_missing", "table_unqualified", "mirror_permission_blocked", "mirror_schema_blocked",
]);

export function setupStepForReadiness(key: string) {
  return sourceIssues.has(key) ? "source" : null;
}

export function setupHref(sourceId?: string | null, step?: "source" | "site") {
  const query = new URLSearchParams();
  if (sourceId) query.set("source_id", sourceId);
  if (step) query.set("step", step);
  return "/console/mirrors/setup" + (query.size ? "?" + query : "");
}
