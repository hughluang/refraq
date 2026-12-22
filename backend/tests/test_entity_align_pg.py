"""Postgres accepts generated Entity Table DDL (narrow integration)."""

from __future__ import annotations

import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.entity.ddl import qualified_table
from backend.entity.records import AttributeRecord
from backend.entity.table_port import (
    EntityTableHasRows,
    EntityTableNameConflict,
    PostgresEntityTablePort,
)

pytestmark = pytest.mark.integration

INTEGRATION_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
)
_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)


def _postgres_available() -> bool:
    try:
        engine = create_engine(_MAINTENANCE_DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


def _bind_entity_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    monkeypatch.setenv("ENTITY_DATABASE_URL", INTEGRATION_DATABASE_URL)
    reset_settings_cache()
    reset_entity_engine()
    url = make_url(INTEGRATION_DATABASE_URL)
    if url.database:
        admin = create_engine(
            url.set(database=make_url(_MAINTENANCE_DATABASE_URL).database),
            isolation_level="AUTOCOMMIT",
        )
        try:
            with admin.connect() as conn:
                exists = conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": url.database},
                ).scalar()
                if not exists:
                    conn.execute(text(f'CREATE DATABASE "{url.database}"'))
        finally:
            admin.dispose()
    from backend.entity.entity_db import get_entity_engine
    from backend.tests.entity_pg import ensure_entity_ddl_targets

    with get_entity_engine().begin() as conn:
        ensure_entity_ddl_targets(conn)


def _relation_present(schema: str, name: str) -> bool:
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT 1 FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relname = :name"
            ),
            {"schema": schema, "name": name},
        ).scalar()
    return found is not None


def _create_select_view(
    schema: str, name: str, source_schema: str, source: str
) -> None:
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        conn.execute(
            text(
                f"CREATE VIEW {qualified_table(schema, name)} AS "
                f"SELECT * FROM {qualified_table(source_schema, source)}"
            )
        )


def _drop_view(schema: str, name: str) -> None:
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    with engine.begin() as conn:
        conn.execute(text(f"DROP VIEW IF EXISTS {qualified_table(schema, name)}"))


def _force_drop(schema: str, view: str, table: str) -> None:
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    with engine.begin() as conn:
        conn.execute(text(f"DROP VIEW IF EXISTS {qualified_table(schema, view)}"))
        conn.execute(text(f"DROP TABLE IF EXISTS {qualified_table(schema, table)}"))


def _drop_head_fixture(
    schema: str,
    table: str,
    view: str,
    *,
    access: str | None = None,
    exposure: str | None = None,
    gate: str | None = None,
) -> None:
    if gate is not None:
        _drop_view("entity_exposure", gate)
    if exposure is not None:
        _drop_view("entity_exposure", exposure)
    if access is not None:
        _drop_view("entity_access", access)
    _force_drop(schema, view, table)


def test_generated_ddl_accepted_by_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    table = f"entity_ddl_{uuid.uuid4().hex[:10]}"
    schema = "entity_data"
    port.create_physical_table(
        schema,
        table,
        [
            AttributeRecord(
                name="sku",
                type="string",
                required=True,
                unique=True,
                indexed=False,
                max_length=32,
            ),
            AttributeRecord(
                name="note",
                type="text",
                required=False,
                unique=False,
                indexed=True,
            ),
        ],
    )
    assert port.table_exists(schema, table)
    port.drop_table(schema, table)
    assert port.table_exists(schema, table) is False
    reset_entity_engine()
    reset_settings_cache()


def test_drop_head_removes_profile_view_then_stem_then_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_head_{suffix}"
    view = f"entity_stem_{suffix}"
    profile = f"pav_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        port.swap_stem_view(schema, view, physical=table, expected_target=None)
        _create_select_view("entity_access", profile, schema, table)
        port.drop_head(schema, table, view)
        assert port.table_exists(schema, table) is False
        assert _relation_present(schema, view) is False
        assert _relation_present("entity_access", profile) is False
    finally:
        _drop_head_fixture(schema, table, view, access=profile)
        reset_entity_engine()
        reset_settings_cache()


def test_drop_head_removes_exposure_companion_with_profile_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_head_{suffix}"
    view = f"entity_stem_{suffix}"
    profile = f"pav_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        port.swap_stem_view(schema, view, physical=table, expected_target=None)
        _create_select_view("entity_access", profile, schema, table)
        _create_select_view("entity_exposure", profile, schema, table)
        port.drop_head(schema, table, view)
        assert port.table_exists(schema, table) is False
        assert _relation_present(schema, view) is False
        assert _relation_present("entity_access", profile) is False
        assert _relation_present("entity_exposure", profile) is False
    finally:
        _drop_head_fixture(
            schema, table, view, access=profile, exposure=profile
        )
        reset_entity_engine()
        reset_settings_cache()


