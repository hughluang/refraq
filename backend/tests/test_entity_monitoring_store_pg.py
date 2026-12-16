"""Compare Entity Monitoring Store reads against PostgreSQL in temporary tables."""

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from backend.entity.access.models import EntityAccessHourlyRow, EntityAccessLogRow
from backend.entity.access.records import (
    AccessLogRecord,
    MonitoringFleetFacts,
    MonitoringMcpFacts,
)
from backend.entity.access.store import MemoryAccessStore, SqlAccessStore

pytestmark = pytest.mark.integration

_SINCE = datetime(2026, 12, 1, 11, 30, tzinfo=timezone.utc)
_QUERY = AccessLogRecord(
    id="boundary",
    created_at=_SINCE,
    user_id="reader",
    pat_id=None,
    request_id=None,
    entity_id="orders",
    verb="query",
    effective_grant_ids=[],
    narrowing=None,
    view_name=None,
    policy_revision=1,
    row_count=1,
    outcome_code="ok",
    preview_subject_user_id=None,
    duration_ms=10,
)


@pytest.fixture
def postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[SqlAccessStore, list[str]]]:
    url = os.getenv(
        "REFRAQ_INTEGRATION_DATABASE_URL",
        "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
    )
    engine = create_engine(url, poolclass=NullPool)
    try:
        connection = engine.connect()
    except OperationalError:
        if "REFRAQ_INTEGRATION_DATABASE_URL" in os.environ:
            raise
        pytest.skip("Integration PostgreSQL is unavailable")
    with connection:
        connection.exec_driver_sql("SET LOCAL search_path TO pg_temp")
        EntityAccessLogRow.__table__.create(connection)
        EntityAccessHourlyRow.__table__.create(connection)
        factory = sessionmaker(bind=connection)
        monkeypatch.setattr("backend.entity.access.store.session_scope", factory.begin)
        statements: list[str] = []

        @event.listens_for(connection, "before_cursor_execute")
        def record_sql(_conn, _cursor, statement, *_args):
            statements.append(statement)

        yield SqlAccessStore(), statements


def test_monitoring_aggregates_and_sql_budgets(postgres) -> None:
    sql, statements = postgres
    memory = MemoryAccessStore()
    ids = ["orders", "customers", "empty", "orders", "sparse"]
    next_hour = _SINCE + timedelta(minutes=30)
    digest = replace(
        _QUERY, verb="sql", sql_sha256="same", statement_summary="select 1"
    )
    rows = [
        _QUERY,
        replace(_QUERY, id="another_hour", created_at=next_hour),
        replace(_QUERY, id="outside", created_at=_SINCE - timedelta(microseconds=1)),
        replace(
            _QUERY, id="failed", verb="update", outcome_code="error", duration_ms=None
        ),
        replace(_QUERY, id="hidden", entity_id="hidden", verb="create"),
        replace(digest, id="sql_1", duration_ms=20),
        replace(digest, id="sql_2", duration_ms=21, outcome_code="ENTITY_SQL_FAILED"),
        replace(
            digest, id="sql_3", entity_id="customers", duration_ms=None, pat_id="pat"
        ),
        replace(digest, id="sql_4", sql_sha256=None, duration_ms=None),
        *(replace(_QUERY, id=f"read_{i}") for i in range(16)),
        replace(
            _QUERY,
            id="batch",
            entity_id="sparse",
            verb="create-many",
            duration_ms=100,
            row_count=9,
        ),
    ]
    for store in (sql, memory):
        with store.transaction():
            for row in rows:
                store.append_log(replace(row))

    statements.clear()
    fleet = sql.fleet_monitoring_facts(ids, since=_SINCE)
    assert len(statements) == 4
    assert fleet == memory.fleet_monitoring_facts(ids, since=_SINCE)
    assert sum(row.count for row in fleet.counts) == 24
    # The fleet's 20th of 21 timings differs from the 19th of 20 for orders.
    assert fleet.p95_overall_ms == 21
    assert fleet.p95_by_entity_ms == {"orders": 20, "sparse": 100}
    assert fleet.last_write_ok_by_entity == {"sparse": _SINCE}
    assert next(row.row_sum for row in fleet.counts if row.verb == "create-many") == 9
    assert (
        sql.fleet_monitoring_facts([], since=_SINCE)
        == memory.fleet_monitoring_facts([], since=_SINCE)
        == MonitoringFleetFacts((), None, {}, {}, ())
    )
    assert (
        sql.mcp_monitoring_facts([], since=_SINCE)
        == memory.mcp_monitoring_facts([], since=_SINCE)
        == MonitoringMcpFacts((), ())
    )

    statements.clear()
    detail = sql.entity_monitoring_facts("orders", since=_SINCE)
    assert len(statements) == 4
    assert detail == memory.entity_monitoring_facts("orders", since=_SINCE)
    assert detail.p95_ms == 20
    assert len(detail.hourly) == 2
    assert sum(bucket.errors for bucket in detail.hourly) == 2
    assert (
        sum(bucket.calls for bucket in detail.hourly if bucket.hour == next_hour) == 1
    )
    assert sql.entity_monitoring_facts(
        "empty", since=_SINCE
    ) == memory.entity_monitoring_facts("empty", since=_SINCE)

    statements.clear()
    mcp = sql.mcp_monitoring_facts(ids, since=_SINCE)
    assert len(statements) == 2
    assert mcp == memory.mcp_monitoring_facts(ids, since=_SINCE)
    assert [(e.entity_id, e.calls, e.errors) for e in mcp.entities] == [
        ("orders", 3, 1),
        ("customers", 1, 0),
    ]
    assert mcp.sql_digests[0].avg_duration_ms == 20


def test_latest_write_uses_retained_time_order_and_channel_matches(postgres) -> None:
    sql, _ = postgres
    written = _SINCE - timedelta(hours=5)
    match = replace(
        _QUERY,
        id="match",
        created_at=written,
        verb="channel-write",
        row_count=0,
        unchanged_rows=7,
    )
    for store in (sql, MemoryAccessStore()):
        store.append_log(replace(match))
        store.append_log(
            replace(_QUERY, id="failed", verb="delete", outcome_code="error")
        )
        store.append_log(
            replace(match, id="no_change", created_at=_SINCE, verb="update")
        )
        store.append_log(
            replace(match, id="empty", created_at=_SINCE, unchanged_rows=0)
        )
        store.append_log(
            replace(
                _QUERY,
                id="late",
                verb="create",
                created_at=written - timedelta(hours=1),
            )
        )
        detail = store.entity_monitoring_facts("orders", since=_SINCE)
        assert detail.last_write_at == written
        assert sum(c.count for c in detail.counts) == 3
        assert store.delete_logs_before(_SINCE) == 2
        fleet = store.fleet_monitoring_facts(["orders"], since=_SINCE)
        assert fleet.last_write_ok_by_entity == {}
        retained = store.entity_monitoring_facts("orders", since=_SINCE)
        assert retained == replace(detail, last_write_at=None)


def test_advice_samples_count_queries_without_a_shape_toward_limit(postgres) -> None:
    sql, statements = postgres
    for store in (sql, MemoryAccessStore()):
        with store.transaction():
            for i in range(501):
                shape = {"index": i} if i != 500 else None
                store.append_log(replace(_QUERY, id=f"{i:03}", query_shape=shape))
            store.append_log(replace(_QUERY, id="other_verb", verb="sql"))
        statements.clear()
        samples = store.recent_query_samples("orders")
        if store is sql:
            assert len(statements) == 1
        assert len(samples) == 500
        assert samples[:2] == [None, {"index": 499}]
        assert samples[-1] == {"index": 1}
