"""Operations projection of a Mirror: lifecycle evidence, waits, readiness and progress.

Every read takes the Mirror store it runs against, so Console reads, fleet reads and
diagnostics project the same evidence from the store they were given.
"""

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime

from backend.core.time import utc_now
from backend.metadata.capture.configuration import SnapshotWindow, snapshot_dispatch_allowed
from backend.metadata.capture.store import load_binding
from backend.metadata.mirrors import lifecycle
from backend.metadata.mirrors.lifecycle import open_evidence
from backend.metadata.mirrors.schemas import Operation

__all__ = ["SourceLifecycle", "present", "snapshot_progress", "source_lifecycle"]


def snapshot_progress(snapshot, stage):
    if stage is None:
        return None
    generation = snapshot["binding"]["generation_id"]
    sample = snapshot.get("progress_sample") or {}
    scan = snapshot.get("scan")
    evidence = snapshot["completion"] if stage == "catching_up" else scan or sample
    milliseconds = evidence.get("timestamp")
    observed_at = (datetime.fromtimestamp(milliseconds / 1000, UTC)
                   if type(milliseconds) is int and 0 <= milliseconds < 253402300800000 else None)
    # Older ledgers mixed byte counters into lifecycle samples without retaining
    # their measurement time. Preserve those values with unknown provenance.
    measured = snapshot.get("byte_sample") or sample
    scanned_bytes = measured.get("scanned_bytes")
    total = measured.get("scan_total_bytes")
    percent = 100 if scan else None
    if not scan and scanned_bytes is not None and total:
        percent = 100 * scanned_bytes / total
    byte_time = measured.get("timestamp") if snapshot.get("byte_sample") else None
    bytes_observed_at = (datetime.fromtimestamp(byte_time / 1000, UTC)
                         if type(byte_time) is int and 0 <= byte_time < 253402300800000 else None)
    return dict(stage=stage, generation_id=generation, notification_offset=evidence["offset"],
                observed_at=observed_at, scanned_bytes=scanned_bytes, scan_percent=percent, scan_complete=bool(scan),
                byte_notification_offset=measured.get("offset") if snapshot.get("byte_sample") else None,
                bytes_observed_at=bytes_observed_at)


def _wait_reason(store, session, mirror, pending, state):
    if not mirror["enabled"]:
        return None
    source_id = mirror["source_id"]
    source = store.source(session, source_id)
    if source is None:
        return None
    if source.status == "disabled":
        return "source_disabled", "Enable the Source to allow capture."
    if not source.capture_credential_ciphertext:
        return "capture_credential_missing", "Configure the Source capture credential."
    allocation = state.get("allocation", {})
    owner = allocation.get("command", {})
    current_owner = owner and all(owner.get(key) == state.get(key) for key in (
        "source_id", "owner_epoch", "runtime_instance_id", "capture_generation",
    ))
    scope = allocation.get("scope") or owner.get("replacement", {}).get("scope", {})
    approved = scope.get("profile", {}).get("tables")
    if current_owner and approved is not None and mirror["qualified_table"] not in approved:
        return "table_unqualified", "Qualify this table in the assigned Source capture profile."
    if not source.snapshot_window or owner.get("kind") == "replace_owner":
        return None
    if pending:
        generation = (pending.get("allocation") or {}).get("generation_id")
        snapshot = state.get("incremental_snapshots", {}).get("generations", {}).get(generation, {})
        if (snapshot.get("state") in (None, "awaiting_dispatch", "waiting_window")
                and not snapshot_dispatch_allowed(SnapshotWindow.model_validate(source.snapshot_window), utc_now())):
            return "snapshot_window_closed", "Wait for the Source snapshot window to open."
    return None


def _admission_check(store, session, source_id, state):
    """Only report current management evidence. Reading a Mirror must not probe services."""
    from backend.metadata.capture.setup_store import delivery_summary, health, read

    db = store.database(session)
    site = read(db, "site")

    def check(key, action, *, result="fail", observed_at=None, owner="deployer"):
        return dict(key=key, result=result, expected=None, observed=None, observed_at=observed_at,
                    owner=owner, action=action)

    if not site.status.get("configured"):
        return check("site_unconfigured", "Complete site connection settings.")
    runtime = health(site)
    if not runtime["runtime_online"]:
        return check("runtime_" + runtime["runtime_reason"], "Check the capture process heartbeat.", result="unknown")
    if runtime.get("credential_error") == "credential_receiver_unavailable":
        return check("credential_receiver_unavailable", "Check receiver availability and gateway authorization.")
    if runtime["credential_store"] == "fail":
        return check("credential_store", "Check the credential receiver and its local storage.")
    if runtime["credential_read"] == "fail":
        return check("connect_credential_unreadable", "Check worker permissions and the file provider.")
    if state.get("desired") != "configured":
        return None
    source = store.source(session, source_id)
    if source is None:
        return None
    from backend.metadata.capture.setup_store import capture_fault

    row = read(db, source_id)
    delivery = delivery_summary(source, row, site, state, count=1)
    fault = capture_fault(source, row, site, state, count=1)
    actions = {
        "credential_receiver_unavailable": ("deployer", "Check receiver availability and gateway authorization."),
        "credential_store": ("deployer", "Check the credential receiver and its local storage."),
        "connector_failed": ("deployer", "Check the connector task and its database and credential access."),
        "capture_profile_unavailable": ("admin", "Check the capture login, Source CA and database prerequisites."),
        "history_tls_identity_required": ("admin", "Configure the schema history TLS identity."),
        "credential_revision_conflict": ("deployer", "Check the installed credential revision."),
        "source_tls_hostname": ("dba", "Replace the Source certificate with one whose SAN includes the connection address."),
        "source_tls_untrusted": ("admin", "Install the issuing CA for the Source certificate."),
        "source_login_rejected": ("dba", "Restore the capture login and its password."),
        "source_unreachable": ("dba", "Restore network access to the Source database."),
        "connect_credential_unreadable": ("deployer", "Make the published credential files readable on every Connect worker."),
        "connect_paths_denied": ("deployer", "Grant the capture client access to the Connect connector paths."),
        "connect_unreachable": ("deployer", "Restore the Connect HTTPS endpoint."),
        "connector_rejected": ("deployer", "Inspect the Connect rejection and correct the connector configuration."),
        "capture_signal_missing": ("dba", "Create the capture signal table required by the Source profile."),
        "table_prerequisite": ("dba", "Restore the table schema or read permission required for capture."),
        "delivery_blocked": ("deployer", "Restore snapshot and delivery progress for this Source."),
        "mirror_storage_unavailable": ("deployer", "Restore the Mirror storage connection."),
    }
    observed = fault or delivery
    code = observed.get("error_code")
    if observed.get("state") == "failed" and code in actions:
        owner, action = actions[code]
        item = check(code, action, observed_at=observed.get("observed_at"))
        item["owner"] = owner
        return item
    if code == "unconfirmed":
        return check(code, "The capture process did not receive a Connect reply.", result="unknown",
                     observed_at=observed.get("observed_at"))
    return None


