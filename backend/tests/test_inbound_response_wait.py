"""The inbound deadline may outlast a Redis socket read."""

from types import SimpleNamespace

import pytest

from backend.channel import inbound_response


@pytest.mark.parametrize("wake_at", [5.0, None])
def test_redis_wait_respects_inbound_deadline(monkeypatch, wake_at):
    elapsed = 0.0
    answered = False

    def blpop(keys, timeout):
        nonlocal elapsed, answered
        assert keys == ["refraq:channel:inbound-response:job1:wake"]
        assert 0 < timeout < 3
        if wake_at is not None and elapsed + timeout >= wake_at:
            elapsed = wake_at
            answered = True
            return (keys[0], "1")
        elapsed += timeout
        return None

    redis = SimpleNamespace(blpop=blpop)
    monkeypatch.setattr(inbound_response, "get_redis", lambda: redis)
    monkeypatch.setattr(inbound_response, "time", SimpleNamespace(monotonic=lambda: elapsed))
    store = inbound_response.RedisInboundResponseStore()
    monkeypatch.setattr(store, "read", lambda _job: {"status": 200} if answered else None)
    response = store.wait("job1", 7.25)
    assert response == ({"status": 200} if wake_at else None)
    assert elapsed == (wake_at or 7.25)
