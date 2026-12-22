"""One set of assertions, both Entity Membership store adapters.

Default pytest exercises Memory only. The SQL parameter needs Compose
Postgres and skips without it.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text

from backend.core.time import utc_now
from backend.entity.errors import EntityMembershipDuplicate
from backend.entity.ids import new_entity_id, new_entity_membership_id, new_version_id
from backend.entity.management.records import MembershipRecord
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
)

INTEGRATION_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
)
_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)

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
def stores(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    from backend.core.config import reset_settings_cache
    from backend.core.db import reset_db_singletons
    from backend.entity.management.store import (
        get_entity_membership_store,
        reset_entity_membership_store,
    )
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
        reset_entity_membership_store()
        migrate_with_advisory_lock(INTEGRATION_DATABASE_URL)
        engine = create_engine(INTEGRATION_DATABASE_URL)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE entity_memberships, entity_versions, "
                    "business_entities RESTART IDENTITY CASCADE"
                )
            )
        engine.dispose()
    else:
        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
        monkeypatch.setenv("DATABASE_URL", "")
        reset_settings_cache()
        reset_db_singletons()
        reset_entity_store()
        reset_entity_membership_store()

    yield get_entity_store(), get_entity_membership_store()
    reset_entity_membership_store()
    reset_entity_store()
    reset_db_singletons()
    reset_settings_cache()


def _seed_entity(entity_store) -> str:
    now = utc_now()
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=f"e{uuid.uuid4().hex[:12]}",
        name="Material",
        description="A stock-keeping material at SKU grain.",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[SKU],
        materialized_attributes=[],
        publish_status="unpublished",
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    entity_store.create_entity(entity, version)
    return entity.id


def _membership(entity_id: str, subject_id: str = "usr_one") -> MembershipRecord:
    now = utc_now()
    return MembershipRecord(
        id=new_entity_membership_id(),
        entity_id=entity_id,
        subject_type="user",
        subject_id=subject_id,
        definition=True,
        access_policy=False,
        created_at=now,
        updated_at=now,
    )


def test_membership_round_trip_and_duplicate(stores) -> None:
    entity_store, membership_store = stores
    entity_id = _seed_entity(entity_store)
    record = _membership(entity_id)
    saved = membership_store.insert(record)
    assert saved.id == record.id
    loaded = membership_store.get(record.id)
    assert loaded is not None
    assert loaded.definition is True
    assert membership_store.list_for_entity(entity_id)[0].id == record.id
    assert membership_store.list_for_subjects([("user", "usr_one")])[0].id == record.id
    with pytest.raises(EntityMembershipDuplicate):
        membership_store.insert(_membership(entity_id))
    updated = membership_store.update_capabilities(
        record.id,
        definition=True,
        access_policy=True,
        updated_at=utc_now(),
    )
    assert updated is not None
    assert updated.access_policy is True
    assert membership_store.delete(record.id) is True
    assert membership_store.get(record.id) is None


def test_delete_for_entity_clears_only_that_entity(stores) -> None:
    entity_store, membership_store = stores
    first = _seed_entity(entity_store)
    second = _seed_entity(entity_store)
    membership_store.insert(_membership(first, "usr_a"))
    kept = membership_store.insert(_membership(second, "usr_b"))
    membership_store.delete_for_entity(first)
    assert membership_store.list_for_entity(first) == []
    remaining = membership_store.list_for_entity(second)
    assert [row.id for row in remaining] == [kept.id]
