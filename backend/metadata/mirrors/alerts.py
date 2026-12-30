"""Minute checks for CDC delay, source stall, runtime loss and sustained attention."""

from uuid import uuid4

from sqlalchemy import select

from backend.admin.notifications.service import enqueue_notification
from backend.core.db import session_scope
from backend.core.time import format_instant, parse_instant, utc_now
from backend.metadata.capture.setup_store import health, read
from backend.metadata.mirrors.models import MirrorRow
from backend.metadata.models import SourceCaptureBindingRow
from backend.metadata.mirrors.progress import diagnostic_store, present

LAG_SECONDS = 15 * 60
RUNTIME_SECONDS = 5 * 60
ATTENTION_SECONDS = 5 * 60
ALERT = "alert"


def _event_id():
    return "cdc" + uuid4().hex[:28]


def _notify(session, *, event_type, scope, severity, action, observed_at, state):
    enqueue_notification(
        session, event_id=_event_id(), event_type=event_type, scope=scope,
        evidence={"observed_at": observed_at, "state": state},
        severity=severity, responder="operator", safe_action=action,
    )


def _episode(store, key, active, *, threshold, now, fire, recover):
    previous = store.read(ALERT, key) or {}
    if active:
        since = previous.get("since") or format_instant(now)
        notified = bool(previous.get("notified"))
        if not notified and (now - parse_instant(since)).total_seconds() >= threshold:
            fire()
            notified = True
        store.update(ALERT, key, lambda _: {"since": since, "notified": notified, "active": True})
        return notified and not previous.get("notified")
    if previous.get("notified"):
        recover()
    if previous:
        store.update(ALERT, key, lambda _: {"since": None, "notified": False, "active": False})
    return False


def check_alerts(*, now=None, store=None, session_factory=session_scope):
    now = now or utc_now()
    store = store or diagnostic_store()
    opened = recovered = 0
    with session_factory() as session:
        site = read(session, "site")
        online = health(site)["runtime_online"]
        observed = format_instant(now)

        def runtime_fire():
            nonlocal opened
            _notify(session, event_type="cdc.runtime_offline", scope={"profile_id": "site"},
                    severity="critical", action="inspect_runtime", observed_at=observed, state="unavailable")
            opened += 1

        def runtime_recover():
            nonlocal recovered
            _notify(session, event_type="cdc.runtime_offline", scope={"profile_id": "site"},
                    severity="info", action="inspect_runtime", observed_at=observed, state="available")
            recovered += 1

        _episode(store, "runtime", not online, threshold=RUNTIME_SECONDS, now=now,
                 fire=runtime_fire, recover=runtime_recover)

        # A disabled last table no longer participates in per-Mirror alerts.
        # Keep its Source stop visible until retirement is acknowledged.
        for source_id, binding in session.execute(select(
                SourceCaptureBindingRow.source_id, SourceCaptureBindingRow.state)):
            stopping = (binding.get("desired") == "stopped" and binding.get("owner_epoch")
                        and not binding.get("stop_ack"))
            def stop_event(recovered_stop, sid=source_id):
                nonlocal opened, recovered
                _notify(session, event_type="cdc.disable_unconfirmed", scope={"source_id": sid},
                        severity="info" if recovered_stop else "critical", action="confirm_stop",
                        observed_at=observed, state="confirmed" if recovered_stop else "unconfirmed")
                if recovered_stop:
                    recovered += 1
                else:
                    opened += 1

            if stopping or binding.get("stop_ack"):
                _episode(store, "stop:" + source_id, stopping, threshold=0, now=now,
                         fire=lambda: stop_event(False), recover=lambda: stop_event(True))

        mirrors = list(session.scalars(select(MirrorRow)))
        progress_rows = store.all("progress")
        for mirror in mirrors:
            if not mirror.enabled:
                continue
            sync = present(progress_rows.get(mirror.id), now=now)
            lag = False
            if sync and not sync["stale"] and sync.get("data_through"):
                lag = (now - parse_instant(sync["data_through"])).total_seconds() > LAG_SECONDS
            stall = bool(sync and sync["source_stalled"])
            attention = mirror.effective_status in {"needs_attention", "source_fault"} or bool(
                (mirror.state or {}).get("blocker"))

            def notify(kind, severity, action, scope, state, *, recovery=False):
                nonlocal opened, recovered
                _notify(session, event_type=kind, scope=scope, severity="info" if recovery else severity,
                        action=action, observed_at=observed, state=state)
                if recovery:
                    recovered += 1
                else:
                    opened += 1

            scope = {"source_id": mirror.source_id, "mirror_id": mirror.id}
            _episode(store, "lag:" + mirror.id, lag, threshold=0, now=now,
                     fire=lambda scope=scope: notify("cdc.sync_lag", "warning", "inspect_sync_lag", scope, "blocked"),
                     recover=lambda scope=scope: notify("cdc.sync_lag", "warning", "inspect_sync_lag", scope, "available", recovery=True))
            _episode(store, "stall:" + mirror.id, stall, threshold=0, now=now,
                     fire=lambda scope=scope: notify("cdc.source_stall", "critical", "inspect_source_stall", scope, "blocked"),
                     recover=lambda scope=scope: notify("cdc.source_stall", "critical", "inspect_source_stall", scope, "available", recovery=True))
            _episode(store, "attention:" + mirror.id, attention, threshold=ATTENTION_SECONDS, now=now,
                     fire=lambda scope=scope: notify("cdc.sync_attention", "warning", "inspect_attention", scope, "blocked"),
                     recover=lambda scope=scope: notify("cdc.sync_attention", "warning", "inspect_attention", scope, "available", recovery=True))
    return {"opened": opened, "recovered": recovered}