def _lifecycle_view(store, session, mirror, operations, context):
    evidence = open_evidence(mirror, operations, context.state, context.scope)
    pending = evidence.pending
    progress = snapshot_progress(evidence.snapshot, evidence.stage)
    reason = _wait_reason(store, session, mirror, pending, context.state)
    eligible = reason is None or reason[0] == "snapshot_window_closed"
    admitted = eligible and evidence.admitted
    profile = deepcopy(mirror["profile"])
    readiness = deepcopy(mirror["readiness"])
    if admitted:
        profile = {"qualification": "qualified"}
        readiness = [dict(key="capture_admission", result="pass", expected=None,
                          observed="Current table generation verified and Source capture revision applied", observed_at=context.state.get("observed_at"),
                          owner="runtime", action="")]
    if mirror["enabled"]:
        check = _admission_check(store, session, mirror["source_id"], context.state)
        pending_open = pending and not admitted and not reason and evidence.status == "waiting" and not mirror["published_generation_id"]
        capture_fail = bool(check and check["result"] == "fail" and check["key"] not in {
            "site_unconfigured", "credential_store"} and not str(check["key"]).startswith("runtime_"))
        if check and (pending_open or capture_fail):
            readiness = [item for item in readiness if item["key"] != "capture_admission"]
            readiness.append(check)
    if reason:
        key, action = reason
        if not admitted:
            readiness = [item for item in readiness if item["key"] != "capture_admission"]
        readiness.append(dict(key=key, result="fail", expected=None, observed=None, observed_at=None,
                              owner="deployer", action=action))
    blocker = mirror.get("blocker") if mirror["enabled"] else None
    if blocker:
        cause = blocker["cause"]
        action = {"permission": "Restore the table read permission.", "schema": "Verify the table schema and key.",
                  "continuity": "Verify log coverage across the interrupted interval."}[cause]
        readiness.append(dict(key=f"mirror_{cause}_blocked", result="fail", expected=None, observed=None,
                              observed_at=blocker["last_checked_at"], owner="runtime", action=action))
    if evidence.snapshot is not None and evidence.snapshot["state"] == "blocked":
        readiness.append(dict(key="incremental_snapshot_blocked", result="fail", expected=None,
                              observed="The current snapshot could not be verified.", observed_at=None,
                              owner="deployer", action="Resolve the snapshot evidence conflict before retrying capture."))
    return dict(status=evidence.status, progress=progress, profile=profile, readiness=readiness)


@dataclass(frozen=True)
class SourceLifecycle:
    state: dict
    scope: list


def source_lifecycle(store, session, source_id):
    """Read the Source's capture state with its dispatch scope."""
    state = load_binding(store.database(session), source_id) or {}
    scope = lifecycle.read_dispatch_scope(store, session, source_id, state=state) if state else []
    return SourceLifecycle(state, scope)


def present(store, session, mirror, context):
    """Project a stored Mirror with its current lifecycle evidence and public operations."""
    operations = store.ops(session, mirror["id"])
    result = deepcopy(mirror)
    # Mirrors stored before engine expansion could only exist on PostgreSQL Sources.
    result.setdefault("source_engine", "postgresql")
    result.pop("blocker", None)
    result.pop("deletion_reservation", None)
    gate = store.history_gate(session, mirror["id"])
    result["history_epoch"] = store.history_epoch(session, mirror) if mirror["published_generation_id"] else None
    if gate is None or gate.status != "available" or gate.history_epoch != mirror.get("history_epoch"):
        result["retained_lower_bound"] = result["committed_upper_bound"] = None
    result.update(_lifecycle_view(store, session, mirror, operations, context))
    result["operations"] = []
    for op in sorted(operations, key=lambda item: (item["requested_at"], item["id"])):
        public = {key: op[key] for key in Operation.model_fields}
        certificate = op.get("publication_receipt", {}).get("certificate_ref")
        if op["state"] == "applied" and certificate:
            public["observed_evidence_refs"] = list(dict.fromkeys([*public["observed_evidence_refs"], certificate]))
        result["operations"].append(public)
    return result
