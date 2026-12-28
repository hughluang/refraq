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
