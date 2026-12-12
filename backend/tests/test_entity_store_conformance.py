"""One set of assertions, both EntityStore adapters.

Default `pytest` exercises Memory only. The SQL parameter needs Compose
Postgres and skips without it, so the fast path stays fast while the
production adapter still has a way to be checked against the same contract.
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from backend.core.time import utc_now
from backend.entity.errors import EntityTableNameDup, EntityVersionIdConflict
from backend.entity.ids import new_entity_id, new_version_id
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
)
from backend.entity.store import _is_entity_table_name_dup, _is_version_id_conflict

INTEGRATION_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
)
_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)

_ENTITY_TABLES = "business_entities, entity_versions"

SKU = AttributeRecord(
    name="sku",
    type="string",
    required=True,
    unique=True,
    indexed=False,
    description="SKU code",
    max_length=32,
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


@pytest.fixture(params=["memory", "sql"])
def entity_store(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """An EntityStore of each flavour, empty, ready to write."""
    from backend.core.config import reset_settings_cache
    from backend.core.db import reset_db_singletons
    from backend.entity.store import get_entity_store, reset_entity_store

    if request.param == "sql":
        if not _postgres_available():
            pytest.skip("Postgres not available (start: docker compose up -d)")
        from backend.core.entry import migrate_with_advisory_lock

        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
        monkeypatch.setenv("DATABASE_URL", INTEGRATION_DATABASE_URL)
        reset_settings_cache()
        reset_db_singletons()
        reset_entity_store()
        migrate_with_advisory_lock(INTEGRATION_DATABASE_URL)
        engine = create_engine(INTEGRATION_DATABASE_URL)
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {_ENTITY_TABLES} RESTART IDENTITY CASCADE"))
        engine.dispose()
    else:
        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
        monkeypatch.setenv("DATABASE_URL", "")
        reset_settings_cache()
        reset_db_singletons()
        reset_entity_store()

    yield get_entity_store()
    reset_entity_store()
    reset_db_singletons()
    reset_settings_cache()


def _table_name() -> str:
    return f"e{uuid.uuid4().hex[:12]}"


def _entity(table_name: str) -> BusinessEntityRecord:
    now = utc_now()
    return BusinessEntityRecord(
        id=new_entity_id(),
        table_name=table_name,
        name="Material",
        description="A stock-keeping material at SKU grain.",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )


def _version(entity_id: str, number: int) -> EntityVersionRecord:
    now = utc_now()
    return EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity_id,
        version=number,
        attributes=[SKU],
        materialized_attributes=[],
        publish_status="unpublished",
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )


def test_reference_snapshots_round_trip(entity_store) -> None:
    entity = _entity(_table_name())
    version = _version(entity.id, 1)
    version.reference_snapshots = {
        "parent": {"attribute": "code", "type": "string", "max_length": 8}
    }
    entity_store.create_entity(entity, version)
    loaded = entity_store.get_version(version.id)
    assert loaded is not None
    assert loaded.reference_snapshots == version.reference_snapshots


def test_create_entity_persists_and_is_readable(entity_store) -> None:
    table_name = _table_name()
    entity = _entity(table_name)
    version = _version(entity.id, 1)
    created, saved_version = entity_store.create_entity(entity, version)
    assert created.id == entity.id
    assert saved_version.version == 1
    loaded = entity_store.get_entity(entity.id)
    assert loaded is not None
    assert loaded.table_name == table_name
    current = entity_store.current_version(entity.id)
    assert current is not None
    assert current.id == version.id


def test_create_version_unchanged_overlay(entity_store) -> None:
    entity = _entity(_table_name())
    v1 = _version(entity.id, 1)
    entity_store.create_entity(entity, v1)
    v2 = _version(entity.id, 2)
    saved = entity_store.create_version(v2)
    assert saved.version == 2
    current = entity_store.current_version(entity.id)
    assert current is not None
    assert current.id == v2.id


def test_duplicate_table_name_is_entity_table_name_dup(entity_store) -> None:
    table_name = _table_name()
    first = _entity(table_name)
    first_version = _version(first.id, 1)
    entity_store.create_entity(first, first_version)
    second = _entity(table_name)
    second_version = _version(second.id, 1)
    with pytest.raises(EntityTableNameDup):
        entity_store.create_entity(second, second_version)


def test_duplicate_version_id_conflicts(entity_store) -> None:
    first = _entity(_table_name())
    version = _version(first.id, 1)
    entity_store.create_entity(first, version)
    second = _entity(_table_name())
    clash = _version(second.id, 1)
    clash.id = version.id
    with pytest.raises(EntityVersionIdConflict):
        entity_store.create_entity(second, clash)


def test_integrity_classifier_is_table_name_unique_only() -> None:
    assert _is_entity_table_name_dup(
        _integrity("23505", "uq_business_entities_table_name")
    )
    assert _is_entity_table_name_dup(_integrity("23505", None))
    assert not _is_entity_table_name_dup(
        _integrity("23505", "uq_entity_versions_entity_version")
    )
    assert not _is_entity_table_name_dup(
        _integrity("23503", "entity_versions_entity_id_fkey")
    )
    assert _is_version_id_conflict(_integrity("23505", "entity_versions_pkey"))
    assert not _is_version_id_conflict(
        _integrity("23505", "uq_entity_versions_entity_version")
    )


def _integrity(pgcode: str, constraint: str | None) -> IntegrityError:
    orig = SimpleNamespace(pgcode=pgcode, sqlstate=pgcode, constraint_name=constraint)
    orig.diag = SimpleNamespace(constraint_name=constraint)
    return IntegrityError("INSERT", {}, orig)


def test_duplicate_version_number_is_not_code_conflict(entity_store) -> None:
    from backend.entity.store import SqlEntityStore

    if not isinstance(entity_store, SqlEntityStore):
        pytest.skip("version uniqueness is a SQL constraint")
    entity = _entity(_table_name())
    first = _version(entity.id, 1)
    entity_store.create_entity(entity, first)
    clash = _version(entity.id, 1)
    with pytest.raises(IntegrityError):
        entity_store.create_version(clash)


def test_batch_version_reads_match_single_entity_reads(entity_store) -> None:
    first = _entity(_table_name())
    first_v1 = _version(first.id, 1)
    first_v2 = _version(first.id, 2)
    entity_store.create_entity(first, first_v1)
    entity_store.create_version(first_v2)

    second = _entity(_table_name())
    second_v1 = _version(second.id, 1)
    entity_store.create_entity(second, second_v1)

    ids = [first.id, second.id, "ent_missing"]
    assert entity_store.current_versions([]) == {}
    assert entity_store.versions_for([]) == {}

    current = entity_store.current_versions(ids)
    assert current[first.id] == entity_store.current_version(first.id)
    assert current[second.id] == entity_store.current_version(second.id)
    assert "ent_missing" not in current

    versions = entity_store.versions_for(ids)
    assert [v.id for v in versions[first.id]] == [
        v.id for v in entity_store.list_all_versions(first.id)
    ]
    assert [v.id for v in versions[second.id]] == [
        v.id for v in entity_store.list_all_versions(second.id)
    ]
    assert versions["ent_missing"] == []


def test_batch_get_entities_and_versions(entity_store) -> None:
    first = _entity(_table_name())
    first_v1 = _version(first.id, 1)
    first_v2 = _version(first.id, 2)
    entity_store.create_entity(first, first_v1)
    entity_store.create_version(first_v2)

    second = _entity(_table_name())
    second_v1 = _version(second.id, 1)
    entity_store.create_entity(second, second_v1)

    assert entity_store.get_entities([]) == {}
    assert entity_store.get_versions([]) == {}

    entities = entity_store.get_entities([first.id, first.id, second.id, "ent_missing"])
    assert set(entities) == {first.id, second.id}
    assert entities[first.id] == entity_store.get_entity(first.id)
    assert entities[second.id] == entity_store.get_entity(second.id)

    versions = entity_store.get_versions(
        [first_v1.id, first_v1.id, second_v1.id, "ver_missing"]
    )
    assert set(versions) == {first_v1.id, second_v1.id}
    assert versions[first_v1.id] == entity_store.get_version(first_v1.id)
    assert versions[second_v1.id] == entity_store.get_version(second_v1.id)


def test_heads_and_assess_fleet_statement_count_is_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    from sqlalchemy import event

    from backend.core.config import reset_settings_cache
    from backend.core.db import get_engine, reset_db_singletons
    from backend.core.entry import migrate_with_advisory_lock
    from backend.entity.heads import (
        resolve_entity_ids_by_table_names,
        resolve_relation_names_by_entity_ids,
    )
    from backend.entity.liveness import FakeProcessLiveness, bind_process_liveness_port
    from backend.entity.monitoring import assess_fleet
    from backend.entity.monitoring.types import Viewer
    from backend.entity.store import get_entity_store, reset_entity_store
    from backend.entity.table_name import compose_physical_table_name
    from backend.main import bind_entity_channel_links

    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
    monkeypatch.setenv("DATABASE_URL", INTEGRATION_DATABASE_URL)
    reset_settings_cache()
    reset_db_singletons()
    reset_entity_store()
    migrate_with_advisory_lock(INTEGRATION_DATABASE_URL)

    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {_ENTITY_TABLES} RESTART IDENTITY CASCADE"))

    bind_entity_channel_links()
    bind_process_liveness_port(FakeProcessLiveness())
    monkeypatch.setattr(
        "backend.entity.monitoring.service.get_entity_table_port",
        lambda: SimpleNamespace(probe_ready=lambda: True),
    )

    store = get_entity_store()

    def _seed_entities(count: int) -> tuple[list[str], list[str]]:
        eids: list[str] = []
        pnames: list[str] = []
        for _ in range(count):
            ent = _entity(_table_name())
            v1 = _version(ent.id, 1)
            v1.publish_status = "published"
            v1.materialized_attributes = [{"name": "sku", "type": "string"}]
            store.create_entity(ent, v1)
            v2 = _version(ent.id, 2)
            v2.publish_status = "published"
            v2.materialized_attributes = [{"name": "sku", "type": "string"}]
            store.create_version(v2)
            eids.append(ent.id)
            phys, _ = compose_physical_table_name(ent.table_name, v2.version, v2.id)
            pnames.extend([ent.table_name, phys])
        return eids, pnames

    def _count_statements(fn) -> int:
        stmts: list[str] = []

        def _on_execute(*_args: object) -> None:
            stmts.append("1")

        event.listen(engine, "before_cursor_execute", _on_execute)
        try:
            fn()
        finally:
            event.remove(engine, "before_cursor_execute", _on_execute)
        return len(stmts)

    try:
        ids_2, names_2 = _seed_entities(2)
        viewer_2 = Viewer(
            user_id="test", visible_entity_ids=frozenset(ids_2), can_see_identities=True
        )
        rel_2 = _count_statements(lambda: resolve_relation_names_by_entity_ids(ids_2))
        by_name_2 = _count_statements(lambda: resolve_entity_ids_by_table_names(names_2))
        fleet_2 = _count_statements(lambda: assess_fleet(viewer_2, window="1h", limit=8))

        more_ids, more_names = _seed_entities(4)
        ids_6 = ids_2 + more_ids
        names_6 = names_2 + more_names
        viewer_6 = Viewer(
            user_id="test", visible_entity_ids=frozenset(ids_6), can_see_identities=True
        )
        rel_6 = _count_statements(lambda: resolve_relation_names_by_entity_ids(ids_6))
        by_name_6 = _count_statements(lambda: resolve_entity_ids_by_table_names(names_6))
        fleet_6 = _count_statements(lambda: assess_fleet(viewer_6, window="1h", limit=8))

        assert rel_2 == rel_6
        assert by_name_2 == by_name_6
        assert fleet_2 == fleet_6
    finally:
        bind_process_liveness_port(None)
        reset_entity_store()
        reset_db_singletons()
        reset_settings_cache()
