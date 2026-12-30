import { useCan, useTranslate } from "@refinedev/core";
import { Instant } from "@/components/display/Instant";
import { ConsoleLink } from "@/components/navigation/ConsoleLink";
import { setupHref, setupStepForReadiness } from "./setup/setupLinks";
import { getMirrorStopEvidence } from "./stopEvidence";
import type { Mirror } from "./types";

export const queueReasons = new Set(["snapshot_window_closed"]);
const waitReasons = new Set([...queueReasons, "source_disabled", "capture_credential_missing", "table_unqualified", "incremental_snapshot_blocked"]);
const setupReasons = new Map([
  ["runtime_stale", ["cdc.runtime.stale.title", "cdc.runtime.stale.action"]],
  ["runtime_never_seen", ["cdc.runtime.never_seen.title", "cdc.runtime.never_seen.action"]],
  ["site_unconfigured", ["mirrors.wait.site_unconfigured", "cdc.fix.unconfigured"]],
  ["credential_receiver_unavailable", ["cdc.fault.credential_receiver_unavailable.title", "cdc.fix.credential_receiver_unavailable"]],
  ["credential_store", ["mirrors.wait.credential_store", "cdc.fix.credential_store"]],
  ["connector_failed", ["mirrors.wait.connector_failed", "cdc.fix.connector_failed"]],
  ["capture_profile_unavailable", ["mirrors.wait.capture_profile_unavailable", "cdc.fix.capture_profile_unavailable"]],
  ["credential_revision_conflict", ["mirrors.wait.credential_revision_conflict", "cdc.fix.credential_revision_conflict"]],
  ["history_tls_identity_required", ["mirrors.wait.history_tls_identity_required", "cdc.fix.history_tls_identity_required"]],
  ["unconfirmed", ["mirrors.wait.unconfirmed", "cdc.fix.unconfirmed"]],
  ["source_tls_hostname", ["cdc.fault.source_tls_hostname.title", "cdc.fault.source_tls_hostname.action"]],
  ["source_tls_untrusted", ["cdc.fault.source_tls_untrusted.title", "cdc.fault.source_tls_untrusted.action"]],
  ["source_login_rejected", ["cdc.fault.source_login_rejected.title", "cdc.fault.source_login_rejected.action"]],
  ["source_unreachable", ["cdc.fault.source_unreachable.title", "cdc.fault.source_unreachable.action"]],
  ["connect_credential_unreadable", ["cdc.fault.connect_credential_unreadable.title", "cdc.fault.connect_credential_unreadable.action"]],
  ["connect_paths_denied", ["cdc.fault.connect_paths_denied.title", "cdc.fault.connect_paths_denied.action"]],
  ["connect_unreachable", ["cdc.fault.connect_unreachable.title", "cdc.fault.connect_unreachable.action"]],
  ["connector_rejected", ["cdc.fault.connector_rejected.title", "cdc.fault.connector_rejected.action"]],
  ["capture_signal_missing", ["cdc.fault.capture_signal_missing.title", "cdc.fault.capture_signal_missing.action"]],
  ["table_prerequisite", ["cdc.fault.table_prerequisite.title", "cdc.fault.table_prerequisite.action"]],
  ["delivery_blocked", ["cdc.fault.delivery_blocked.title", "cdc.fault.delivery_blocked.action"]],
  ["mirror_storage_unavailable", ["cdc.fault.mirror_storage_unavailable.title", "cdc.fault.mirror_storage_unavailable.action"]],
]);

export function readinessLabel(key: string, t: ReturnType<typeof useTranslate>) {
  if (key === "capture_admission") return t("mirrors.captureAdmission");
  const setup = setupReasons.get(key);
  if (setup) return t(setup[0]);
  const cause = /^mirror_(permission|schema|continuity)_blocked$/.exec(key)?.[1];
  if (cause) return t(`mirrors.blocker.${cause}`);
  return waitReasons.has(key) ? t(`mirrors.wait.${key}`) : key;
}

export function readinessAction(item: Mirror["readiness"][number], t: ReturnType<typeof useTranslate>) {
  if (item.key === "capture_admission" && item.result === "unknown") return t("mirrors.confirmCapture");
  const setup = setupReasons.get(item.key);
  if (setup) return t(setup[1]);
  const cause = /^mirror_(permission|schema|continuity)_blocked$/.exec(item.key)?.[1];
  if (cause) return t(`mirrors.next.${cause}`);
  return waitReasons.has(item.key) ? t(`mirrors.action.${item.key}`) : item.action;
}

