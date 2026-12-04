"""Local dataset storage failure paths that must stay observable."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.channel.dataset_storage.local import LocalFileDatasetStorage

_COLUMNS = [{"name": "n", "normalized_type": "integer"}]
_OLD = datetime(2020, 1, 1, tzinfo=timezone.utc)
_GRACE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _touch_old(path: Path) -> None:
    path.write_bytes(b"")
    stamp = _OLD.timestamp()
    os.utime(path, (stamp, stamp))


def test_seal_raises_when_the_ipc_directory_is_not_writable(tmp_path: Path) -> None:
    ipc_dir = tmp_path / "ipc"
    parquet_dir = tmp_path / "parquet"
    ipc_dir.mkdir()
    parquet_dir.mkdir()
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    ipc_path = ipc_dir / "buffer.arrows"
    parquet_path = parquet_dir / "buffer.parquet"
    storage.append_arrow_ipc_chunks(
        ipc_path.as_uri(),
        _COLUMNS,
        [[(1,), (2,)]],
        start_ord=1,
    )

    ipc_dir.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            storage.seal_arrow_ipc_to_parquet(ipc_path.as_uri(), parquet_path.as_uri())
        assert ipc_path.is_file()
    finally:
        ipc_dir.chmod(0o755)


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
