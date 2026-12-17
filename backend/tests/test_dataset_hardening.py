"""Registry, binding, and compaction invariants that do not need PostgreSQL."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import pytest

# dataset_bindings imports node_support while the node package is still loading.
from backend.channel import nodes as _channel_nodes  # noqa: F401
from backend.channel.dataset_bindings import bind_entity_query, validate_dataset_bindings
from backend.channel.dataset_registry import (
    DatasetColumnSpec,
    DatasetRecord,
    DatasetRegistry,
    MemoryDatasetStore,
    reset_dataset_store,
)
from backend.channel.dataset_storage.local import LocalFileDatasetStorage
from backend.channel.dataset_storage.types import encode_json_cell
from backend.entity.history.incremental import IncrementalEvent, format_dataset_rows
from backend.entity.history.project import HistorySide
from backend.entity.statements import execute_entity_statement

_COLUMNS = [{"name": "n", "normalized_type": "integer", "type": "integer"}]
_WHEN = datetime(2026, 4, 5, tzinfo=timezone.utc)


def _record(**overrides: object) -> DatasetRecord:
    values: dict[str, object] = {
        "id": "ds_bind",
        "job_id": "job_bind",
        "node_id": "n1",
        "seq": 1,
        "relation": None,
        "columns": list(_COLUMNS),
        "row_count": 1,
        "size_bytes": 16,
        "status": "ready",
        "created_at": _WHEN,
        "storage_kind": "parquet",
        "storage_uri": "file:///tmp/ds_bind.parquet",
    }
    values.update(overrides)
    return DatasetRecord(**values)  # type: ignore[arg-type]


def test_bind_and_validate_reject_autocommit_with_datasets() -> None:
    with pytest.raises(ValueError, match="autocommit"):
        bind_entity_query("SELECT 1 FROM items", {"items": _record()}, autocommit=True)
    with pytest.raises(ValueError, match="autocommit"):
        execute_entity_statement(
            "SELECT 1",
            timeout_sec=1,
            max_rows=1,
            autocommit=True,
            prepare=lambda _conn: None,
        )
    problems = validate_dataset_bindings(
        {
            "autocommit": True,
            "source": {"kind": "entity"},
            "datasets": {"items": "ds_bind"},
        }
    )
    assert any(
        problem.code == "CHANNEL_NODE_CONFIG_INVALID" and "autocommit" in problem.detail
        for problem in problems
    )


def test_small_bind_uses_parameters_for_recursive_dml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    columns = [
        {"name": "note", "normalized_type": "string", "type": "text"},
        {"name": "payload", "normalized_type": "json", "type": "jsonb"},
        {"name": "flag", "normalized_type": "integer", "type": "integer"},
    ]
    record = _record(columns=columns, row_count=2, size_bytes=64)
    page = [
        (1, {"note": "a'b", "payload": {"q": None}, "flag": None}),
        (2, {"note": "ok", "payload": None, "flag": 3}),
    ]
    monkeypatch.setattr(
        "backend.channel.dataset_registry.DatasetRegistry.iter_chunks",
        lambda *_args, **_kwargs: iter([page]),
    )
    sql = """
        WITH RECURSIVE walk AS (
            SELECT note FROM items WHERE note <> %s
            UNION ALL
            SELECT walk.note FROM walk WHERE walk.note <> %s
        )
        DELETE FROM kept WHERE note IN (SELECT note FROM walk)
    """
    bound = bind_entity_query(sql, {"items": record}, user_params=("x", "y"))
    assert bound.prepare is None
    rendered = bound.sql.upper()
    assert "WITH RECURSIVE" in rendered
    assert rendered.startswith("WITH RECURSIVE")
    assert "DELETE" in rendered
    assert "UNNEST(" in rendered
    assert "a'b" not in bound.sql
    assert bound.params is not None
    assert bound.params[0] == [1, 2]
    assert bound.params[1] == ["a'b", "ok"]
    assert bound.params[2] == ['{"q":null}', None]
    assert bound.params[3] == [None, 3]
    assert bound.params[4:] == ("x", "y")
    assert bound.sql.count("%s") == 6


def test_format_dataset_rows_returns_decoded_json_cells() -> None:
    visible = HistorySide(state="visible", values={"sku": "PO2610280084"})
    event = IncrementalEvent(
        sequence=1,
        commit_seq=1,
        operation="insert",
        occurred_at="2026-12-07T22:27:44Z",
        source="user",
        subject=None,
        physical_table="orders",
        version_id="v1",
        version_number=1,
        before=HistorySide(state="absent"),
        after=visible,
        business_key_name="sku",
    )
    rows = format_dataset_rows([event], ("business_key", "before", "after"))
    assert rows == [
        (
            "PO2610280084",
            {"state": "absent"},
            {"state": "visible", "values": {"sku": "PO2610280084"}},
        )
    ]


def test_json_binding_encodes_every_python_value(monkeypatch: pytest.MonkeyPatch) -> None:
    columns = [
        {"name": "business_key", "normalized_type": "json", "type": "jsonb"},
        {"name": "shaped", "normalized_type": "json", "type": "jsonb"},
        {"name": "number", "normalized_type": "json", "type": "jsonb"},
    ]
    record = _record(columns=columns, row_count=2, size_bytes=64)
    page = [
        (1, {"business_key": "PO2610280084", "shaped": "null", "number": "123456"}),
        (2, {"business_key": "UT2012110234\x1f10", "shaped": "true", "number": 123456}),
    ]
    monkeypatch.setattr(
        "backend.channel.dataset_registry.DatasetRegistry.iter_chunks",
        lambda *_args, **_kwargs: iter([page]),
    )
    bound = bind_entity_query("SELECT business_key FROM items", {"items": record})
    assert bound.prepare is None
    assert bound.params is not None
    assert bound.params[1] == [
        '"PO2610280084"',
        encode_json_cell("UT2012110234\x1f10"),
    ]
    assert bound.params[2] == ['"null"', '"true"']
    assert bound.params[3] == ['"123456"', "123456"]
    assert encode_json_cell("UT2012110234\x1f10") == '"UT2012110234\\u001f10"'


class _Copy:
    def __init__(self) -> None:
        self.rows: list[tuple[object, ...]] = []

    def write_row(self, row: tuple[object, ...]) -> None:
        self.rows.append(row)

    def __enter__(self) -> _Copy:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


class _Cursor:
    def __init__(self) -> None:
        self.copied = _Copy()
        self.sql = ""

    def copy(self, sql: str) -> _Copy:
        self.sql = sql
        return self.copied

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


class _Raw:
    def __init__(self) -> None:
        self.cursor_obj = _Cursor()

    def cursor(self) -> _Cursor:
        return self.cursor_obj


class _Conn:
    def __init__(self) -> None:
        self.raw = _Raw()
        self.connection = SimpleNamespace(driver_connection=self.raw)
        self.statements: list[str] = []

    def exec_driver_sql(self, sql: str) -> None:
        self.statements.append(sql)


def test_large_json_binding_encodes_copy_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    columns = [
        {"name": "business_key", "normalized_type": "json", "type": "jsonb"},
        {"name": "shaped", "normalized_type": "json", "type": "jsonb"},
    ]
    record = _record(columns=columns, row_count=2, size_bytes=64)
    page = [
        (1, {"business_key": "PO2610280084", "shaped": None}),
        (2, {"business_key": "123456", "shaped": {"a": 1}}),
    ]
    monkeypatch.setattr(
        "backend.channel.dataset_registry.DatasetRegistry.iter_chunks",
        lambda *_args, **_kwargs: iter([page]),
    )
    monkeypatch.setattr("backend.channel.dataset_bindings.SMALL_BINDING_MAX_ROWS", 1)
    bound = bind_entity_query("SELECT business_key FROM items", {"items": record})
    assert bound.prepare is not None
    conn = _Conn()
    bound.prepare(conn)
    assert "jsonb" in conn.statements[0]
    assert conn.raw.cursor_obj.copied.rows == [
        (1, '"PO2610280084"', None),
        (2, '"123456"', '{"a":1}'),
    ]


def test_append_buffer_dataset_does_not_retype_json_strings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "backend.channel.dataset_registry.channel_dataset_max_total_gb", lambda: 100
    )
    monkeypatch.setattr(
        "backend.channel.dataset_registry.channel_dataset_max_active_count", lambda: 5000
    )
    reset_dataset_store()
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    registry = DatasetRegistry(MemoryDatasetStore(), storage)
    try:
        source = registry.create_from_chunks(
            job_id="job_json",
            node_id="n1",
            seq=1,
            columns=[DatasetColumnSpec("business_key", "json")],
            chunks=[[("PO2610280084",), ("123456",), ("null",), (123456,), (None,)]],
        )
        registry.append_buffer_dataset(
            job_id="job_json",
            buffer_name="buf",
            node_id="buf",
            seq=1,
            source_id=source.id,
        )
        second = registry.append_buffer_dataset(
            job_id="job_json",
            buffer_name="buf",
            node_id="buf",
            seq=2,
            source_id=source.id,
        )
        rows = registry.read_page(second, after_ord=0, limit=20)
    finally:
        reset_dataset_store()
    keys = [row["business_key"] for row in rows]
    assert keys == [
        "PO2610280084",
        "123456",
        "null",
        123456,
        None,
        "PO2610280084",
        "123456",
        "null",
        123456,
        None,
    ]
    assert all(isinstance(item, str) for item in keys[:3])
    assert isinstance(keys[3], int)


def test_compact_keeps_the_buffer_when_registry_save_fails(tmp_path: Path) -> None:
    import backend.channel.dataset_registry as registry

    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    uri = storage.buffer_uri(created_at=_WHEN, root_job_id="job_compact", dataset_id="dbuf")
    storage.append_chunks(uri, _COLUMNS, [[(1,), (2,)]], start_ord=1)

    class _SaveFailsOnParquet(MemoryDatasetStore):
        def save(self, record: DatasetRecord) -> None:
            if record.storage_kind == "parquet":
                raise RuntimeError("save failed")
            super().save(record)

    record = _record(
        id="ds_ipc",
        job_id="job_compact",
        storage_kind="arrow_ipc",
        storage_uri=uri,
        row_count=2,
    )
    store = _SaveFailsOnParquet()
    store.save(record)

    registry.DatasetRegistry(store, storage=storage)._compact_arrow_ipc("job_compact")

    stored = store.get(record.id)
    assert stored is not None
    assert stored.storage_kind == "arrow_ipc"
    assert stored.storage_uri == uri
    assert Path(unquote(urlparse(uri).path)).is_file()
    assert storage.read_page(uri, _COLUMNS, after_ord=0, limit=10)


def test_compact_switches_the_registry_row_before_deleting_the_buffer(
    tmp_path: Path,
) -> None:
    import backend.channel.dataset_registry as registry

    class _OrderedStorage(LocalFileDatasetStorage):
        def __init__(self, base_uri: str, store: MemoryDatasetStore, dataset_id: str) -> None:
            super().__init__(base_uri)
            self._store = store
            self._dataset_id = dataset_id
            self.deleted: list[str] = []

        def delete(self, uri: str) -> None:
            current = self._store.get(self._dataset_id)
            assert current is not None
            assert current.storage_kind == "parquet"
            assert current.storage_uri != uri
            self.deleted.append(uri)
            super().delete(uri)

    store = MemoryDatasetStore()
    storage = _OrderedStorage(tmp_path.as_uri(), store, "ds_ipc")
    uri = storage.buffer_uri(created_at=_WHEN, root_job_id="job_compact", dataset_id="dbuf")
    storage.append_chunks(uri, _COLUMNS, [[(1,)]], start_ord=1)
    store.save(
        _record(
            id="ds_ipc",
            job_id="job_compact",
            storage_kind="arrow_ipc",
            storage_uri=uri,
            row_count=1,
        )
    )
    registry.DatasetRegistry(store, storage=storage)._compact_arrow_ipc("job_compact")

    stored = store.get("ds_ipc")
    assert stored is not None
    assert stored.storage_kind == "parquet"
    assert storage.deleted == [uri]
    assert not Path(unquote(urlparse(uri).path)).exists()
    assert stored.storage_uri is not None
    assert storage.read_page(stored.storage_uri, _COLUMNS, after_ord=0, limit=10)[0]["n"] == 1


def test_drop_marks_the_row_before_deleting_the_file(tmp_path: Path) -> None:
    from backend.channel.dataset_registry import DatasetRegistry

    store = MemoryDatasetStore()

    class _OrderedStorage(LocalFileDatasetStorage):
        def delete(self, uri: str) -> None:
            current = store.get("ds_drop")
            assert current is not None and current.status == "dropped"
            super().delete(uri)

    storage = _OrderedStorage(tmp_path.as_uri())
    uri = storage.parquet_uri(created_at=_WHEN, root_job_id="job_drop", dataset_id="ds_drop")
    storage.write_chunks(uri, _COLUMNS, [[(1,)]])
    record = _record(
        id="ds_drop",
        job_id="job_drop",
        storage_kind="parquet",
        storage_uri=uri,
    )
    store.save(record)

    DatasetRegistry(store, storage=storage)._mark_dropped(record)

    stored = store.get("ds_drop")
    assert stored is not None and stored.status == "dropped"
    assert not Path(unquote(urlparse(uri).path)).exists()


def test_seal_and_drop_release_buffer_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.channel.dataset_registry as registry

    job_id = "job_buffer"
    registry._set_buffer_id(job_id, "main", "ds_buf")
    registry._set_buffer_id("other", "main", "ds_other")
    store = MemoryDatasetStore()
    job = SimpleNamespace(
        id=job_id,
        status="succeeded",
        finished_at=_WHEN,
    )
    monkeypatch.setattr(registry, "channel_dataset_success_retention_hours", lambda: 24)
    run = SimpleNamespace(job_id=job_id, root_job_id=job_id, target="published")
    monkeypatch.setattr(
        registry,
        "get_job_store",
        lambda: SimpleNamespace(get=lambda wanted: job if wanted == job_id else None),
    )
    monkeypatch.setattr(
        registry,
        "get_run_store",
        lambda: SimpleNamespace(get_run=lambda wanted: run if wanted == job_id else None),
    )
    try:
        registry.DatasetRegistry(store).seal_expiry(job_id)
        assert registry._get_buffer_id(job_id, "main") is None
        assert registry._get_buffer_id("other", "main") == "ds_other"

        registry._set_buffer_id(job_id, "main", "ds_buf")
        registry.DatasetRegistry(store).drop_for_jobs([job_id])
        assert registry._get_buffer_id(job_id, "main") is None
        assert registry._get_buffer_id("other", "main") == "ds_other"
    finally:
        registry._evict_buffer_ids([job_id, "other"])


def test_create_from_query_forwards_the_statement_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.channel.dataset_registry import DatasetRegistry
    from backend.entity.datasets import QueryMeasurement
    from backend.worker.parameters import assemble_system_parameters

    probe = QueryMeasurement()
    seen: dict[str, object] = {}

    def stream_query_rows(
        query, *, measurement, chunk_size=10_000, prepare=None, params=None, timeout_ms=None
    ):
        del chunk_size, prepare, params
        assert measurement is probe
        seen["query"] = query
        seen["timeout_ms"] = timeout_ms

        def _iter():
            if False:
                yield []

        return [{"name": "n", "type": "bigint"}], _iter(), lambda: None

    assemble_system_parameters()
    monkeypatch.setattr(
        "backend.channel.dataset_registry.stream_query_rows", stream_query_rows
    )
    record = DatasetRegistry(
        MemoryDatasetStore(), storage=LocalFileDatasetStorage(tmp_path.as_uri())
    ).create_from_query(
        job_id="job_bind",
        node_id="n1",
        seq=1,
        query="SELECT 1 AS n",
        timeout_sec=12,
        measurement=probe,
    )
    assert seen == {"query": "SELECT 1 AS n", "timeout_ms": 12_000}
    assert record.status == "ready"
    assert record.columns[0]["normalized_type"] == "integer"


def test_stream_query_rows_applies_timeout_around_read_only_and_prepare(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.entity.datasets import stream_query_rows

    events: list[object] = []

    class _Cursor:
        description = ()

        def execute(self, *_args, **_kwargs) -> None:
            events.append("cursor")

        def fetchmany(self, _size: int):
            return []

        def close(self) -> None:
            events.append("close-cursor")

    class _Raw:
        def cursor(self, name: str | None = None) -> _Cursor:
            del name
            return _Cursor()

    class _Transaction:
        def __init__(self) -> None:
            self.is_active = True

        def commit(self) -> None:
            self.is_active = False

        def rollback(self) -> None:
            self.is_active = False

    class _Conn:
        def __init__(self) -> None:
            self.connection = SimpleNamespace(driver_connection=_Raw())

        def begin(self) -> _Transaction:
            return _Transaction()

        def execute(self, statement, _params=None):
            events.append(str(statement))
            return SimpleNamespace(scalar_one=lambda: "text")

        def close(self) -> None:
            events.append("close")

    class _Engine:
        def connect(self) -> _Conn:
            return _Conn()

    monkeypatch.setattr("backend.entity.datasets.get_entity_engine", lambda: _Engine())
    monkeypatch.setattr(
        "backend.entity.datasets.set_write_timeouts",
        lambda _conn, ms: events.append(("timeout", ms)),
    )

    def prepare(_conn) -> None:
        events.append("prepare")

    _columns, _chunks, close = stream_query_rows(
        "SELECT 1 AS n", prepare=prepare, timeout_ms=2500
    )
    close()
    assert events[:2] == [("timeout", 2500), "prepare"]

    events.clear()
    _columns, _chunks, close = stream_query_rows("SELECT 1 AS n", timeout_ms=1500)
    close()
    read_only = next(index for index, item in enumerate(events) if "READ ONLY" in str(item))
    timeout = events.index(("timeout", 1500))
    assert read_only < timeout


def test_purge_for_run_retention_keeps_seal_drop_and_delete_order(tmp_path: Path) -> None:
    from datetime import timedelta

    from backend.channel.dataset_registry import DatasetRegistry

    now = _WHEN
    cutoff = now - timedelta(days=30)
    store = MemoryDatasetStore()
    store.save(
        _record(
            id="ds_old_dropped",
            status="dropped",
            created_at=cutoff - timedelta(days=1),
            storage_uri="file:///tmp/ds_old_dropped.parquet",
        )
    )
    registry = DatasetRegistry(store, storage=LocalFileDatasetStorage(tmp_path.as_uri()))
    order: list[object] = []
    registry.seal_unsealed_terminal = lambda: order.append("seal")  # type: ignore[method-assign]
    registry.drop_expired = lambda moment: order.append(("expired", moment))  # type: ignore[method-assign]
    registry.drop_for_due_runs = lambda moment: order.append(("due", moment))  # type: ignore[method-assign]
    registry.drop_orphans = lambda *, now: order.append(("orphans", now))  # type: ignore[method-assign]

    def delete_runs(moment):
        order.append(("runs", moment))
        return 4

    deleted = registry.purge_for_run_retention(
        now=now, cutoff=cutoff, delete_runs=delete_runs
    )
    assert deleted == 4
    assert order == [
        "seal",
        ("expired", now),
        ("due", cutoff),
        ("runs", cutoff),
        ("orphans", now),
    ]
    assert store.get("ds_old_dropped") is None


def test_resolve_available_keeps_reader_and_subchannel_reasons(tmp_path: Path) -> None:
    from backend.channel.dataset_registry import DatasetRegistry

    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    store = MemoryDatasetStore()
    registry = DatasetRegistry(store, storage=storage)
    missing, reason = registry.resolve_available("missing", run_id="job_bind")
    assert missing is None and reason == "not_found"

    store.save(_record(id="ds_foreign", job_id="other", expires_at=_WHEN))
    _foreign, reason = registry.resolve_available("ds_foreign", run_id="job_bind")
    assert reason == "foreign_run"
    _foreign, reason = registry.resolve_available(
        "ds_foreign", run_id="job_bind", ownership_first=False
    )
    assert reason == "expired"

    store.save(_record(id="ds_dropped", status="dropped"))
    _dropped, reason = registry.resolve_available("ds_dropped", run_id="job_bind")
    assert reason == "not_found"
    _dropped, reason = registry.resolve_available(
        "ds_dropped", run_id="job_bind", dropped_is_expired=True
    )
    assert reason == "expired"

    missing_uri = (tmp_path / "absent.parquet").as_uri()
    store.save(_record(id="ds_lost", row_count=3, storage_uri=missing_uri))
    _lost, reason = registry.resolve_available("ds_lost", run_id="job_bind")
    assert reason == "lost"
    kept, reason = registry.resolve_available(
        "ds_lost", run_id="job_bind", check_lost=False
    )
    assert reason is None and kept is not None and kept.id == "ds_lost"

    uri = storage.parquet_uri(created_at=_WHEN, root_job_id="job_bind", dataset_id="ds_ready")
    storage.write_chunks(uri, _COLUMNS, [[(1,)]])
    store.save(_record(id="ds_ready", row_count=1, storage_uri=uri))
    ready, reason = registry.resolve_available("ds_ready", run_id="job_bind")
    assert reason is None and ready is not None and ready.row_count == 1


def test_spill_observation_rejects_partial_or_unavailable_statistics(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from unittest.mock import MagicMock

    from backend.entity.datasets import QueryMeasurement

    conn = MagicMock()
    conn.scalar.return_value = True
    probe = QueryMeasurement(fetches=3, rows=11)
    for entry in [None, (2, 11, 1, 3, 8192), (3, 10, 1, 3, 8192)]:
        conn.execute.return_value.one_or_none.return_value = entry
        probe.read_spill(conn, "test")
        assert probe.temp_written_bytes is None and probe.temp_read_bytes is None
    conn.execute.side_effect = TimeoutError("private query text")
    with caplog.at_level("DEBUG", logger="backend.entity.datasets"):
        probe.read_spill(conn, "test")
    assert probe.temp_written_bytes is None and probe.temp_read_bytes is None
    assert "TimeoutError" in caplog.text
    assert "private query text" not in caplog.text