function outstanding(mirror: Mirror) {
  return mirror.readiness.filter(item => (item.result === "fail" || item.result === "unknown")
    && !(item.key === "capture_admission" && item.result === "unknown" && !item.observed_at && !item.observed
      && (mirror.published_generation_id || mirror.progress)));
}

export function waitingPhase(mirror: Mirror, t: ReturnType<typeof useTranslate>) {
  if (!mirror.enabled || mirror.status !== "waiting" || mirror.progress) return;
  const items = outstanding(mirror).filter(item => item.key === "capture_admission"
    || waitReasons.has(item.key) || setupReasons.has(item.key) || /^mirror_(permission|schema|continuity)_blocked$/.test(item.key));
  const reason = items.find(item => item.result === "fail" && !queueReasons.has(item.key))
    ?? items.find(item => item.key !== "capture_admission") ?? items[0];
  if (!reason) return;
  const queued = queueReasons.has(reason.key);
  const phase = queued ? "queued" : reason.result === "fail" ? "blocked" : "unconfirmed";
  const label = reason.key === "capture_admission" ? t("mirrors.wait.capture_admission") : readinessLabel(reason.key, t);
  return { key: reason.key, queued, status: t("mirrors.phase." + phase), label };
}

export function currentOpen(mirror: Mirror) {
  if (!mirror.enabled) return;
  const opens = mirror.operations.filter(operation =>
    operation.kind === "open" && operation.control_revision === mirror.control.control_revision);
  // The API returns operations oldest first, including replaced attempts in the same revision.
  return opens.findLast(operation => operation.state === "pending")
    ?? opens.findLast(operation => operation.state === "applied");
}

export function MirrorEvent({ mirror }: { mirror: Mirror }) {
  const t = useTranslate();
  const open = currentOpen(mirror);
  const op = open?.state === "pending" ? open : undefined;
  const blocker = outstanding(mirror).find(item => item.result === "fail" || item.observed_at);
  const progress = mirror.progress;
  const published = !!mirror.published_generation_id;
  const request = op && op.control_revision === 1 && mirror.operations.length === 1 ? "first" : "request";
  const stop = getMirrorStopEvidence(mirror);
  return <>
    {stop?.state === "pending" && <div>{t("mirrors.event.disableRequested")}</div>}
    {stop?.state === "confirmed" && <div>{t("mirrors.event.stopConfirmed")} · <Instant value={stop.observedAt} /></div>}
    {published && <div>{t("mirrors.event.published")}</div>}
    {published && <div>{t("mirrors.freshnessUnknown")}</div>}
    {published && op && <div>{t("mirrors.event.retained")}</div>}
    {blocker && <div>{readinessLabel(blocker.key, t)} · {t(`mirrors.result.${blocker.result}`)} {blocker.observed_at && <Instant value={blocker.observed_at} />}</div>}
    {progress && <div>{t(`mirrors.event.${progress.stage}`)} {progress.observed_at && <Instant value={progress.observed_at} />}</div>}
    {!progress && op && <div>{t(`mirrors.event.${request}`)} · {t("mirrors.requestedAt")} <Instant value={op.requested_at} /></div>}
    {!stop && !published && !progress && !op && !blocker && <div>{t("mirrors.unknownEvidence")}</div>}
  </>;
}

export function SetupStepLink({ sourceId, readinessKey }: { sourceId: string; readinessKey: string }) {
  const t = useTranslate();
  const step = setupStepForReadiness(readinessKey);
  const site = step === "site";
  const { data } = useCan({ resource: site ? "settings" : "sources", action: "edit" });
  const read = useCan({ resource: "settings", action: "list" });
  if (!step || !(data?.can || (site && read.data?.can))) return null;
  return <ConsoleLink href={setupHref(sourceId, step, readinessKey)}>{t(site ? "mirrorConfig.site" : "mirrorSetup.openStep")}</ConsoleLink>;
}

export function MirrorNextAction({ mirror }: { mirror: Mirror }) {
  const t = useTranslate();
  const blockers = outstanding(mirror);
  return <>{blockers.length ? blockers.map(item => <div key={item.key}>
    <div>{readinessAction(item, t)}</div>
    <SetupStepLink sourceId={mirror.source_id} readinessKey={item.key} />
  </div>) : t("mirrors.checkLater")}</>;
}
