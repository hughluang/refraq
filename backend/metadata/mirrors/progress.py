"""Latest per-table sync observations written by the capture runtime."""

from datetime import timedelta

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import format_instant, parse_instant, utc_now
from backend.metadata.mirrors.diagnostic_store import DiagnosticStore

KIND = "progress"
VALID_SECONDS = 90
STALL_SECONDS = 15 * 60
_store = None


def bind_store(store):
    global _store
    _store = store
    return store


def diagnostic_store():
    global _store
    if _store is None:
        settings = get_settings()
        _store = DiagnosticStore(memory=settings.store_backend == "memory", transaction=session_scope)
    return _store


def _hour_key(value):
    return format_instant(value.replace(minute=0, second=0, microsecond=0))


def _hour_buckets(previous):
    buckets = {}
    for item in previous or []:
        try:
            buckets[_hour_key(parse_instant(item["at"]))] = int(item["changes"])
        except (KeyError, TypeError, ValueError):
            continue
    return buckets


def _hour_series(buckets, observed_at):
    current = observed_at.replace(minute=0, second=0, microsecond=0)
    series = []
    hour = current - timedelta(hours=23)
    while hour <= current:
        at = format_instant(hour)
        series.append({"at": at, "changes": max(0, int(buckets.get(at, 0)))})
        hour += timedelta(hours=1)
    return series


def _hours(previous, added, observed_at):
    buckets = _hour_buckets(previous)
    key = _hour_key(observed_at)
    buckets[key] = buckets.get(key, 0) + max(0, int(added or 0))
    return _hour_series(buckets, observed_at)


def record(mirror_id, observation, *, store=None):
    """Replace the latest observation. A failed write must not interrupt delivery."""
    store = store or diagnostic_store()
    observed_at = parse_instant(observation["observed_at"])

    def change(previous):
        previous = previous or {}
        hours = _hours(previous.get("hours"), observation.get("live_changes"), observed_at)
        sticky = ("last_change_at", "last_commit_at", "data_through", "row_count", "row_count_at")
        merged = {**previous, **observation}
        for key in sticky:
            if observation.get(key) is None and previous.get(key) is not None:
                merged[key] = previous[key]
        value = {**merged, "hours": hours, "changes_24h": sum(item["changes"] for item in hours)}
        if observation.get("row_count") is None and previous.get("row_count") is not None:
            value["row_count"] = previous["row_count"]
            value["row_count_at"] = previous.get("row_count_at")
        written = observation.get("written")
        earlier = previous.get("written")
        earlier_at = previous.get("observed_at")
        remaining = None
        total = observation.get("total")
        if (type(written) is int and type(earlier) is int and type(total) is int and earlier_at
                and written > earlier and total > written):
            elapsed = (observed_at - parse_instant(earlier_at)).total_seconds()
            if elapsed > 0:
                remaining = int((total - written) / ((written - earlier) / elapsed))
        value["remaining_seconds"] = remaining if remaining and remaining > 0 else None
        value["valid_until"] = format_instant(observed_at + timedelta(seconds=VALID_SECONDS))
        return value

    return store.update(KIND, mirror_id, change)


def _fresh(value, now):
    if not value or not value.get("valid_until"):
        return False
    try:
        return parse_instant(value["valid_until"]) > now
    except (TypeError, ValueError):
        return False


def present(value, *, now=None, engine=None):
    """Project a stored observation. Missing or expired rows stay explicit."""
    now = now or utc_now()
    if not value:
        return None
    stale = not _fresh(value, now)
    supported = engine == "mssql" if engine else bool(value.get("data_through_supported"))
    observed_at = value.get("observed_at")
    try:
        hours = _hour_series(_hour_buckets(value.get("hours")), parse_instant(observed_at)) if observed_at else []
    except (TypeError, ValueError):
        hours = value.get("hours") or []
    return dict(
        observed_at=value.get("observed_at"),
        stale=stale,
        phase=value.get("phase"),
        written=value.get("written"),
        received=value.get("received"),
        total=value.get("total"),
        total_source=value.get("total_source"),
        pending=value.get("pending"),
        data_through=None if stale else value.get("data_through"),
        data_through_supported=supported,
        last_change_at=value.get("last_change_at"),
        last_commit_at=value.get("last_commit_at"),
        changes_24h=value.get("changes_24h"),
        hours=hours,
        row_count=value.get("row_count"),
        row_count_at=value.get("row_count_at"),
        waiting_for=value.get("waiting_for"),
        source_stalled=bool(value.get("source_stalled")) and not stale,
        source_stall_reason=None if stale else value.get("source_stall_reason"),
        remaining_seconds=None if stale else value.get("remaining_seconds"),
    )


def read(mirror_id, *, store=None, now=None, engine=None):
    store = store or diagnostic_store()
    return present(store.read(KIND, mirror_id), now=now, engine=engine)


def stalled(value, now):
    projected = present(value, now=now)
    return bool(projected and projected["source_stalled"])
