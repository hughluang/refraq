"""Public Metadata API for bound database destinations and chunked writes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import contextmanager
from typing import TypedDict, Unpack

from backend.metadata.connectors.bulk_write import (
    WriteBatch,
    operation_budget,
    write_table,
)
from backend.metadata.connectors.runtime import prepare
from backend.metadata.connectors.write_schema import (
    Target,
    WriteError,
    creation_columns,
)
from backend.metadata.sources.access import decrypt_access_blob
from backend.metadata.sources.store import get_source_store

__all__ = [
    "WriteBatch",
    "WriteError",
    "location_fingerprint",
    "source_fingerprint",
    "write_source",
    "inspect_target",
    "preview_creation",
]


def location_fingerprint(source_id, engine, access):
    location = [source_id, engine, access["host"], int(access["port"])]
    location.extend(
        access.get(k) for k in ("database", "service_name", "schema", "owner")
    )
    payload = json.dumps(location, separators=(",", ":")).encode()
    return "v1:" + hashlib.sha256(payload).hexdigest()


def _resolve(source_id):
    record = get_source_store().get_source(source_id)
    if (
        not record
        or record.status != "active"
        or not record.engine
        or not record.access_ciphertext
    ):
        raise WriteError(
            "UNAVAILABLE", "Target Source is missing, disabled or unconfigured."
        )
    try:
        access = decrypt_access_blob(record.access_ciphertext)
        return (
            record.engine,
            access,
            location_fingerprint(source_id, record.engine, access),
        )
    except Exception:
        raise WriteError(
            "UNAVAILABLE", "Cannot resolve the target connection."
        ) from None


def source_fingerprint(source_id: str) -> str | None:
    try:
        return _resolve(source_id)[2]
    except WriteError:
        return None


def _bound(source_id, fingerprint):
    engine, access, current = _resolve(source_id)
    if current != fingerprint:
        raise WriteError(
            "CHANGED",
            "Target location changed. Confirm the new location before writing.",
        )
    return engine, access


@contextmanager
def _connection(source_id, fingerprint, table):
    engine, access = _bound(source_id, fingerprint)
    try:
        prepared = prepare(engine=engine, access=access)
        target = Target(engine, prepared.endpoint.schema_filter, table)
        with prepared.connector.inspection_connection(prepared.endpoint) as conn:
            yield conn, target
    except WriteError:
        raise
    except Exception:
        raise WriteError("CONNECTION", "Cannot access the target database.") from None


def preview_creation(source_id, fingerprint, columns, primary_key):
    engine, _ = _bound(source_id, fingerprint)
    return creation_columns(engine, columns, primary_key)


def inspect_target(source_id, fingerprint, table):
    with _connection(source_id, fingerprint, table) as (conn, target):
        with operation_budget(conn, target.engine, lambda: 10000):
            return target.inspect(conn)


class _WriteOptions(TypedDict):
    mode: str
    create: bool
    primary_key: list[str]
    allow_empty: bool


def write_source(
    source_id: str,
    fingerprint: str,
    table: str,
    batch: WriteBatch,
    *,
    pulse: Callable[[], int],
    **options: Unpack[_WriteOptions],
):
    with _connection(source_id, fingerprint, table) as (conn, target):
        return write_table(conn, target, batch, pulse=pulse, **options)
