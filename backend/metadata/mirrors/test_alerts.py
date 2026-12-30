"""Alert episodes notify once and again only after recovery."""

from datetime import UTC, datetime, timedelta

from backend.metadata.mirrors.alerts import _episode
from backend.metadata.mirrors.diagnostic_store import DiagnosticStore


def test_alert_episode_notifies_once_then_recovers():
    store = DiagnosticStore(memory=True, transaction=None)
    events = []
    now = datetime(2026, 12, 28, 6, tzinfo=UTC)

    def fire():
        events.append("open")

    def recover():
        events.append("recover")

    _episode(store, "lag:m1", True, threshold=0, now=now, fire=fire, recover=recover)
    _episode(store, "lag:m1", True, threshold=0, now=now + timedelta(minutes=1), fire=fire, recover=recover)
    _episode(store, "lag:m1", False, threshold=0, now=now + timedelta(minutes=2), fire=fire, recover=recover)
    _episode(store, "lag:m1", False, threshold=0, now=now + timedelta(minutes=3), fire=fire, recover=recover)
    assert events == ["open", "recover"]

    events.clear()
    _episode(store, "attention:m1", True, threshold=300, now=now, fire=fire, recover=recover)
    _episode(store, "attention:m1", True, threshold=300, now=now + timedelta(minutes=4), fire=fire, recover=recover)
    assert events == []
    _episode(store, "attention:m1", True, threshold=300, now=now + timedelta(minutes=5), fire=fire, recover=recover)
    assert events == ["open"]


def test_pending_stop_is_alerted_even_without_enabled_tables(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from backend.metadata.mirrors import alerts

    binding = dict(desired="stopped", owner_epoch=1, stop_ack=None)
    session = SimpleNamespace(execute=lambda _: [("s1", binding)], scalars=lambda _: [])
    monkeypatch.setattr(alerts, "read", lambda *_: SimpleNamespace(revision=1, status={"runtime_until": 1e12}))
    events = []
    monkeypatch.setattr(alerts, "enqueue_notification", lambda _, **kw: events.append(kw))
    store = DiagnosticStore(memory=True, transaction=None)
    def check():
        return alerts.check_alerts(store=store, session_factory=lambda: nullcontext(session))

    assert check()["opened"] == 1
    assert check()["opened"] == 0
    binding["stop_ack"] = {"confirmed": True}
    assert check()["recovered"] == 1
    assert [e["severity"] for e in events] == ["critical", "info"]
    assert all(e["event_type"] == "cdc.disable_unconfirmed" for e in events)
