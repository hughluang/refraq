"""Local dataset storage failure paths that must stay observable."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.channel.dataset_storage.local import LocalFileDatasetStorage
from backend.channel.dataset_storage.types import (
    arrow_schema_for_columns,
    encode_json_cell,
)
from backend.entity.datasets import ORD_COLUMN

_COLUMNS = [{"name": "n", "normalized_type": "integer"}]
_OLD = datetime(2020, 1, 1, tzinfo=timezone.utc)
_GRACE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _touch_old(path: Path) -> None:
    path.write_bytes(b"")
    stamp = _OLD.timestamp()
    os.utime(path, (stamp, stamp))


def test_compact_leaves_the_ipc_file_when_the_directory_is_not_writable(tmp_path: Path) -> None:
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir()
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    ipc_path = ipc_dir / "buffer.arrows"
    storage.append_chunks(
        ipc_path.as_uri(),
        _COLUMNS,
        [[(1,), (2,)]],
        start_ord=1,
    )

    ipc_dir.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            storage.compact(ipc_path.as_uri())
        assert ipc_path.is_file()
        assert not ipc_path.with_suffix(".parquet").is_file()
    finally:
        ipc_dir.chmod(0o755)


def test_compact_writes_parquet_and_leaves_the_buffer_file(tmp_path: Path) -> None:
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    created = datetime(2026, 4, 5, tzinfo=timezone.utc)
    uri = storage.buffer_uri(created_at=created, root_job_id="job", dataset_id="dbuf")
    storage.append_chunks(uri, _COLUMNS, [[(1,), (2,)]], start_ord=1)

    sealed_uri, size = storage.compact(uri)

    ipc_path = Path(uri.removeprefix("file://"))
    sealed_path = Path(sealed_uri.removeprefix("file://"))
    assert ipc_path.is_file()
    assert sealed_path.is_file()
    assert size == sealed_path.stat().st_size
    page = storage.read_page(sealed_uri, _COLUMNS, after_ord=0, limit=10)
    assert [row["n"] for row in page] == [1, 2]
    storage.delete(uri)
    assert not ipc_path.exists()
    assert sealed_path.is_file()


def test_parquet_keyset_page_follows_ord_across_row_groups(tmp_path: Path) -> None:
    import pyarrow.parquet as pq
    from urllib.parse import unquote, urlparse

    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    created = datetime(2026, 4, 5, tzinfo=timezone.utc)
    uri = storage.parquet_uri(created_at=created, root_job_id="job", dataset_id="dwide")
    total = 20_000
    chunks = [
        [(value,) for value in range(start, min(start + 4_000, total + 1))]
        for start in range(1, total + 1, 4_000)
    ]
    storage.write_chunks(uri, _COLUMNS, chunks)
    path = Path(unquote(urlparse(uri).path))
    assert pq.ParquetFile(path).num_row_groups >= 2

    page = storage.read_page(uri, _COLUMNS, after_ord=16_380, limit=8)
    assert [row["_ord"] for row in page] == list(range(16_381, 16_389))
    assert [row["n"] for row in page] == list(range(16_381, 16_389))


def test_list_orphan_uris_raises_when_stat_is_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = tmp_path / "blocked.parquet"
    _touch_old(blocked)
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    real_stat = Path.stat

    def _stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self == blocked:
            raise PermissionError(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _stat)

    with pytest.raises(PermissionError):
        storage.list_orphan_uris(set(), grace_before=_GRACE)


_JSON_COLUMNS = [
    {"name": name, "normalized_type": "json", "type": "jsonb"}
    for name in (
        "plain",
        "composite",
        "digits",
        "word_true",
        "word_null",
        "object_text",
        "quoted",
        "number",
        "flag",
        "obj",
        "items",
        "missing",
    )
]
_JSON_ROW = (
    "PO2610280084",
    "UT2012110234\x1f10",
    "123456",
    "true",
    "null",
    '{"a":1}',
    '"quoted"',
    123456,
    True,
    {"a": 1},
    [1, "x"],
    None,
)


def _json_values(row: dict[str, object]) -> list[object]:
    return [row[column["name"]] for column in _JSON_COLUMNS]


def test_json_cells_round_trip_as_decoded_values(tmp_path: Path) -> None:
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    created = datetime(2026, 4, 5, tzinfo=timezone.utc)
    uri = storage.parquet_uri(created_at=created, root_job_id="job", dataset_id="djson")
    storage.write_chunks(uri, _JSON_COLUMNS, [[_JSON_ROW]])

    page = storage.read_page(uri, _JSON_COLUMNS, after_ord=0, limit=10)
    assert _json_values(page[0]) == list(_JSON_ROW)
    assert isinstance(page[0]["digits"], str)
    assert isinstance(page[0]["word_true"], str)
    assert isinstance(page[0]["word_null"], str)
    assert isinstance(page[0]["object_text"], str)
    assert isinstance(page[0]["quoted"], str)
    assert isinstance(page[0]["number"], int)
    assert page[0]["flag"] is True
    assert page[0]["missing"] is None

    stored = pq.read_table(Path(unquote(urlparse(uri).path)))
    assert stored.column("plain")[0].as_py() == '"PO2610280084"'
    assert stored.column("digits")[0].as_py() == '"123456"'
    assert stored.column("word_null")[0].as_py() == '"null"'
    assert stored.column("number")[0].as_py() == "123456"
    assert stored.column("composite")[0].as_py() == encode_json_cell("UT2012110234\x1f10")
    assert stored.column("missing")[0].as_py() is None

    buffer = storage.buffer_uri(created_at=created, root_job_id="job", dataset_id="djsonbuf")
    decoded = tuple(_json_values(page[0]))
    storage.append_chunks(buffer, _JSON_COLUMNS, [[decoded], [decoded]], start_ord=1)
    again = storage.read_page(buffer, _JSON_COLUMNS, after_ord=0, limit=10)
    assert [_json_values(row) for row in again] == [list(_JSON_ROW), list(_JSON_ROW)]


def test_reading_non_json_text_from_a_json_column_raises(tmp_path: Path) -> None:
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    columns = [{"name": "business_key", "normalized_type": "json", "type": "jsonb"}]
    uri = storage.parquet_uri(
        created_at=datetime(2026, 4, 5, tzinfo=timezone.utc),
        root_job_id="job",
        dataset_id="draw",
    )
    path = Path(unquote(urlparse(uri).path))
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(
        pa.Table.from_pydict(
            {ORD_COLUMN: [1], "business_key": ["PO2610280084"]},
            schema=arrow_schema_for_columns(columns),
        ),
        path,
    )

    with pytest.raises(json.JSONDecodeError):
        storage.read_page(uri, columns, after_ord=0, limit=10)


def test_list_orphan_uris_skips_a_file_that_disappears_and_returns_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vanished = tmp_path / "vanished.parquet"
    kept = tmp_path / "kept.parquet"
    _touch_old(vanished)
    _touch_old(kept)
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    real_stat = Path.stat

    def _stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self == vanished:
            raise FileNotFoundError(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _stat)

    assert storage.list_orphan_uris(set(), grace_before=_GRACE) == [kept.as_uri()]
