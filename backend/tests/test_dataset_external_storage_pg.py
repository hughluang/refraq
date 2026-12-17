"""Phase 2 external URI storage, Arrow IPC buffer, tiered SQL binding, and dual-read tests."""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from backend.channel.dataset_registry import (
    DatasetColumnSpec,
    DatasetRegistry,
    SqlDatasetStore,
    get_dataset_store,
    reset_dataset_store,
)
from backend.channel.dataset_storage import (
    get_dataset_storage,
    parse_storage_uri,
)
from backend.channel.run_store import ChannelRunRecord, get_run_store
from backend.core.config import reset_settings_cache
from backend.core.time import FixedClock, reset_clock, set_clock
from backend.entity.datasets import (
    create_table_from_query,
    physical_relation,
)
from backend.entity.entity_db import get_entity_engine, reset_entity_engine
from backend.entity.statements import execute_entity_statement
from backend.jobs.store import (
    claim_for_execution,
    create_queued_job,
    mark_succeeded,
)
from backend.tests.entity_pg import bootstrapped_entity_database

_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)
_INTEGRATION_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
)

pytestmark = pytest.mark.integration


def _postgres_available() -> bool:
    try:
        engine = create_engine(_MAINTENANCE_DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


def _reset_test_database() -> None:
    admin_engine = create_engine(_MAINTENANCE_DATABASE_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = 'refraq_test' AND pid <> pg_backend_pid()
                    """
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS refraq_test"))
            conn.execute(text("CREATE DATABASE refraq_test"))
    finally:
        admin_engine.dispose()


@pytest.fixture
def external_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if not _postgres_available():
        pytest.skip("PostgreSQL integration database is not available")
    _reset_test_database()
    storage_dir = tmp_path / "datasets"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
    monkeypatch.setenv("DATABASE_URL", _INTEGRATION_DATABASE_URL)
    monkeypatch.setenv("CHANNEL_DATASET_STORAGE_URI", storage_dir.as_uri())
    reset_settings_cache()
    reset_dataset_store()

    from backend.core.db import reset_db_singletons
    from backend.core.entry import migrate_with_advisory_lock
    from backend.worker.parameters import assemble_system_parameters

    reset_db_singletons()
    migrate_with_advisory_lock(_INTEGRATION_DATABASE_URL)
    assemble_system_parameters()
    with bootstrapped_entity_database(_MAINTENANCE_DATABASE_URL, "ext_storage") as db:
        monkeypatch.setenv("ENTITY_DATABASE_URL", db.owner_url)
        monkeypatch.setenv("ENTITY_READER_DATABASE_URL", db.reader_url)
        monkeypatch.setenv("ENTITY_SIGNER_DATABASE_URL", db.signer_url)
        reset_settings_cache()
        reset_entity_engine()
        reset_dataset_store()
        try:
            yield storage_dir
        finally:
            reset_dataset_store()
            reset_entity_engine()
            reset_settings_cache()
            reset_clock()


def test_all_normalized_types_round_trip_parquet_and_arrow_ipc(
    external_env: Path,
) -> None:
    storage = get_dataset_storage()
    columns = [
        DatasetColumnSpec("c_int", "integer"),
        DatasetColumnSpec("c_num", "number"),
        DatasetColumnSpec("c_dec", "decimal"),
        DatasetColumnSpec("c_bool", "boolean"),
        DatasetColumnSpec("c_str", "string"),
        DatasetColumnSpec("c_date", "date"),
        DatasetColumnSpec("c_ts", "timestamp", temporal_kind="timestamp_with_time_zone", precision=6),
        DatasetColumnSpec("c_ts_naive", "timestamp", temporal_kind="local_datetime", precision=3),
        DatasetColumnSpec("c_time", "time", temporal_kind="time_with_offset", precision=6),
        DatasetColumnSpec("c_interval", "interval"),
        DatasetColumnSpec("c_bin", "binary"),
        DatasetColumnSpec("c_json", "json"),
    ]
    rows = [
        (
            42,
            3.25,
            Decimal("12345.6789"),
            True,
            "hello",
            date(2026, 4, 5),
            datetime(2026, 4, 5, 10, 20, 30, 123456, tzinfo=timezone.utc),
            datetime(2026, 4, 5, 10, 20, 30, 123000),
            time(14, 15, 16, 654321, tzinfo=timezone.utc),
            timedelta(days=2, seconds=3600, microseconds=500),
            b"\x00\x01\xfe\xff",
            {"nested": [1, "two", None], "ok": True},
        ),
        (None, None, None, None, None, None, None, None, None, None, None, None),
    ]

    pq_uri = storage.parquet_uri(
        dataset_id="d_types_pq",
        root_job_id="job_types",
        created_at=datetime(2026, 4, 5, tzinfo=timezone.utc),
    )
    pq_rows, pq_bytes = storage.write_chunks(pq_uri, columns=columns, chunks=[rows])
    assert pq_rows == 2
    assert pq_bytes > 0

    cols_meta = [
        {
            "name": c.name,
            "normalized_type": c.normalized_type,
            "temporal_kind": c.temporal_kind,
            "precision": c.precision,
        }
        for c in columns
    ]
    pq_pages = storage.read_page(pq_uri, columns=cols_meta, after_ord=0, limit=10)
    assert len(pq_pages) == 2
    first = pq_pages[0]
    assert first["_ord"] == 1
    assert first["c_int"] == 42
    assert first["c_num"] == 3.25
    assert first["c_dec"] == Decimal("12345.6789")
    assert first["c_bool"] is True
    assert first["c_str"] == "hello"
    assert first["c_date"] == date(2026, 4, 5)
    assert first["c_ts"] == datetime(2026, 4, 5, 10, 20, 30, 123456, tzinfo=timezone.utc)
    assert first["c_ts_naive"] == datetime(2026, 4, 5, 10, 20, 30, 123000)
    assert first["c_time"] == time(14, 15, 16, 654321, tzinfo=timezone.utc)
    assert first["c_interval"] == timedelta(days=2, seconds=3600, microseconds=500)
    assert first["c_bin"] == b"\x00\x01\xfe\xff"
    assert first["c_json"] == {"nested": [1, "two", None], "ok": True}
    second = pq_pages[1]
    assert second["_ord"] == 2
    assert all(second[col.name] is None for col in columns)

    ipc_uri = storage.buffer_uri(
        dataset_id="d_types_ipc",
        root_job_id="job_types",
        created_at=datetime(2026, 4, 5, tzinfo=timezone.utc),
    )
    ipc_rows, ipc_bytes = storage.append_chunks(
        ipc_uri, columns=columns, chunks=[rows[:1], rows[1:]], start_ord=1
    )
    assert ipc_rows == 2
    assert ipc_bytes > 0
    ipc_pages = storage.read_page(ipc_uri, columns=cols_meta, after_ord=0, limit=10)
    assert ipc_pages == pq_pages


def test_dataset_buffer_500_appends_single_file_paging_and_compaction(
    external_env: Path,
) -> None:
    set_clock(FixedClock(datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc)))
    registry = DatasetRegistry(SqlDatasetStore())
    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "ch_buf"},
        summary="buffer_500",
    )
    claim_for_execution(job.id, claimed_by="worker-1")
    from backend.channel.models import ChannelRow
    from backend.core.db import session_scope

    with session_scope() as session:
        session.add(
            ChannelRow(
                id="ch_buf",
                name="Buffer Channel",
                active=True,
                draft_graph={},
                draft_revision=1,
                draft_updated_at=datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc),
                updated_at=datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc),
            )
        )
    get_run_store().insert_run(
        ChannelRunRecord(
            job_id=job.id,
            channel_id="ch_buf",
            target="published",
            version=1,
            draft_revision=None,
            graph=None,
            trigger_node_id="trig",
            ignore_checkpoints=False,
            outcome=None,
            failed_node_id=None,
            skipped_node_ids=[],
            created_at=datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc),
            root_job_id=job.id,
        )
    )
    cols = [DatasetColumnSpec("idx", "integer"), DatasetColumnSpec("label", "string")]

    buf = None
    for i in range(500):
        buf = registry.append_buffer_chunks(
            job_id=job.id,
            buffer_name="loop_buf",
            node_id="buf_node",
            seq=1,
            columns=cols,
            chunks=[[(i, f"item-{i}")]],
        )
    assert buf is not None
    assert buf.row_count == 500
    assert buf.storage_kind == "arrow_ipc"
    assert buf.storage_uri is not None

    ipc_path = Path(parse_storage_uri(buf.storage_uri)[1])
    assert ipc_path.exists()
    files_in_run_dir = list(ipc_path.parent.iterdir())
    assert files_in_run_dir == [ipc_path]

    # Keyset paging across the single .arrows file
    page1 = DatasetRegistry(get_dataset_store()).read_page(buf, after_ord=0, limit=200)
    page2 = DatasetRegistry(get_dataset_store()).read_page(buf, after_ord=200, limit=200)
    page3 = DatasetRegistry(get_dataset_store()).read_page(buf, after_ord=400, limit=200)
    all_rows = page1 + page2 + page3
    assert len(all_rows) == 500
    assert [row["_ord"] for row in all_rows] == list(range(1, 501))
    assert [row["idx"] for row in all_rows] == list(range(500))

    # Sealing the terminal job compacts .arrows -> .parquet
    mark_succeeded(job.id, result={"schema": "channel_run.v1"})
    DatasetRegistry(get_dataset_store()).seal_expiry(job.id)

    sealed = SqlDatasetStore().get(buf.id)
    assert sealed is not None
    assert sealed.storage_kind == "parquet"
    assert sealed.storage_uri is not None and sealed.storage_uri.endswith(".parquet")
    assert sealed.expires_at is not None
    assert not ipc_path.exists()
    pq_path = Path(parse_storage_uri(sealed.storage_uri)[1])
    assert pq_path.exists()
    assert list(pq_path.parent.iterdir()) == [pq_path]

    sealed_rows = DatasetRegistry(get_dataset_store()).read_page(sealed, after_ord=0, limit=500)
    assert sealed_rows == all_rows


def test_dataset_bindings_tiered_unnest_vs_temp_table_on_commit_drop(
    external_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.channel.dataset_bindings import bind_entity_query

    registry = DatasetRegistry(SqlDatasetStore())
    cols = [DatasetColumnSpec("code", "string"), DatasetColumnSpec("qty", "integer")]
    small = registry.create_from_chunks(
        job_id="job_bind",
        node_id="n1",
        seq=1,
        columns=cols,
        chunks=[[("A", 10), ("B", 20), ("C", 30)]],
    )

    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS entity_data.t_bind_items (
                code text NOT NULL,
                price integer NOT NULL
            )
            """
        )
        conn.exec_driver_sql("TRUNCATE entity_data.t_bind_items")
        conn.exec_driver_sql(
            "INSERT INTO entity_data.t_bind_items (code, price) VALUES ('A', 5), ('C', 7)"
        )

    sql = """
        SELECT d.code, d.qty, e.price, (d.qty * e.price) AS total
        FROM items AS d
        JOIN t_bind_items AS e ON e.code = d.code
        WHERE %s::text IS NOT NULL
        ORDER BY d._ord
    """
    resolved = {"items": small}
    user_params = ["keep"]

    small_bound = bind_entity_query(sql, resolved, user_params=user_params)
    assert small_bound.prepare is None
    assert "UNNEST(" in small_bound.sql.upper()
    assert small_bound.params is not None
    assert small_bound.params[0] == [1, 2, 3]
    assert small_bound.params[1] == ["A", "B", "C"]
    assert small_bound.params[2] == [10, 20, 30]
    assert small_bound.params[3:] == ("keep",)
    out_small = execute_entity_statement(
        small_bound.sql, timeout_sec=30, max_rows=100, params=small_bound.params
    )
    assert out_small.rows == [
        {"code": "A", "qty": 10, "price": 5, "total": 50},
        {"code": "C", "qty": 30, "price": 7, "total": 210},
    ]

    monkeypatch.setattr("backend.channel.dataset_bindings.SMALL_BINDING_MAX_ROWS", 1)
    large_bound = bind_entity_query(sql, resolved, user_params=user_params)
    assert large_bound.prepare is not None
    assert "UNNEST(" not in large_bound.sql.upper()
    out_large = execute_entity_statement(
        large_bound.sql,
        timeout_sec=30,
        max_rows=100,
        params=large_bound.params,
        prepare=large_bound.prepare,
    )
    assert out_large.rows == [
        {"code": "A", "qty": 10, "price": 5, "total": 50},
        {"code": "C", "qty": 30, "price": 7, "total": 210},
    ]

    with get_entity_engine().connect() as conn:
        leftover = conn.execute(
            text(
                """
                SELECT count(*) FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname IN ('channel_dataset', 'pg_temp')
                  AND (c.relname LIKE 'ds_%' OR c.relname LIKE 'ds_bind_%')
                """
            )
        ).scalar_one()
    assert leftover == 0


def test_string_json_cells_bind_into_jsonb(
    external_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.channel.dataset_bindings import bind_entity_query

    registry = DatasetRegistry(SqlDatasetStore())
    record = registry.create_from_chunks(
        job_id="job_json_bind",
        node_id="n1",
        seq=1,
        columns=[DatasetColumnSpec("business_key", "json")],
        chunks=[
            [
                ("PO2610280084",),
                ("UT2012110234\x1f10",),
                ("123456",),
                ("null",),
                (123456,),
                (None,),
            ]
        ],
    )
    sql = "SELECT business_key FROM keys ORDER BY _ord"
    expected = [
        {"business_key": "PO2610280084"},
        {"business_key": "UT2012110234\x1f10"},
        {"business_key": "123456"},
        {"business_key": "null"},
        {"business_key": 123456},
        {"business_key": None},
    ]

    small = bind_entity_query(sql, {"keys": record})
    assert small.prepare is None
    out_small = execute_entity_statement(
        small.sql, timeout_sec=30, max_rows=20, params=small.params
    )
    assert out_small.rows == expected

    monkeypatch.setattr("backend.channel.dataset_bindings.SMALL_BINDING_MAX_ROWS", 1)
    large = bind_entity_query(sql, {"keys": record})
    assert large.prepare is not None
    out_large = execute_entity_statement(
        large.sql,
        timeout_sec=30,
        max_rows=20,
        params=large.params,
        prepare=large.prepare,
    )
    assert out_large.rows == expected


def test_dual_read_and_purge_legacy_pg_unlogged_and_external_parquet(
    external_env: Path,
) -> None:
    now = datetime(2026, 4, 5, 12, 0, tzinfo=timezone.utc)
    set_clock(FixedClock(now))
    store = SqlDatasetStore()
    registry = DatasetRegistry(store)

    # 1) New Parquet dataset
    pq_rec = registry.create_from_chunks(
        job_id="job_dual_pq",
        node_id="n1",
        seq=1,
        columns=[DatasetColumnSpec("v", "integer")],
        chunks=[[(100,), (200,)]],
    )
    assert pq_rec.storage_kind == "parquet"

    # 2) Simulated legacy pg_unlogged dataset in the same store
    legacy_id = "dlegacydual0001"
    legacy_rel = physical_relation(legacy_id)
    cols = [DatasetColumnSpec("v", "integer")]
    create_table_from_query(legacy_rel, "SELECT 300 AS v UNION ALL SELECT 400 AS v")
    from backend.channel.dataset_registry import DatasetRecord

    legacy_rec = DatasetRecord(
        id=legacy_id,
        job_id="job_dual_legacy",
        root_job_id="job_dual_legacy",
        node_id="n1",
        seq=1,
        relation=legacy_rel,
        storage_kind="pg_unlogged",
        storage_uri=None,
        columns=[{"name": c.name, "normalized_type": c.normalized_type, "type": "integer"} for c in cols],
        row_count=2,
        size_bytes=8192,
        status="ready",
        created_at=now - timedelta(days=2),
        expires_at=now - timedelta(hours=1),
    )
    store.save(legacy_rec)

    # Both are readable through unified helpers
    assert [r["v"] for r in DatasetRegistry(get_dataset_store()).read_page(pq_rec, after_ord=0, limit=10)] == [100, 200]
    assert [r["v"] for r in DatasetRegistry(get_dataset_store()).read_page(legacy_rec, after_ord=0, limit=10)] == [300, 400]
    assert [list(c) for c in DatasetRegistry(get_dataset_store()).iter_chunks(pq_rec, chunk_size=100)] == [
        [(1, {"v": 100}), (2, {"v": 200})]
    ]
    assert [list(c) for c in DatasetRegistry(get_dataset_store()).iter_chunks(legacy_rec, chunk_size=100)] == [
        [(1, {"v": 300}), (2, {"v": 400})]
    ]

    # Mark Parquet record expired too, then purge both
    pq_rec.expires_at = now - timedelta(minutes=5)
    store.save(pq_rec)

    DatasetRegistry(get_dataset_store()).drop_expired(now)

    assert store.get(pq_rec.id).status == "dropped"
    assert store.get(legacy_rec.id).status == "dropped"
    assert pq_rec.storage_uri is not None
    assert not Path(parse_storage_uri(pq_rec.storage_uri)[1]).exists()
    with get_entity_engine().connect() as conn:
        exists = conn.execute(
            text("SELECT to_regclass(:rel)"), {"rel": legacy_rel}
        ).scalar_one()
    assert exists is None


class _NamedCursor:
    """Proxy a named server cursor without assigning its read-only methods."""

    def __init__(self, inner: object, *, on_close: object, execute: object | None = None) -> None:
        self._inner = inner
        self._on_close = on_close
        self._execute = execute

    def close(self, *args: object, **kwargs: object) -> object:
        self._on_close()
        return self._inner.close(*args, **kwargs)  # type: ignore[attr-defined]

    def execute(self, *args: object, **kwargs: object) -> object:
        if self._execute is not None:
            return self._execute(*args, **kwargs)  # type: ignore[operator]
        return self._inner.execute(*args, **kwargs)  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def _patch_named_cursors(engine: object, seen: dict[str, object], *, fail_execute: bool = False):
    real_connect = engine.connect  # type: ignore[attr-defined]

    def connect() -> object:
        conn = real_connect()
        raw = conn.connection.driver_connection
        real_cursor = raw.cursor

        def cursor(*args: object, **kwargs: object) -> object:
            name = kwargs.get("name")
            inner = real_cursor(*args, **kwargs)
            if not name:
                return inner
            seen["name"] = name

            def on_close() -> None:
                seen["closed"] = True

            def fail(*_args: object, **_kwargs: object) -> None:
                raise RuntimeError("cursor failed")

            return _NamedCursor(inner, on_close=on_close, execute=fail if fail_execute else None)

        raw.cursor = cursor
        return conn

    engine.connect = connect  # type: ignore[method-assign]
    return real_connect


def test_stream_query_rows_names_the_server_cursor_and_closes_it(external_env: Path) -> None:
    from backend.entity.datasets import stream_query_rows

    engine = get_entity_engine()
    seen: dict[str, object] = {"name": None, "closed": False}
    real_connect = _patch_named_cursors(engine, seen)
    try:
        _columns, chunks, close = stream_query_rows(
            "SELECT g AS n FROM generate_series(1, 5) AS g",
            chunk_size=2,
        )
        first = next(chunks)
        assert [row[0] for row in first] == [1, 2]
        assert str(seen["name"]).startswith("refraq_ds_")
        close()
        assert seen["closed"] is True
    finally:
        engine.connect = real_connect  # type: ignore[method-assign]


def test_stream_query_rows_closes_the_cursor_when_execute_fails(external_env: Path) -> None:
    from backend.entity.datasets import stream_query_rows

    engine = get_entity_engine()
    seen: dict[str, object] = {"closed": False}
    real_connect = _patch_named_cursors(engine, seen, fail_execute=True)
    try:
        with pytest.raises(RuntimeError, match="cursor failed"):
            stream_query_rows("SELECT 1")
        assert seen["closed"] is True
    finally:
        engine.connect = real_connect  # type: ignore[method-assign]


def test_query_measurement_tracks_overlapping_cursors_and_retention(external_env: Path) -> None:
    from backend.channel.query_stats import QueryTotals
    from backend.channel.service import create_channel
    from backend.channel.stats_store import RunFact, get_stats_store
    from backend.core.time import utc_now
    from backend.entity.datasets import QueryMeasurement, stream_query_rows

    with get_entity_engine().connect() as conn:
        tracked = conn.scalar(text("SELECT to_regclass('acl.dataset_fetch_stats') IS NOT NULL"))
        assert not conn.scalar(text("SELECT has_schema_privilege(current_user,'public','USAGE')"))

    spilled = QueryMeasurement()
    small = QueryMeasurement()
    _, large_rows, large_close = stream_query_rows(
        "SELECT i FROM generate_series(1,30000) i ORDER BY md5(i::text)",
        prepare=lambda c: c.exec_driver_sql("SET LOCAL work_mem='64kB'"),
        measurement=spilled,
    )
    try:
        assert len(next(large_rows)) == 10000
        _, small_rows, small_close = stream_query_rows("SELECT 1 AS n", measurement=small)
        try:
            assert list(small_rows) == [[(1,)]]
        finally:
            small_close()
        assert sum(map(len, large_rows)) == 20000
    finally:
        large_close()
    assert spilled.rows == 30000 and spilled.fetches == 4
    assert small.rows == 1 and small.fetches == 2
    if tracked:
        assert spilled.temp_written_bytes and spilled.temp_written_bytes > 0
        assert small.temp_written_bytes == 0
    else:
        assert small.temp_written_bytes is spilled.temp_written_bytes is None

    channel = create_channel(name="Spill", description=None, actor_user_id="test", actor_token_id=None)
    now = utc_now()
    store = get_stats_store()
    totals = QueryTotals(2, 6100, 6000, 1, 30001, 1, 8192, 40960)
    fact = RunFact(
        job_id="job_spill", channel_id=channel.id, finished_at=now, version=2,
        trigger_kind="schedule", status="succeeded", outcome="completed", duration_ms=6200,
        error_code=None, failed_node_id=None, rows_inserted=0, rows_updated=0,
        rows_deleted=0, rows_unchanged=0,
    )
    queries = {"nd_resolve": totals, "other": totals}
    assert store.add_fact(fact, queries=queries)
    assert not store.add_fact(fact, queries=queries)
    assert store.list_facts(since=now, channel_ids=frozenset({channel.id})) == (fact,)
    assert store.query_summaries(frozenset({channel.id}), now)[channel.id] == QueryTotals(
        4, 12200, 6000, 2, 60002, 2, 16384, 81920
    )
    assert {row.node_id for row in store.query_facts(channel.id, now)} == {"nd_resolve", "other"}
    store.purge(facts_before=now + timedelta(hours=1), hourly_before=now)
    assert not store.query_facts(channel.id, now)
