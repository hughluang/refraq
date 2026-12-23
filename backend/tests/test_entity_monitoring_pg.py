"""Owner-pool volume estimates survive reltuples = -1 without a reader URL."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import text

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.entity.ddl import ENTITY_DATA_SCHEMA, qualified_table
from backend.entity.lifecycle import PUBLISHED
from backend.entity.monitoring.volume import (
    get_volume_store,
    reset_volume_store,
    run_entity_volume_snapshot,
)
from backend.entity.records import AttributeRecord, attribute_to_dict
from backend.entity.service import create_entity
from backend.entity.store import get_entity_store
from backend.entity.table_name import compose_physical_table_name
from backend.entity.table_port import PostgresEntityTablePort, bind_entity_table_port
from backend.tests.test_entity_align_pg import _bind_entity_database, _postgres_available

pytestmark = pytest.mark.integration

_SKU = AttributeRecord(
    name="sku",
    type="string",
    required=True,
    unique=True,
    indexed=False,
    business_key=True,
    max_length=32,
)


def test_unanalyzed_physical_table_is_analyzed_on_the_owner_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")

    monkeypatch.delenv("ENTITY_READER_DATABASE_URL", raising=False)
    _bind_entity_database(monkeypatch)
    reset_volume_store()
    port = PostgresEntityTablePort()
    bind_entity_table_port(port)

    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(SUPER_ADMIN_KEY)
    assert role is not None
    user = get_user_store().create_user(
        account="vol_pg",
        display_name="Volume",
        password_hash=hash_password("pw"),
        role_ids=(role.id,),
        status="active",
        identity_source="local",
    )
    created = create_entity(
        name="Volume PG",
        table_name=f"volpg{user.id[-6:]}",
        description="owner estimate",
        attributes=[_SKU],
        actor_user_id=user.id,
        actor_token_id=None,
    )
    entity_id = str(created["id"])
    version_id = str(created["current_version"]["id"])
    entity = get_entity_store().get_entity(entity_id)
    version = get_entity_store().get_version(version_id)
    assert entity is not None and version is not None
    physical, _comment = compose_physical_table_name(
        entity.table_name, version.version, version.id
    )
    port.create_physical_table(ENTITY_DATA_SCHEMA, physical, [_SKU])
    try:
        from backend.entity.entity_db import get_entity_engine

        with get_entity_engine().begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {qualified_table(ENTITY_DATA_SCHEMA, physical)} "
                    "(sku) VALUES ('A-1')"
                )
            )
            reltuples = conn.execute(
                text(
                    "SELECT c.reltuples FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = :schema AND c.relname = :name"
                ),
                {"schema": ENTITY_DATA_SCHEMA, "name": physical},
            ).scalar()
        assert float(reltuples) < 0

        get_entity_store().save_version(
            replace(
                version,
                publish_status=PUBLISHED,
                materialized_attributes=[attribute_to_dict(_SKU)],
                updated_at=utc_now(),
            )
        )
        result = run_entity_volume_snapshot()
        assert result["snapshotted"] == 1
        snaps = get_volume_store().list_for_entities(
            [entity_id], since_day=utc_now().date()
        )
        assert snaps[-1].row_estimate == 1
        assert snaps[-1].exact is False
        missed = port.estimate_table_rows(ENTITY_DATA_SCHEMA, [entity.table_name])
        assert entity.table_name not in missed
    finally:
        from backend.core.config import reset_settings_cache
        from backend.entity.entity_db import get_entity_engine, reset_entity_engine

        with get_entity_engine().begin() as conn:
            conn.execute(
                text(
                    f"DROP TABLE IF EXISTS {qualified_table(ENTITY_DATA_SCHEMA, physical)}"
                )
            )
        reset_entity_engine()
        reset_settings_cache()