def test_drop_head_removes_leftover_gate_view_that_reads_the_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_head_{suffix}"
    view = f"entity_stem_{suffix}"
    profile = f"pav_{suffix}"
    gate = f"{profile}__gate"
    try:
        port.create_physical_table(schema, table, [])
        port.swap_stem_view(schema, view, physical=table, expected_target=None)
        _create_select_view("entity_access", profile, schema, table)
        _create_select_view("entity_exposure", profile, schema, table)
        _create_select_view("entity_exposure", gate, schema, table)
        port.drop_head(schema, table, view)
        assert port.table_exists(schema, table) is False
        assert _relation_present(schema, view) is False
        assert _relation_present("entity_access", profile) is False
        assert _relation_present("entity_exposure", profile) is False
        assert _relation_present("entity_exposure", gate) is False
    finally:
        _drop_head_fixture(
            schema,
            table,
            view,
            access=profile,
            exposure=profile,
            gate=gate,
        )
        reset_entity_engine()
        reset_settings_cache()


def test_drop_retired_table_refuses_when_exposure_view_remains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_retired_{suffix}"
    companion = f"pav_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        _create_select_view("entity_exposure", companion, schema, table)
        with pytest.raises(EntityTableNameConflict):
            port.drop_retired_table(schema, table)
        assert port.table_exists(schema, table) is True
        assert _relation_present("entity_exposure", companion) is True
    finally:
        _drop_view("entity_exposure", companion)
        _force_drop(schema, f"missing_{suffix}", table)
        reset_entity_engine()
        reset_settings_cache()


def test_drop_head_does_not_cascade_to_other_schemas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_head_{suffix}"
    view = f"entity_stem_{suffix}"
    profile = f"pav_{suffix}"
    stray = f"stray_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        port.swap_stem_view(schema, view, physical=table, expected_target=None)
        _create_select_view("entity_access", profile, schema, table)
        _create_select_view("public", stray, schema, table)
        with pytest.raises(Exception, match="depend"):
            port.drop_head(schema, table, view)
        assert port.table_exists(schema, table) is True
        assert _relation_present(schema, view) is True
        assert _relation_present("entity_access", profile) is True
        assert _relation_present("public", stray) is True
    finally:
        _drop_view("public", stray)
        _drop_head_fixture(schema, table, view, access=profile)
        reset_entity_engine()
        reset_settings_cache()


def test_drop_head_keeps_view_when_table_has_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import get_entity_engine, reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_head_{suffix}"
    view = f"entity_stem_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        port.swap_stem_view(schema, view, physical=table, expected_target=None)
        engine = get_entity_engine()
        with engine.begin() as conn:
            conn.execute(
                text(f"INSERT INTO {qualified_table(schema, table)} DEFAULT VALUES")
            )
        with pytest.raises(EntityTableHasRows):
            port.drop_head(schema, table, view)
        assert port.table_exists(schema, table) is True
        assert _relation_present(schema, view) is True
    finally:
        _force_drop(schema, view, table)
        reset_entity_engine()
        reset_settings_cache()


def _row_count(schema: str, table: str) -> int:
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    with engine.connect() as conn:
        count = conn.execute(
            text(f"SELECT count(*) FROM {qualified_table(schema, table)}")
        ).scalar()
    return int(count or 0)


def _drop_while_insert_open(
    port: PostgresEntityTablePort,
    path: str,
    schema: str,
    table: str,
    view: str,
) -> BaseException | None:
    """Run one drop path on another thread while a row insert stays uncommitted."""
    from backend.entity.entity_db import get_entity_engine

    engine = get_entity_engine()
    holder = engine.connect()
    caught: list[BaseException] = []
    finished = threading.Event()

    def run() -> None:
        try:
            if path == "revert":
                port.revert_physical_table(schema, table)
            elif path == "drop":
                port.drop_table(schema, table)
            else:
                port.drop_head(schema, table, view)
        except BaseException as exc:  # noqa: BLE001
            caught.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=run)
    try:
        transaction = holder.begin()
        holder.execute(
            text(f"INSERT INTO {qualified_table(schema, table)} DEFAULT VALUES")
        )
        worker.start()
        assert not finished.wait(0.5), "drop returned before the insert committed"
        transaction.commit()
        worker.join(timeout=10)
    finally:
        if holder.in_transaction():
            holder.rollback()
        holder.close()
        if worker.is_alive():
            worker.join(timeout=10)
    assert not worker.is_alive()
    return caught[0] if caught else None


@pytest.mark.parametrize("path", ["revert", "drop", "drop_head"])
def test_open_insert_keeps_rows_across_empty_drop(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from backend.core.config import reset_settings_cache
    from backend.entity.entity_db import reset_entity_engine

    _bind_entity_database(monkeypatch)
    port = PostgresEntityTablePort()
    schema = "entity_data"
    suffix = uuid.uuid4().hex[:10]
    table = f"entity_race_{suffix}"
    view = f"entity_stem_{suffix}"
    try:
        port.create_physical_table(schema, table, [])
        if path == "drop_head":
            port.swap_stem_view(schema, view, physical=table, expected_target=None)
        error = _drop_while_insert_open(port, path, schema, table, view)
        assert isinstance(error, EntityTableHasRows)
        assert table in str(error)
        assert port.table_exists(schema, table) is True
        assert _row_count(schema, table) == 1
        if path == "drop_head":
            assert _relation_present(schema, view) is True
    finally:
        _force_drop(schema, view, table)
        reset_entity_engine()
        reset_settings_cache()
