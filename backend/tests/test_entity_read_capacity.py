"""Entity read deadline, caller share, lanes, totals, indexes, and retention."""

from __future__ import annotations

import threading
from datetime import timedelta

from backend.core.errors import PlatformTimeout, ReaderShareExceeded
from backend.core.runtime import derive_read_layout
from backend.core.time import utc_now
from backend.entity.data.deadline import (
    begin_request_deadline,
    end_request_deadline,
    remaining_ms,
)
from backend.entity.data.observe import shape_filter
from backend.entity.data.paging import resolve_offset_query
from backend.entity.ddl import index_statements
from backend.entity.lifecycle import PUBLISHED, PUBLISHING
from backend.core.read_gate import ReaderGate
from backend.entity.records import AttributeRecord, EntityVersionRecord, attribute_from_dict
from backend.entity.retention import versions_past_retention


def test_deadline_expires() -> None:
    token = begin_request_deadline(60_000)
    try:
        assert remaining_ms() >= 1
    finally:
        end_request_deadline(token)
    try:
        remaining_ms()
    except PlatformTimeout:
        return
    raise AssertionError("an inactive deadline must refuse")


def test_share_rejects_the_third_hold() -> None:
    gate = ReaderGate()
    gate.share_limit = lambda: 2  # type: ignore[method-assign]
    release = threading.Event()
    ready = threading.Event()
    entered = 0
    entered_lock = threading.Lock()
    errors: list[BaseException] = []

    def occupy() -> None:
        nonlocal entered
        with gate.hold("user-a"):
            with entered_lock:
                entered += 1
                if entered == 2:
                    ready.set()
            release.wait(timeout=2)

    threads = [threading.Thread(target=occupy) for _ in range(2)]
    for thread in threads:
        thread.start()
    assert ready.wait(timeout=2)
    try:
        with gate.hold("user-a"):
            raise AssertionError("third hold should fail")
    except ReaderShareExceeded as exc:
        errors.append(exc)
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=2)
    assert errors


def test_include_total_is_ignored() -> None:
    limit, offset, mode = resolve_offset_query(
        {"include_total": True, "total_mode": "exact"}, maximum=200
    )
    assert (limit, offset, mode) == (50, 0, "exact")
    _limit, _offset, default = resolve_offset_query({"include_total": False}, maximum=200)
    assert default == "none"
    _limit, _offset, absent = resolve_offset_query({"total_mode": None}, maximum=200)
    assert absent == "none"


def test_indexed_true_becomes_exact() -> None:
    attr = attribute_from_dict(
        {"name": "sku", "type": "string", "indexed": True, "config": {"max_length": 32}}
    )
    assert attr.access_patterns == ("exact",)


def test_prefix_index_uses_c_collation() -> None:
    attr = AttributeRecord(
        name="code",
        type="string",
        unique=True,
        business_key=True,
        max_length=32,
    )
    sql = "\n".join(index_statements("entity_data", "orders", attr))
    assert 'COLLATE "C"' in sql
    assert "CREATE INDEX" in sql


def test_contains_index_names_the_entity_data_opclass() -> None:
    attr = AttributeRecord(
        name="title",
        type="string",
        max_length=64,
        access_patterns=("contains",),
    )
    sql = "\n".join(index_statements("entity_data", "orders", attr))
    assert 'USING gin ("title" "entity_data".gin_trgm_ops)' in sql


def test_retention_keeps_serving_and_publishing() -> None:
    now = utc_now()
    old = now - timedelta(days=30)

    def version(version_id: str, number: int, status: str, updated) -> EntityVersionRecord:
        return EntityVersionRecord(
            id=version_id,
            entity_id="ent",
            version=number,
            attributes=[],
            materialized_attributes=[],
            publish_status=status,
            latest_reconcile_job_id=None,
            created_at=old,
            updated_at=updated,
        )

    versions = [
        version("serving", 3, PUBLISHED, old),
        version("previous", 2, PUBLISHED, old),
        version("older", 1, PUBLISHED, old),
        version("building", 4, PUBLISHING, old),
    ]
    dropped = versions_past_retention(versions, keep_count=1, keep_days=7, now=now)
    assert [item.id for item in dropped] == ["older"]


def test_query_shape_drops_values() -> None:
    shaped = shape_filter(
        {"all": [{"field": "dan_hao", "op": "eq", "value": "UT2026060527"}]}
    )
    assert shaped == {"all": [{"field": "dan_hao", "op": "eq"}]}


def test_layout_fits_the_active_query_budget() -> None:
    workers, fast = derive_read_layout(
        target_rps=50,
        target_p95_ms=1000,
        active_query_budget=24,
        threads_per_process=8,
        slow_per_process=1,
    )
    assert workers * (fast + 1) <= 24
    assert workers >= 1
    assert fast >= 1
