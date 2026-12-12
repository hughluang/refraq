"""Unit tests for backend.core.memo.SingleFlightMemo."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.core.memo import SingleFlightMemo, clear_all


def test_single_flight_coalesces_concurrent_callers() -> None:
    memo = SingleFlightMemo(15.0)
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def compute() -> str:
        nonlocal calls
        with calls_lock:
            calls += 1
        entered.set()
        assert release.wait(timeout=2.0)
        return "value"

    with ThreadPoolExecutor(max_workers=6) as pool:
        first = pool.submit(memo.get, "k1", compute)
        assert entered.wait(timeout=2.0)
        rest = [pool.submit(memo.get, "k1", compute) for _ in range(5)]
        release.set()
        results = [first.result(timeout=2.0)] + [f.result(timeout=2.0) for f in rest]

    assert calls == 1
    assert results == ["value"] * 6


def test_ttl_expiration_with_injected_clock() -> None:
    now = 100.0
    memo = SingleFlightMemo(15.0, clock=lambda: now)
    calls = 0

    def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert memo.get("k", compute) == 1
    now = 114.9
    assert memo.get("k", compute) == 1
    now = 115.0
    assert memo.get("k", compute) == 2
    assert calls == 2


def test_exception_not_cached_and_propagates_to_waiters() -> None:
    memo = SingleFlightMemo(15.0)
    entered = threading.Event()
    release = threading.Event()
    attempts = 0

    def compute() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            entered.set()
            assert release.wait(timeout=2.0)
            raise RuntimeError("boom")
        return "ok"

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(memo.get, "k", compute)
        assert entered.wait(timeout=2.0)
        second = pool.submit(memo.get, "k", compute)
        release.set()
        for fut in (first, second):
            with pytest.raises(RuntimeError, match="boom"):
                fut.result(timeout=2.0)

    assert attempts == 1
    assert memo.get("k", compute) == "ok"
    assert attempts == 2


def test_clear_all_invalidates_instances() -> None:
    memo = SingleFlightMemo(60.0)
    calls = 0

    def compute() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert memo.get("k", compute) == 1
    clear_all()
    assert memo.get("k", compute) == 2
