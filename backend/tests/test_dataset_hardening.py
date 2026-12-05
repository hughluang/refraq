"""Registry, binding, and compaction invariants that do not need PostgreSQL."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import pytest

from backend.channel.dataset_bindings import bind_entity_query, validate_dataset_bindings
from backend.channel.dataset_registry import (
    DatasetRecord,
    MemoryDatasetStore,
)
from backend.channel.dataset_storage.local import LocalFileDatasetStorage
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
        "backend.channel.dataset_bindings.iter_dataset_record_chunks",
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


def test_compact_keeps_the_buffer_when_registry_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    monkeypatch.setattr(registry, "get_dataset_storage", lambda: storage)

    registry._compact_arrow_ipc_for_root(store, "job_compact")

    stored = store.get(record.id)
    assert stored is not None
    assert stored.storage_kind == "arrow_ipc"
    assert stored.storage_uri == uri
    assert Path(unquote(urlparse(uri).path)).is_file()
    assert storage.read_page(uri, _COLUMNS, after_ord=0, limit=10)


def test_compact_switches_the_registry_row_before_deleting_the_buffer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    monkeypatch.setattr(registry, "get_dataset_storage", lambda: storage)

    registry._compact_arrow_ipc_for_root(store, "job_compact")

    stored = store.get("ds_ipc")
    assert stored is not None
    assert stored.storage_kind == "parquet"
    assert storage.deleted == [uri]
    assert not Path(unquote(urlparse(uri).path)).exists()
    assert stored.storage_uri is not None
    assert storage.read_page(stored.storage_uri, _COLUMNS, after_ord=0, limit=10)[0]["n"] == 1


def test_drop_marks_the_row_before_deleting_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.channel.dataset_registry as registry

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
    monkeypatch.setattr(registry, "get_dataset_store", lambda: store)
    monkeypatch.setattr(registry, "get_dataset_storage", lambda: storage)

    registry._drop_and_mark(record)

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
    monkeypatch.setattr(registry, "get_dataset_store", lambda: store)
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
        registry.seal_dataset_expiry(job_id)
        assert registry._get_buffer_id(job_id, "main") is None
        assert registry._get_buffer_id("other", "main") == "ds_other"

        registry._set_buffer_id(job_id, "main", "ds_buf")
        registry.drop_datasets_for_jobs([job_id])
        assert registry._get_buffer_id(job_id, "main") is None
        assert registry._get_buffer_id("other", "main") == "ds_other"
    finally:
        registry._evict_buffer_ids([job_id, "other"])
