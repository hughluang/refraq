"""Entity Data API integration tests against a real Postgres head table.

Each test runs on a throwaway bootstrapped entity database: writes use the owner
pool, reads use the ``refraq_reader`` pool through the seeded profile views.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.entity.table_name import compose_physical_table_name as compose_physical
from backend.entity.records import AttributeRecord, attribute_to_dict
from backend.tests.entity_access_oracle import prepare_legacy_entity
from backend.entity.table_port import PostgresEntityTablePort
from backend.tests.entity_pg import bootstrapped_entity_database

pytestmark = pytest.mark.integration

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


@pytest.fixture()
def data_client(monkeypatch: pytest.MonkeyPatch):
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")
    with bootstrapped_entity_database(_MAINTENANCE_DATABASE_URL, "refraq_edata") as urls:
        yield from _serve(monkeypatch, urls)


def _serve(monkeypatch: pytest.MonkeyPatch, urls):
    os.environ["REFRAQ_STORE_BACKEND"] = "memory"
    os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
    os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("REDIS_URL", None)
    os.environ.setdefault("CELERY_BROKER_URL", "memory://")

    monkeypatch.setenv("ENTITY_DATABASE_URL", urls.owner_url)
    monkeypatch.setenv("ENTITY_READER_DATABASE_URL", urls.reader_url)
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")

    from backend.core.config import get_settings, reset_settings_cache
    from backend.entity.access import enforce
    from backend.entity.entity_db import (
        get_entity_engine,
        get_entity_reader_engine,
        reset_entity_engine,
    )
    from backend.entity.data import sql as data_sql
    from backend.admin.roles import create_role, seed_roles
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
    from backend.entity.store import get_entity_store, reset_entity_store
    from backend.entity.table_port import bind_entity_table_port
    from backend.main import app

    reset_settings_cache()
    reset_entity_engine()
    reset_entity_store()
    monkeypatch.setattr(data_sql, "require_entity_capacity", get_entity_engine)
    monkeypatch.setattr(data_sql, "require_entity_reader_capacity", get_entity_reader_engine)
    signing = get_settings().model_copy(update={"store_backend": "persistent"})
    monkeypatch.setattr(enforce, "get_settings", lambda: signing)
    bind_entity_table_port(PostgresEntityTablePort())

    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(admin.id,),
        status="active",
    )
    reader = create_role(
        roles,
        key="data_reader",
        name="Data reader",
        permissions=["console:access", "entity:data_read", "tokens:write"],
    )
    get_user_store().create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password("secret"),
        role_ids=(reader.id,),
        status="active",
    )

    stem = f"mat_{uuid.uuid4().hex[:10]}"
    version_id = new_version_id()
    physical, _ = compose_physical(stem, 1, version_id)
    attrs = [
        AttributeRecord(
            name="sku",
            type="string",
            required=True,
            unique=True,
            max_length=32,
        ),
        AttributeRecord(name="qty", type="integer", required=False),
        AttributeRecord(name="flag", type="boolean"),
        AttributeRecord(name="note", type="text"),
    ]
    now = datetime.now(timezone.utc)
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=stem,
        name="Material",
        description="Stock",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=version_id,
        entity_id=entity.id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)

    port = PostgresEntityTablePort()
    schema = "entity_data"
    port.create_physical_table(schema, physical, attrs)
    port.swap_stem_view(schema, stem, physical=physical, expected_target=None)
    prepare_legacy_entity(entity.id)

    try:
        with TestClient(app) as client:
            login = client.post(
                "/auth/login", json={"account": "admin", "password": "secret"}
            )
            assert login.status_code == 200, login.text
            yield client, stem, physical, entity.id
    finally:
        reset_entity_engine()
        reset_entity_store()
        reset_settings_cache()


def test_keyset_continues_without_projecting_row_id(data_client) -> None:
    client, stem, _, _ = data_client
    base = f"/data/v1/entities/{stem}"
    created = client.post(
        f"{base}/create-many",
        json={"items": [{"values": {"sku": sku}} for sku in ("A", "B")]},
    )
    assert created.status_code == 201, created.text
    first_id = created.json()["rows"][0]["row_id"]
    for after, sku, expected_next in [(None, "A", first_id), (first_id, "B", None)]:
        response = client.post(
            f"{base}/query",
            json={"fields": ["sku"], "limit": 1, "after_row_id": after},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {
            "items": [{"sku": sku}],
            "limit": 1,
            "next_after_row_id": expected_next,
        }


def test_large_pages_follow_live_parameter_and_internal_read_limit(data_client) -> None:
    from backend.admin.system_parameters import reset_parameter, set_parameter
    from backend.admin.user_store import get_user_store
    from backend.entity.entity_db import get_entity_engine
    from backend.entity.errors import EntityRowLimitExceeded
    from backend.entity.rows import read_rows

    client, stem, physical, entity_id = data_client
    with get_entity_engine().begin() as conn:
        conn.execute(text(
            f'INSERT INTO entity_data."{physical}" (sku, qty) '
            "SELECT 'SKU-' || i, i FROM generate_series(1, 650) AS i"
        ))
    url = f"/data/v1/entities/{stem}/query"
    assert client.post(url, json={"limit": 201}).status_code == 422
    set_parameter("entity_page_limit_max", 1000, actor_user_id=None)
    for limit in (201, 1000):
        response = client.post(
            url, json={"limit": limit, "offset": 10, "total_mode": "exact"}
        )
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == min(limit, 640)
        assert response.json()["total"] == 650
    assert client.post(url, json={"limit": 1001}).json()["detail"] == "limit must be <= 1000"
    seen = []
    after = None
    while True:
        page = client.post(url, json={"limit": 250, "after_row_id": after})
        assert page.status_code == 200, page.text
        body = page.json()
        seen.extend(item["row_id"] for item in body["items"])
        after = body["next_after_row_id"]
        if after is None:
            break
        assert after == body["items"][-1]["row_id"]
    assert seen == list(range(1, 651))
    filtered = client.post(url, json={"limit": 250, "after_row_id": 250,
        "filters": {"field": "qty", "op": "gte", "value": 300}})
    assert filtered.status_code == 200, filtered.text
    assert [row["row_id"] for row in filtered.json()["items"]] == list(range(300, 550))
    empty = client.post(url, json={"limit": 250, "after_row_id": 650})
    assert empty.json()["items"] == []
    assert empty.json()["next_after_row_id"] is None
    projection = client.post(url, json={"limit": 250, "offset": 250, "fields": ["sku"]})
    assert projection.status_code == 200, projection.text
    assert len(projection.json()["items"]) == 250
    assert projection.json()["items"][0] == {"sku": "SKU-251"}
    set_parameter("entity_page_limit_max", 50, actor_user_id=None)
    assert client.post(url, json={"limit": 201}).status_code == 422
    assert client.post(url, json={}).json()["limit"] == 50
    assert len(client.post(url, json={"limit": 1}).json()["items"]) == 1
    admin = get_user_store().get_by_account("admin")
    rows, total = read_rows(entity_id, filters=[], user=admin, limit=650)
    assert len(rows) == total == 650
    with pytest.raises(EntityRowLimitExceeded, match="Read returned more than 649 rows"):
        read_rows(entity_id, filters=[], user=admin, limit=649)
    reset_parameter("entity_page_limit_max", actor_user_id=None)
    assert client.post(url, json={"limit": 201}).json()["detail"] == "limit must be <= 200"


def test_create_get_update_delete_query_and_upsert(data_client) -> None:
    client, stem, _physical, entity_id = data_client

    # id path must not resolve on the data plane
    bad = client.post(f"/data/v1/entities/{entity_id}/create", json={"values": {"sku": "X"}})
    assert bad.status_code == 404
    assert bad.json()["code"] == "ENTITY_NOT_FOUND"

    schema = client.post(f"/data/v1/entities/{stem}/schema", json={})
    assert schema.status_code == 200
    attr_names = {item["name"] for item in schema.json()["attributes"]}

    created = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "A1", "qty": 3, "flag": True, "note": "n1"}},
    )
    assert created.status_code == 201, created.text
    row = created.json()["row"]
    assert set(row.keys()) - {"row_id"} == attr_names
    assert row["sku"] == "A1"
    row_id = row["row_id"]

    got = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": row_id})
    assert got.status_code == 200
    assert got.json()["row"]["sku"] == "A1"

    missing = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": 999999})
    assert missing.status_code == 404
    assert missing.json()["code"] == "ENTITY_ROW_NOT_FOUND"

    updated = client.post(
        f"/data/v1/entities/{stem}/update",
        json={"row_id": row_id, "values": {"qty": 9}},
    )
    assert updated.status_code == 200
    assert updated.json()["row"]["qty"] == 9

    conflict = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "A1", "flag": False}},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "ENTITY_ROW_CONFLICT"

    many = client.post(
        f"/data/v1/entities/{stem}/create-many",
        json={
            "items": [
                {"values": {"sku": "B1", "qty": 1, "flag": False}},
                {"values": {"sku": "B2", "qty": 2, "flag": None}},
            ]
        },
    )
    assert many.status_code == 201, many.text
    rows = many.json()["rows"]
    assert [item["sku"] for item in rows] == ["B1", "B2"]

    empty_many = client.post(f"/data/v1/entities/{stem}/create-many", json={"items": []})
    assert empty_many.status_code == 422
    assert empty_many.json()["code"] == "REQUEST_INVALID"

    dup_many = client.post(
        f"/data/v1/entities/{stem}/create-many",
        json={
            "items": [
                {"values": {"sku": "C1", "flag": True}},
                {"values": {"sku": "C1", "flag": False}},
            ]
        },
    )
    assert dup_many.status_code == 409

    offset = client.post(
        f"/data/v1/entities/{stem}/query",
        json={
            "filters": {"field": "sku", "op": "eq", "value": "A1"},
            "total_mode": "exact",
        },
    )
    assert offset.status_code == 200
    page = offset.json()
    assert page["total"] == 1
    assert page["items"][0]["sku"] == "A1"
    assert "offset" in page

    no_total = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"include_total": True, "limit": 1},
    )
    assert no_total.status_code == 200
    assert no_total.json()["total"] is None
    assert no_total.json()["has_more"] is True
    assert len(no_total.json()["items"]) == 1

    estimated = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"total_mode": "estimated", "limit": 1},
    )
    assert estimated.status_code == 200, estimated.text
    assert estimated.json()["items"] == no_total.json()["items"]
    assert estimated.json()["total"] is None
    assert estimated.json()["has_more"] is True
    assert isinstance(estimated.json()["estimated_total"], int)

    keyset = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"after_row_id": None, "limit": 1},
    )
    assert keyset.status_code == 200
    kpage = keyset.json()
    assert "next_after_row_id" in kpage
    assert "total" not in kpage
    assert len(kpage["items"]) == 1

    mixed = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"after_row_id": 1, "offset": 0},
    )
    assert mixed.status_code == 422

    cursor = client.post(f"/data/v1/entities/{stem}/query", json={"cursor": "x"})
    assert cursor.status_code == 422

    ne = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"filters": {"field": "sku", "op": "ne", "value": "A1"}},
    )
    assert ne.status_code == 200
    assert all(item["sku"] != "A1" for item in ne.json()["items"])

    contains = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"filters": {"field": "note", "op": "contains", "value": "n"}},
    )
    assert contains.status_code == 200

    updated_where = client.post(
        f"/data/v1/entities/{stem}/update-where",
        json={
            "filters": {"field": "sku", "op": "eq", "value": "B1"},
            "set": {"qty": 42},
        },
    )
    assert updated_where.status_code == 200
    assert updated_where.json()["affected"] == 1

    empty_filter = client.post(
        f"/data/v1/entities/{stem}/delete-where",
        json={"filters": {"all": []}},
    )
    assert empty_filter.status_code == 422
    assert empty_filter.json()["code"] == "ENTITY_ROW_INVALID"

    upsert_new = client.post(
        f"/data/v1/entities/{stem}/upsert",
        json={"key": "sku", "values": {"sku": "U1", "qty": 5, "flag": True}},
    )
    assert upsert_new.status_code == 201
    upsert_upd = client.post(
        f"/data/v1/entities/{stem}/upsert",
        json={"key": "sku", "values": {"sku": "U1", "qty": 7, "flag": True}},
    )
    assert upsert_upd.status_code == 200
    assert upsert_upd.json()["row"]["qty"] == 7

    deleted = client.post(f"/data/v1/entities/{stem}/delete", json={"row_id": row_id})
    assert deleted.status_code == 204
    assert client.post(f"/data/v1/entities/{stem}/get", json={"row_id": row_id}).status_code == 404


def test_last_and_previous_pages_use_offset_from_total(data_client) -> None:
    client, stem, _physical, _entity_id = data_client
    created = client.post(
        f"/data/v1/entities/{stem}/create-many",
        json={
            "items": [
                {"values": {"sku": f"P{index}", "flag": True}} for index in range(1, 6)
            ]
        },
    )
    assert created.status_code == 201, created.text

    listed = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"limit": 50, "offset": 0, "total_mode": "exact"},
    )
    assert listed.status_code == 200, listed.text
    page = listed.json()
    ordered = [item["sku"] for item in page["items"]]
    total = page["total"]
    assert total == 5
    limit = 2
    page_count = (total + limit - 1) // limit
    last_offset = (page_count - 1) * limit
    previous_offset = (page_count - 2) * limit

    last = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"limit": limit, "offset": last_offset, "total_mode": "exact"},
    )
    assert last.status_code == 200, last.text
    assert last.json()["offset"] == last_offset
    assert last.json()["total"] == total
    assert [item["sku"] for item in last.json()["items"]] == ordered[
        last_offset : last_offset + limit
    ]

    previous = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"limit": limit, "offset": previous_offset},
    )
    assert previous.status_code == 200, previous.text
    assert [item["sku"] for item in previous.json()["items"]] == ordered[
        previous_offset : previous_offset + limit
    ]

    deep = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"limit": limit, "offset": 10001, "total_mode": "exact"},
    )
    assert deep.status_code == 200, deep.text
    assert deep.json()["items"] == []
    assert deep.json()["total"] == total
    assert deep.json()["offset"] == 10001


def test_offset_sort_applies_to_the_filtered_set_before_paging(data_client) -> None:
    client, stem, _, _ = data_client
    items = [
        {"values": {"sku": sku, "qty": qty, "flag": flag}}
        for sku, qty, flag in [
            ("empty", None, True), ("first ten", 10, True), ("two", 2, True),
            ("second ten", 10, True), ("excluded", 100, False),
        ]
    ]
    created = client.post(f"/data/v1/entities/{stem}/create-many", json={"items": items})
    assert created.status_code == 201, created.text
    query = {
        "filters": {"field": "flag", "op": "eq", "value": True},
        "fields": ["sku"],
        "limit": 2,
        "total_mode": "exact",
    }
    for direction, expected in [
        ("asc", ["two", "first ten", "second ten", "empty"]),
        ("desc", ["first ten", "second ten", "two", "empty"]),
    ]:
        for offset in [0, 2]:
            response = client.post(f"/data/v1/entities/{stem}/query", json={
                **query, "sort": {"field": "qty", "direction": direction}, "offset": offset,
            })
            assert response.status_code == 200, response.text
            assert response.json() == {
                "items": [{"sku": name} for name in expected[offset:offset + 2]],
                "limit": 2,
                "offset": offset,
                "total": 4,
                "has_more": offset + 2 < 4,
            }

    reverse_ids = client.post(f"/data/v1/entities/{stem}/query", json={
        **query, "sort": {"field": "row_id", "direction": "desc"},
    })
    assert reverse_ids.status_code == 200, reverse_ids.text
    assert reverse_ids.json()["items"] == [{"sku": "second ten"}, {"sku": "two"}]


def test_business_key_addressing_reference_and_upsert_default(data_client) -> None:
    client, _stem, _physical, _entity_id = data_client
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
    from backend.entity.store import get_entity_store
    from backend.entity.table_port import PostgresEntityTablePort

    now = datetime.now(timezone.utc)
    supplier_id = new_entity_id()
    supplier_version = new_version_id()
    supplier_stem = f"sup_{uuid.uuid4().hex[:10]}"
    supplier_physical, _ = compose_physical(supplier_stem, 1, supplier_version)
    supplier_attrs = [
        AttributeRecord(
            name="code",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=16,
        )
    ]
    material_stem = f"lnk_{uuid.uuid4().hex[:10]}"
    material_version = new_version_id()
    material_physical, _ = compose_physical(material_stem, 1, material_version)
    material_id = new_entity_id()
    material_attrs = [
        AttributeRecord(
            name="sku",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(
            name="supplier_code",
            type="reference",
            required=False,
            target_entity_id=supplier_id,
            reference_key_type="string",
            reference_max_length=16,
        ),
    ]
    store = get_entity_store()
    store.create_entity(
        BusinessEntityRecord(
            id=supplier_id,
            table_name=supplier_stem,
            name="Supplier",
            description="Party",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=supplier_version,
            entity_id=supplier_id,
            version=1,
            attributes=list(supplier_attrs),
            materialized_attributes=[
                attribute_to_dict(item) for item in supplier_attrs
            ],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        ),
    )
    store.create_entity(
        BusinessEntityRecord(
            id=material_id,
            table_name=material_stem,
            name="Linked",
            description="Has a reference",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=material_version,
            entity_id=material_id,
            version=1,
            attributes=list(material_attrs),
            materialized_attributes=[
                attribute_to_dict(item) for item in material_attrs
            ],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            reference_snapshots={
                "supplier_code": {
                    "attribute": "code",
                    "type": "string",
                    "max_length": 16,
                }
            },
            created_at=now,
            updated_at=now,
        ),
    )
    port = PostgresEntityTablePort()
    port.create_physical_table("entity_data", supplier_physical, supplier_attrs)
    port.swap_stem_view(
        "entity_data", supplier_stem, physical=supplier_physical, expected_target=None
    )
    port.create_physical_table("entity_data", material_physical, material_attrs)
    port.swap_stem_view(
        "entity_data", material_stem, physical=material_physical, expected_target=None
    )
    prepare_legacy_entity(supplier_id)
    prepare_legacy_entity(material_id)

    created = client.post(
        f"/data/v1/entities/{material_stem}/create",
        json={"values": {"sku": "M1", "supplier_code": "S1"}},
    )
    assert created.status_code == 201, created.text
    assert created.json()["row"]["supplier_code"] == "S1"

    by_key = client.post(
        f"/data/v1/entities/{material_stem}/get", json={"business_key": "M1"}
    )
    assert by_key.status_code == 200, by_key.text
    assert by_key.json()["row"]["sku"] == "M1"

    blocked = client.post(
        f"/data/v1/entities/{material_stem}/update",
        json={"business_key": "M1", "values": {"sku": "M2"}},
    )
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "ENTITY_ROW_INVALID"

    contains = client.post(
        f"/data/v1/entities/{material_stem}/query",
        json={
            "filters": {
                "field": "supplier_code",
                "op": "contains",
                "value": "S",
            },
            "total_mode": "exact",
        },
    )
    assert contains.status_code == 200, contains.text
    assert contains.json()["total"] == 1

    blank_match = client.post(
        f"/data/v1/entities/{material_stem}/query",
        json={
            "filters": {"field": "sku", "op": "eq", "value": ""},
            "total_mode": "exact",
        },
    )
    assert blank_match.status_code == 200, blank_match.text
    assert blank_match.json()["total"] == 0

    upserted = client.post(
        f"/data/v1/entities/{material_stem}/upsert",
        json={"values": {"sku": "M1", "supplier_code": "S2"}},
    )
    assert upserted.status_code == 200, upserted.text
    assert upserted.json()["row"]["supplier_code"] == "S2"


def test_pat_data_read_can_schema_and_query(data_client) -> None:
    client, stem, _physical, _entity_id = data_client
    client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "P1", "qty": 1}},
    )
    client.post("/auth/logout")
    assert (
        client.post(
            "/auth/login", json={"account": "reader", "password": "secret"}
        ).status_code
        == 200
    )
    from datetime import timedelta

    from backend.core.time import format_instant, utc_now

    expires = format_instant(utc_now() + timedelta(days=1))
    tok = client.post("/tokens", json={"name": "data-pat", "expires_at": expires})
    assert tok.status_code == 201, tok.text
    secret = tok.json()["secret"]
    client.post("/auth/logout")

    headers = {"Authorization": f"Bearer {secret}"}
    schema = client.post(
        f"/data/v1/entities/{stem}/schema", json={}, headers=headers
    )
    assert schema.status_code == 200
    query = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"after_row_id": None, "limit": 10},
        headers=headers,
    )
    assert query.status_code == 200
    write = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "P2"}},
        headers=headers,
    )
    assert write.status_code == 403


def test_type_roundtrip_create_and_create_many(data_client) -> None:
    client, _stem, _physical, _entity_id = data_client
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.table_name import compose_physical_table_name as compose_physical
    from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
    from backend.entity.store import get_entity_store
    from backend.entity.table_port import PostgresEntityTablePort

    stem2 = f"rt_{uuid.uuid4().hex[:10]}"
    version_id = new_version_id()
    physical, _ = compose_physical(stem2, 1, version_id)
    attrs = [
        AttributeRecord(
            name="code", type="string", required=True, unique=True, max_length=16
        ),
        AttributeRecord(name="amount", type="decimal", precision=10, scale=2),
        AttributeRecord(name="ratio", type="number"),
        AttributeRecord(name="on_date", type="date"),
        AttributeRecord(name="at_time", type="time"),
        AttributeRecord(name="payload", type="json"),
    ]
    now = datetime.now(timezone.utc)
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=stem2,
        name="Roundtrip",
        description="Types",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=version_id,
        entity_id=entity.id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    port = PostgresEntityTablePort()
    port.create_physical_table("entity_data", physical, attrs)
    prepare_legacy_entity(entity.id)
    created = client.post(
        f"/data/v1/entities/{stem2}/create",
        json={
            "values": {
                "code": "R1",
                "amount": "12.50",
                "ratio": 1.5,
                "on_date": "2024-01-02",
                "at_time": "13:45:01",
                "payload": {"a": [1, True]},
            }
        },
    )
    assert created.status_code == 201, created.text
    row = created.json()["row"]
    assert row["amount"] == "12.50"
    assert row["ratio"] == 1.5
    assert row["on_date"] == "2024-01-02"
    assert row["at_time"].startswith("13:45:01")
    assert row["payload"] == {"a": [1, True]}

    many = client.post(
        f"/data/v1/entities/{stem2}/create-many",
        json={
            "items": [
                {"values": {"code": "R2", "amount": 3, "ratio": 0.25}},
                {"values": {"code": "R3", "payload": None}},
            ]
        },
    )
    assert many.status_code == 201, many.text
    assert [item["code"] for item in many.json()["rows"]] == ["R2", "R3"]


def test_reads_need_the_reader_role_and_a_signed_context(data_client) -> None:
    client, stem, _physical, entity_id = data_client
    from sqlalchemy.exc import ProgrammingError

    from backend.entity.access.store import get_access_store
    from backend.entity.entity_db import get_entity_engine, get_entity_reader_engine

    created = client.post(f"/data/v1/entities/{stem}/create", json={"values": {"sku": "V1"}})
    assert created.status_code == 201, created.text
    row_id = created.json()["row"]["row_id"]
    got = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": row_id})
    assert got.status_code == 200, got.text
    views = {item.view_name for item in get_access_store().bindings(entity_id)}
    assert views
    view = sorted(views)[0]
    with get_entity_engine().connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(f'SELECT 1 FROM "entity_access"."{view}"'))
    with get_entity_reader_engine().connect() as conn:
        for name in views:
            seen = conn.execute(text(f'SELECT count(*) FROM "entity_access"."{name}"'))
            assert seen.scalar_one() == 0


def test_masked_writer_never_sees_the_raw_value(data_client) -> None:
    client, stem, _physical, entity_id = data_client
    from backend.admin.roles import create_role
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import create_grant, create_profile, put_ladder
    from backend.tests.entity_access_oracle import rebuild_entity_views

    raw = "card-1234-5678"
    created = client.post(
        f"/data/v1/entities/{stem}/create", json={"values": {"sku": "M1", "note": raw}}
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["row"]["row_id"]

    role = create_role(
        get_role_store(),
        key="masked_writer",
        name="Masked writer",
        permissions=["console:access", "entity:data_read", "entity:data_write"],
    )
    masker = get_user_store().create_user(
        account="masker",
        display_name="Masker",
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    put_ladder(
        entity_id,
        ids["note"],
        [
            {"key": "clear", "mode": "clear"},
            {"key": "last4", "mode": {"type": "partial", "keep_first": 0, "keep_last": 4}},
        ],
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    profile = create_profile(
        entity_id,
        key="masked_note",
        name="Masked note",
        description=None,
        columns=[
            {"attribute_id": ids["sku"], "level": "clear"},
            {"attribute_id": ids["qty"], "level": "clear"},
            {"attribute_id": ids["flag"], "level": "clear"},
            {"attribute_id": ids["note"], "level": "last4"},
        ],
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": masker.id},
        profile_id=profile["profile"]["id"],
        row_rule=None,
        actions=["read", "write"],
        status="active",
        valid_until=None,
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)

    client.post("/auth/logout")
    login = client.post("/auth/login", json={"account": "masker", "password": "secret"})
    assert login.status_code == 200, login.text

    updated = client.post(
        f"/data/v1/entities/{stem}/update", json={"row_id": row_id, "values": {"qty": 5}}
    )
    assert updated.status_code == 200, updated.text
    row = updated.json()["row"]
    assert row["qty"] == 5
    assert row["note"] != raw
    assert row["note"].endswith("5678")
    assert raw not in updated.text
    got = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": row_id})
    assert got.status_code == 200, got.text
    assert raw not in got.text
    denied = client.post(
        f"/data/v1/entities/{stem}/update", json={"row_id": row_id, "values": {"note": "x"}}
    )
    assert denied.status_code == 403, denied.text


def test_partial_mask_on_a_string_column_returns_the_masked_value(data_client) -> None:
    client, stem, _physical, entity_id = data_client
    from backend.admin.roles import create_role
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import create_grant, create_profile, put_ladder
    from backend.tests.entity_access_oracle import rebuild_entity_views

    raw = "ABCDEFGH"
    created = client.post(f"/data/v1/entities/{stem}/create", json={"values": {"sku": raw}})
    assert created.status_code == 201, created.text
    row_id = created.json()["row"]["row_id"]

    role = create_role(
        get_role_store(),
        key="sku_masker",
        name="SKU masker",
        permissions=["console:access", "entity:data_read"],
    )
    masker = get_user_store().create_user(
        account="sku_masker",
        display_name="SKU masker",
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    put_ladder(
        entity_id,
        ids["sku"],
        [
            {"key": "clear", "mode": "clear"},
            {"key": "edges", "mode": {"type": "partial", "keep_first": 1, "keep_last": 1}},
        ],
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    profile = create_profile(
        entity_id,
        key="masked_sku",
        name="Masked sku",
        description=None,
        columns=[
            {"attribute_id": ids["sku"], "level": "edges"},
            {"attribute_id": ids["qty"], "level": "clear"},
            {"attribute_id": ids["flag"], "level": "clear"},
            {"attribute_id": ids["note"], "level": "clear"},
        ],
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": masker.id},
        profile_id=profile["profile"]["id"],
        row_rule=None,
        actions=["read"],
        status="active",
        valid_until=None,
        actor_user_id=masker.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)

    client.post("/auth/logout")
    login = client.post("/auth/login", json={"account": "sku_masker", "password": "secret"})
    assert login.status_code == 200, login.text
    queried = client.post(f"/data/v1/entities/{stem}/query", json={})
    assert queried.status_code == 200, queried.text
    item = next(row for row in queried.json()["items"] if row["row_id"] == row_id)
    assert item["sku"] == "A******H"
    assert raw not in queried.text


def test_writer_fence_is_shared_per_entity_and_released_on_commit(data_client) -> None:
    from sqlalchemy.exc import OperationalError

    from backend.entity.data import sql as data_sql
    from backend.entity.data.head import resolve_head
    from backend.entity.entity_db import get_entity_engine
    from backend.entity.write_fence import acquire_publish_fence

    _client, stem, _physical, entity_id = data_client
    target = resolve_head(stem, for_write=True)
    engine = get_entity_engine()
    with data_sql.entity_connection(target):
        with data_sql.entity_connection(target, pulse=lambda: 500):
            pass
        with pytest.raises(OperationalError) as blocked:
            with engine.begin() as publisher:
                publisher.execute(text("SET LOCAL lock_timeout = '200ms'"))
                acquire_publish_fence(publisher, "another_entity")
                acquire_publish_fence(publisher, entity_id)
        assert blocked.value.orig.sqlstate == "55P03"
    with engine.begin() as publisher:
        publisher.execute(text("SET LOCAL lock_timeout = '500ms'"))
        acquire_publish_fence(publisher, entity_id)


def test_write_rows_upsert_is_idempotent_and_channel_run_writes(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.channel.channel_run import set_dispatcher
    from backend.channel.runs import start_run
    from backend.channel.tasks import run_job
    from backend.entity.access.seed import ensure_system_grant
    from backend.entity.access.store import get_access_store
    from backend.tests.entity_access_oracle import rebuild_entity_views
    from backend.entity.lifecycle import latest_published_of
    from backend.entity.rows import read_rows, write_rows
    from backend.entity.store import get_entity_store
    from backend.jobs.store import get_job_store

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    first = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[{"sku": "RUN1", "qty": 2, "note": "keep"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert first.inserted == 1
    second = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[{"sku": "RUN1", "qty": 2, "note": "keep"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert second.unchanged == 1
    writes = [
        item for item in get_access_store().logs_for_entity(entity_id)
        if item.verb == "channel-write"
    ]
    assert sorted((item.row_count, item.unchanged_rows) for item in writes) == [
        (0, 1), (1, 0)
    ]
    rows, _total = read_rows(entity_id, filters=[], user=admin, limit=50)
    kept = next(row for row in rows if row["sku"] == "RUN1")
    assert kept["note"] == "keep"

    version = latest_published_of(get_entity_store().list_all_versions(entity_id))
    assert version is not None
    ensure_system_grant(entity_id, list(version.attributes))
    rebuild_entity_views(entity_id)

    from backend.channel.service import create_channel, save_draft

    created = create_channel(
        name="Fill",
        description=None,
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    graph = {
        "nodes": [
            {
                "id": "nd_trigger",
                "ref": "run_manually",
                "type": "trigger.manual",
                "name": "Run manually",
                "execution_order": 0,
                "config": {"payload": {}},
                "on_error": "stop",
                "retry": None,
            },
            {
                "id": "nd_write",
                "ref": "write_materials",
                "type": "write.entity",
                "name": "Write materials",
                "execution_order": 0,
                "config": {
                    "entity_id": entity_id,
                    "mode": "upsert",
                    "match_key": "sku",
                    "source": '[{"sku": "RUN2", "qty": 9, "note": "from-run"}]',
                    "mapping": [
                        {"attribute": "sku", "key": "sku"},
                        {"attribute": "qty", "key": "qty"},
                        {"attribute": "note", "key": "note"},
                    ],
                    "on_incompatible_head": "fail",
                },
                "on_error": "stop",
                "retry": None,
            },
        ],
        "edges": [
            {
                "id": "ed_1",
                "source": {"node_id": "nd_trigger", "port": "main"},
                "target": {"node_id": "nd_write", "port": "main"},
            }
        ],
        "settings": {"run_timeout_sec": None, "error_channel_id": None},
    }
    save_draft(
        channel_id=created.id,
        base_revision=created.draft_revision,
        graph=graph,
        actor_user_id=admin.id,
        actor_token_id=None,
    )

    previous = set_dispatcher(run_job)
    try:
        job, _record = start_run(
            channel_id=created.id,
            target="draft",
            ignore_checkpoints=False,
            actor=admin,
            actor_token_id=None,
        )
    finally:
        set_dispatcher(previous)
    finished = get_job_store().get(job.id)
    assert finished is not None
    assert finished.status == "succeeded", finished.error_summary
    rows, _total = read_rows(entity_id, filters=[], user=admin, limit=50)
    written = next(row for row in rows if row["sku"] == "RUN2")
    assert written["qty"] == 9
    assert written["note"] == "from-run"


def _publish_entity(attrs: list[AttributeRecord]) -> str:
    from backend.tests.entity_access_oracle import rebuild_entity_views
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
    from backend.entity.store import get_entity_store
    from backend.entity.table_port import PostgresEntityTablePort
    from backend.tests.entity_access_oracle import prepare_legacy_entity

    stem = f"mat_{uuid.uuid4().hex[:10]}"
    version_id = new_version_id()
    physical, _ = compose_physical(stem, 1, version_id)
    now = datetime.now(timezone.utc)
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=stem,
        name="Typed",
        description="Typed values",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=version_id,
        entity_id=entity.id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    port = PostgresEntityTablePort()
    port.create_physical_table("entity_data", physical, attrs)
    port.swap_stem_view("entity_data", stem, physical=physical, expected_target=None)
    prepare_legacy_entity(entity.id)
    rebuild_entity_views(entity.id)
    return entity.id


_TYPED_ROW = {
    "code": "A",
    "payload": {"n": 1, "ok": True},
    "when": "2020-01-02",
    "at": "13:05:00",
    "moment": "2020-01-02T13:05:00Z",
    "amount": "1.50",
}


def test_equal_json_date_time_timestamp_and_decimal_count_as_unchanged(data_client) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.rows import read_rows, write_rows

    entity_id = _publish_entity(
        [
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(name="payload", type="json"),
            AttributeRecord(name="when", type="date"),
            AttributeRecord(name="at", type="time"),
            AttributeRecord(name="moment", type="timestamp"),
            AttributeRecord(name="amount", type="decimal", precision=10, scale=2),
        ]
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    created = write_rows(
        entity_id,
        mode="upsert",
        match_key="code",
        rows=[dict(_TYPED_ROW)],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert created.inserted == 1
    again = write_rows(
        entity_id,
        mode="upsert",
        match_key="code",
        rows=[dict(_TYPED_ROW)],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (again.inserted, again.updated, again.unchanged, again.deleted, again.unmatched) == (
        0,
        0,
        1,
        0,
        0,
    )
    rows, _total = read_rows(entity_id, filters=[], user=admin, limit=10)
    stored = next(row for row in rows if row["code"] == "A")
    assert stored["payload"] == {"n": 1, "ok": True}
    assert stored["when"] == "2020-01-02"
    assert stored["at"] == "13:05:00"
    assert stored["moment"] == "2020-01-02T13:05:00Z"
    assert stored["amount"] == "1.50"


def test_chunk_iterator_matches_the_same_rows_as_a_list(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    rows = [
        {"sku": "C1", "qty": 1, "note": "a"},
        {"sku": "C2", "qty": 2, "note": "b"},
    ]
    listed = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=rows,
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (listed.inserted, listed.updated, listed.unchanged, listed.deleted, listed.unmatched) == (
        2,
        0,
        0,
        0,
        0,
    )
    chunked = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=iter([rows[:1], rows[1:]]),
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (chunked.inserted, chunked.updated, chunked.unchanged, chunked.deleted, chunked.unmatched) == (
        0,
        0,
        2,
        0,
        0,
    )
    changed = write_rows(
        entity_id,
        mode="update",
        match_key="sku",
        rows=iter([[{"sku": "C1", "qty": 9}], [{"sku": "GONE", "qty": 1}]]),
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (changed.inserted, changed.updated, changed.unchanged, changed.deleted, changed.unmatched) == (
        0,
        1,
        0,
        0,
        1,
    )
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    kept = next(row for row in stored if row["sku"] == "C1")
    assert kept["qty"] == 9
    assert kept["note"] == "a"
    removed = write_rows(
        entity_id,
        mode="delete",
        match_key="sku",
        rows=[{"sku": "C2"}, {"sku": "MISSING"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (removed.deleted, removed.unmatched) == (1, 1)
    empty = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (empty.inserted, empty.updated, empty.unchanged, empty.deleted, empty.unmatched) == (
        0,
        0,
        0,
        0,
        0,
    )
    cleared = write_rows(
        entity_id, mode="replace", match_key="sku", rows=iter([[], []]), user=admin
    )
    assert cleared.deleted == 1
    assert read_rows(entity_id, filters=[], user=admin, limit=20) == ([], 0)


def test_http_create_rejects_an_integer_decimal_string(data_client) -> None:
    client, stem, _physical, _entity_id = data_client
    created = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "NUM", "qty": "2021"}},
    )
    assert created.status_code == 422
    assert created.json()["code"] == "ENTITY_ROW_INVALID"
    assert "integer" in created.json()["detail"]


def test_channel_rows_accept_exact_integer_values(data_client) -> None:
    from decimal import Decimal

    from backend.admin.user_store import get_user_store
    from backend.entity.rows import read_rows, write_rows

    _client, _stem, _physical, entity_id = data_client
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    written = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[
            {"sku": "N1", "qty": Decimal("2021"), "note": "a"},
            {"sku": "N2", "qty": "2022", "note": "b"},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (written.inserted, written.updated) == (2, 0)
    matched, _total = read_rows(
        entity_id,
        filters={"field": "qty", "op": "eq", "value": "2021"},
        user=admin,
        limit=20,
    )
    assert [row["sku"] for row in matched] == ["N1"]
    assert matched[0]["qty"] == 2021


def test_bad_row_in_the_last_chunk_leaves_the_target_unchanged(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def chunks():
        yield [{"sku": "GOOD", "qty": 1, "note": "keep"}]
        yield [{"sku": "BAD", "qty": "nope", "note": "drop"}]

    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=chunks(),
            user=admin,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "invalid"
    assert raised.value.row_index == 1
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert [row["sku"] for row in stored] == []


def test_ordinal_pairs_keep_that_ord_and_roll_back(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def chunks():
        yield [(1, {"sku": "OK", "qty": 1, "note": "keep"})]
        yield [(7, {"sku": "BAD", "qty": "nope", "note": "drop"})]

    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=chunks(),
            user=admin,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "invalid"
    assert raised.value.row_index == 7
    assert "integer" in raised.value.message
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert [row["sku"] for row in stored] == []


def test_duplicate_match_key_reports_the_smallest_index_and_rolls_back(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def chunks():
        yield [{"sku": "DUP", "qty": 1, "note": "a"}, {"sku": "OTHER", "qty": 2, "note": "b"}]
        yield [{"sku": "DUP", "qty": 3, "note": "c"}]

    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=chunks(),
            user=admin,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "duplicate_key"
    assert raised.value.row_index == 0
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert stored == []


def test_create_of_an_existing_key_reports_that_row_and_rolls_back(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    write_rows(
        entity_id,
        mode="create",
        match_key="sku",
        rows=[{"sku": "OLD", "qty": 1, "note": "stay"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="create",
            match_key="sku",
            rows=[
                {"sku": "NEW", "qty": 2, "note": "no"},
                {"sku": "OLD", "qty": 3, "note": "no"},
            ],
            user=admin,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "key_exists"
    assert raised.value.row_index == 1
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert [row["sku"] for row in stored] == ["OLD"]
    assert stored[0]["note"] == "stay"


def test_null_unique_match_key_does_not_match_another_null(data_client) -> None:
    from typing import Literal

    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    entity_id = _publish_entity(
        [
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(
                name="tag",
                type="string",
                unique=True,
                max_length=32,
            ),
        ]
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def write(
        mode: Literal["upsert", "create", "update", "delete"],
        rows: list[dict[str, object]],
    ):
        return write_rows(
            entity_id,
            mode=mode,
            match_key="tag",
            rows=rows,
            user=admin,
            statement_timeout_ms=5000,
        )

    first = write("create", [{"code": "A", "tag": None}])
    second = write("create", [{"code": "B", "tag": None}])
    assert first.inserted == 1
    assert second.inserted == 1
    with pytest.raises(EntityRowWriteFailed) as raised:
        write("create", [{"code": "D", "tag": None}, {"code": "E", "tag": None}])
    assert raised.value.reason == "duplicate_key"
    assert raised.value.row_index == 0
    updated = write("update", [{"code": "Z", "tag": None}])
    assert (updated.updated, updated.unchanged, updated.unmatched) == (0, 0, 1)
    removed = write("delete", [{"tag": None}])
    assert (removed.deleted, removed.unmatched) == (0, 1)
    third = write("upsert", [{"code": "C", "tag": None}])
    assert (third.inserted, third.updated, third.unchanged, third.unmatched) == (
        1,
        0,
        0,
        0,
    )
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=10)
    assert sorted(row["code"] for row in stored) == ["A", "B", "C"]


def test_business_key_change_reports_that_row_and_rolls_back(data_client) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    entity_id = _publish_entity(
        [
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                max_length=32,
            ),
            AttributeRecord(
                name="sku",
                type="string",
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(name="note", type="text"),
        ]
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    write_rows(
        entity_id,
        mode="upsert",
        match_key="code",
        rows=[{"code": "1", "sku": "A", "note": "n"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="code",
            rows=[{"code": "1", "sku": "B", "note": "n"}],
            user=admin,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "business_key"
    assert raised.value.row_index == 0
    assert raised.value.attribute == "sku"
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=10)
    assert stored[0]["sku"] == "A"


def test_cancel_between_chunks_leaves_the_target_unchanged(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def chunks():
        yield [{"sku": "HOLD", "qty": 1, "note": "a"}]
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=chunks(),
            user=admin,
            statement_timeout_ms=5000,
        )
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert stored == []


def test_lock_timeout_mid_write_leaves_the_row_unchanged(data_client) -> None:
    _client, _stem, physical, entity_id = data_client
    from sqlalchemy import text

    from backend.admin.user_store import get_user_store
    from backend.entity.entity_db import get_entity_engine
    from backend.entity.rows import read_rows, write_rows

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[{"sku": "LOCK", "qty": 1, "note": "n"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    held = get_entity_engine().connect()
    transaction = held.begin()
    held.execute(
        text(f'SELECT "row_id" FROM "entity_data"."{physical}" WHERE "sku" = :sku FOR UPDATE'),
        {"sku": "LOCK"},
    )
    try:
        with pytest.raises(Exception):
            write_rows(
                entity_id,
                mode="update",
                match_key="sku",
                rows=[{"sku": "LOCK", "qty": 8, "note": "n"}],
                user=admin,
                pulse=lambda: 400,
            )
    finally:
        transaction.rollback()
        held.close()
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert next(row["qty"] for row in stored if row["sku"] == "LOCK") == 1


def _writer(entity_id: str, *, account: str, columns: list[dict[str, str]], row_rule):
    from backend.admin.roles import create_role
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.access.service import create_grant, create_profile
    from backend.tests.entity_access_oracle import rebuild_entity_views

    role = create_role(
        get_role_store(),
        key=account,
        name=account,
        permissions=["console:access", "entity:data_read", "entity:data_write"],
    )
    user = get_user_store().create_user(
        account=account,
        display_name=account,
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    profile = create_profile(
        entity_id,
        key=account,
        name=account,
        description=None,
        columns=columns,
        actor_user_id=user.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": user.id},
        profile_id=profile["profile"]["id"],
        row_rule=row_rule,
        actions=["read", "write"],
        status="active",
        valid_until=None,
        actor_user_id=user.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)
    return user


def test_column_outside_the_clear_grant_names_the_row_and_rolls_back(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import put_ladder
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    put_ladder(
        entity_id,
        ids["note"],
        [
            {"key": "clear", "mode": "clear"},
            {"key": "last4", "mode": {"type": "partial", "keep_first": 0, "keep_last": 4}},
        ],
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    writer = _writer(
        entity_id,
        account="narrow",
        columns=[
            {"attribute_id": ids["sku"], "level": "clear"},
            {"attribute_id": ids["qty"], "level": "clear"},
            {"attribute_id": ids["flag"], "level": "clear"},
            {"attribute_id": ids["note"], "level": "last4"},
        ],
        row_rule=None,
    )

    def chunks():
        yield [{"sku": "ALLOW", "qty": 1}]
        yield [{"sku": "DENY", "qty": 2, "note": "secret"}]

    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=chunks(),
            user=writer,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "column"
    assert raised.value.row_index == 1
    assert raised.value.attribute == "note"
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert stored == []


def test_failing_row_rule_names_the_row_and_rolls_back(data_client) -> None:
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    writer = _writer(
        entity_id,
        account="ruled",
        columns=[
            {"attribute_id": ids["sku"], "level": "clear"},
            {"attribute_id": ids["qty"], "level": "clear"},
            {"attribute_id": ids["flag"], "level": "clear"},
            {"attribute_id": ids["note"], "level": "clear"},
        ],
        row_rule={"lte": {"attr": ids["qty"], "value": 5}},
    )
    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=[
                {"sku": "OK", "qty": 1, "note": "a"},
                {"sku": "NO", "qty": 9, "note": "b"},
            ],
            user=writer,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "row_rule"
    assert raised.value.row_index == 1
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert stored == []


def test_one_grant_must_accept_every_written_row(data_client) -> None:
    """Two grants that each accept a different row do not authorize the write."""
    _client, _stem, _physical, entity_id = data_client
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import create_grant, create_profile
    from backend.tests.entity_access_oracle import rebuild_entity_views
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    columns = [
        {"attribute_id": ids["sku"], "level": "clear"},
        {"attribute_id": ids["qty"], "level": "clear"},
        {"attribute_id": ids["flag"], "level": "clear"},
        {"attribute_id": ids["note"], "level": "clear"},
    ]
    writer = _writer(
        entity_id,
        account="split_low",
        columns=columns,
        row_rule={"lte": {"attr": ids["qty"], "value": 5}},
    )
    high = create_profile(
        entity_id,
        key="split_high",
        name="split_high",
        description=None,
        columns=columns,
        actor_user_id=writer.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": writer.id},
        profile_id=high["profile"]["id"],
        row_rule={"gte": {"attr": ids["qty"], "value": 5}},
        actions=["read", "write"],
        status="active",
        valid_until=None,
        actor_user_id=writer.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)
    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="upsert",
            match_key="sku",
            rows=[
                {"sku": "LOW", "qty": 1, "note": "a"},
                {"sku": "HIGH", "qty": 9, "note": "b"},
            ],
            user=writer,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "row_rule"
    assert raised.value.row_index == 0
    stored, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert stored == []


def _arm_change_log(entity_id: str, physical: str, *, recording: bool) -> None:
    from backend.entity.change_log import (
        ChangeLogEffective,
        ensure_shared_relations,
        install_triggers,
        write_effective,
    )
    from backend.entity.entity_db import get_entity_engine

    with get_entity_engine().begin() as conn:
        ensure_shared_relations(conn)
        write_effective(
            conn,
            ChangeLogEffective(
                entity_id=entity_id,
                recording=recording,
                retention_days=None,
                applied_version_id=None,
            ),
        )
        install_triggers(conn, entity_id, [physical])


def _change_log(entity_id: str, attributes: list[AttributeRecord]):
    from backend.entity.change_log import list_entries
    from backend.entity.entity_db import get_entity_engine

    with get_entity_engine().begin() as conn:
        return list_entries(conn, entity_id, attributes)


_LOG_ATTRIBUTES = [
    AttributeRecord(
        name="sku",
        type="string",
        required=True,
        unique=True,
        max_length=32,
    ),
    AttributeRecord(name="qty", type="integer"),
    AttributeRecord(name="flag", type="boolean"),
    AttributeRecord(name="note", type="text"),
]


def test_entity_data_api_write_is_sourced_as_the_acting_user(data_client) -> None:
    client, stem, physical, entity_id = data_client
    from backend.admin.user_store import get_user_store

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    _arm_change_log(entity_id, physical, recording=True)
    created = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "LOG1", "qty": 1, "flag": True, "note": "n"}},
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["row"]["row_id"]
    updated = client.post(
        f"/data/v1/entities/{stem}/update",
        json={"row_id": row_id, "values": {"qty": 2}},
    )
    assert updated.status_code == 200, updated.text
    deleted = client.post(f"/data/v1/entities/{stem}/delete", json={"row_id": row_id})
    assert deleted.status_code == 204, deleted.text
    entries = _change_log(entity_id, _LOG_ATTRIBUTES)
    assert [(entry.operation, entry.source, entry.subject) for entry in entries] == [
        ("delete", "user", admin.id),
        ("update", "user", admin.id),
        ("insert", "user", admin.id),
    ]


def test_entity_data_api_skips_equal_updates_and_counts_changed_rows(data_client) -> None:
    client, stem, physical, entity_id = data_client
    from backend.admin.user_store import get_user_store

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    _arm_change_log(entity_id, physical, recording=True)

    def create(sku: str, qty: int) -> dict:
        response = client.post(
            f"/data/v1/entities/{stem}/create",
            json={"values": {"sku": sku, "qty": qty, "flag": True, "note": "n"}},
        )
        assert response.status_code == 201, response.text
        return response.json()["row"]

    first = create("EQ1", 1)
    create("EQ2", 1)
    create("EQ3", 4)
    before = _change_log(entity_id, _LOG_ATTRIBUTES)

    same = client.post(
        f"/data/v1/entities/{stem}/update",
        json={"row_id": first["row_id"], "values": {"qty": 1, "note": "n"}},
    )
    assert same.status_code == 200, same.text
    assert same.json()["row"]["row_id"] == first["row_id"]
    assert same.json()["row"]["qty"] == 1
    assert same.json()["row"]["note"] == "n"

    upsert_same = client.post(
        f"/data/v1/entities/{stem}/upsert",
        json={"key": "sku", "values": {"sku": "EQ1", "qty": 1, "flag": True, "note": "n"}},
    )
    assert upsert_same.status_code == 200, upsert_same.text
    assert upsert_same.json()["row"]["sku"] == "EQ1"
    assert upsert_same.json()["row"]["qty"] == 1
    assert _change_log(entity_id, _LOG_ATTRIBUTES) == before

    counted = client.post(
        f"/data/v1/entities/{stem}/update-where",
        json={
            "filters": {"field": "qty", "op": "gte", "value": 1},
            "set": {"qty": 1},
        },
    )
    assert counted.status_code == 200, counted.text
    assert counted.json()["affected"] == 1
    entries = _change_log(entity_id, _LOG_ATTRIBUTES)
    assert len(entries) == len(before) + 1
    assert entries[0].operation == "update"
    assert entries[0].source == "user"
    assert entries[0].subject == admin.id
    assert entries[0].after["sku"] == "EQ3"
    assert entries[0].after["qty"] == 1

    again = client.post(
        f"/data/v1/entities/{stem}/update-where",
        json={
            "filters": {"field": "qty", "op": "gte", "value": 1},
            "set": {"qty": 1},
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["affected"] == 0
    assert _change_log(entity_id, _LOG_ATTRIBUTES) == entries


def test_equal_typed_api_update_and_upsert_return_the_current_row(data_client) -> None:
    client, _stem, _physical, _entity_id = data_client
    from backend.entity.lifecycle import latest_published_of
    from backend.entity.store import get_entity_store

    attrs = [
        AttributeRecord(
            name="code",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(name="payload", type="json"),
        AttributeRecord(name="when", type="date"),
        AttributeRecord(name="at", type="time"),
        AttributeRecord(name="moment", type="timestamp"),
        AttributeRecord(name="amount", type="decimal", precision=10, scale=2),
    ]
    entity_id = _publish_entity(attrs)
    entity = get_entity_store().get_entity(entity_id)
    assert entity is not None
    version = latest_published_of(get_entity_store().list_all_versions(entity_id))
    assert version is not None
    physical, _comment = compose_physical(entity.table_name, version.version, version.id)
    _arm_change_log(entity_id, physical, recording=True)
    created = client.post(
        f"/data/v1/entities/{entity.table_name}/create",
        json={"values": dict(_TYPED_ROW)},
    )
    assert created.status_code == 201, created.text
    row = created.json()["row"]
    updated = client.post(
        f"/data/v1/entities/{entity.table_name}/update",
        json={
            "row_id": row["row_id"],
            "values": {key: value for key, value in _TYPED_ROW.items() if key != "code"},
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["row"] == row
    upserted = client.post(
        f"/data/v1/entities/{entity.table_name}/upsert",
        json={"values": dict(_TYPED_ROW)},
    )
    assert upserted.status_code == 200, upserted.text
    assert upserted.json()["row"] == row
    entries = _change_log(entity_id, attrs)
    assert [(entry.operation, entry.source) for entry in entries] == [("insert", "user")]

    nudged = client.post(
        f"/data/v1/entities/{entity.table_name}/update",
        json={
            "row_id": row["row_id"],
            "values": {"moment": "2020-01-02T13:05:00.500000Z"},
        },
    )
    assert nudged.status_code == 200, nudged.text
    from backend.entity.ddl import qualified_table
    from backend.entity.entity_db import get_entity_engine

    relation = qualified_table("entity_data", physical)
    with get_entity_engine().connect() as conn:
        stored_moment = conn.execute(
            text(f"SELECT moment FROM {relation} WHERE row_id = :row_id"),
            {"row_id": row["row_id"]},
        ).scalar_one()
    assert stored_moment.microsecond == 500000
    entries = _change_log(entity_id, attrs)
    assert [(entry.operation, entry.source) for entry in entries] == [
        ("update", "user"),
        ("insert", "user"),
    ]

    flipped = client.post(
        f"/data/v1/entities/{entity.table_name}/update",
        json={"row_id": row["row_id"], "values": {"payload": {"n": 1, "ok": 1}}},
    )
    assert flipped.status_code == 200, flipped.text
    with get_entity_engine().connect() as conn:
        stored_payload = conn.execute(
            text(f"SELECT payload FROM {relation} WHERE row_id = :row_id"),
            {"row_id": row["row_id"]},
        ).scalar_one()
    assert stored_payload == {"n": 1, "ok": 1}
    entries = _change_log(entity_id, attrs)
    assert [(entry.operation, entry.source) for entry in entries] == [
        ("update", "user"),
        ("update", "user"),
        ("insert", "user"),
    ]


def test_api_writes_append_nothing_when_recording_is_off(data_client) -> None:
    client, stem, physical, entity_id = data_client
    _arm_change_log(entity_id, physical, recording=False)
    created = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "OFF", "qty": 1, "flag": False}},
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["row"]["row_id"]
    updated = client.post(
        f"/data/v1/entities/{stem}/update",
        json={"row_id": row_id, "values": {"qty": 8}},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["row"]["qty"] == 8
    deleted = client.post(f"/data/v1/entities/{stem}/delete", json={"row_id": row_id})
    assert deleted.status_code == 204, deleted.text
    assert _change_log(entity_id, _LOG_ATTRIBUTES) == []


def test_get_and_query_rows_carry_withheld_on_a_multi_profile_shape(data_client) -> None:
    """A multi-profile shape adds ``__withheld``; a single profile does not.

    The low row is covered only by the profile that omits ``note``, so that
    cell is null and the marker names ``note``. The high row is covered by
    the profile that includes ``note``. ``fields`` and filters still reject
    the marker, and a field subset still carries it.
    """
    client, stem, _physical, entity_id = data_client
    from backend.admin.roles import create_role
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import create_grant, create_profile
    from backend.tests.entity_access_oracle import rebuild_entity_views

    admin_schema = client.post(f"/data/v1/entities/{stem}/schema", json={})
    assert admin_schema.status_code == 200, admin_schema.text
    assert admin_schema.json()["withheld_field"] is None

    high = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "HIGH", "qty": 10, "note": "shown-note"}},
    )
    assert high.status_code == 201, high.text
    assert "__withheld" not in high.json()["row"]
    high_id = high.json()["row"]["row_id"]
    low = client.post(
        f"/data/v1/entities/{stem}/create",
        json={"values": {"sku": "LOW", "qty": 1, "note": "secret-note"}},
    )
    assert low.status_code == 201, low.text
    low_id = low.json()["row"]["row_id"]

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    role = create_role(
        get_role_store(),
        key="combo_reader",
        name="Combo reader",
        permissions=["console:access", "entity:data_read"],
    )
    reader = get_user_store().create_user(
        account="combo",
        display_name="Combo",
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    full_columns = [
        {"attribute_id": ids["sku"], "level": "clear"},
        {"attribute_id": ids["qty"], "level": "clear"},
        {"attribute_id": ids["flag"], "level": "clear"},
        {"attribute_id": ids["note"], "level": "clear"},
    ]
    omitted_note = [
        column
        for column in full_columns
        if column["attribute_id"] != ids["note"]
    ]
    full = create_profile(
        entity_id,
        key="with_note",
        name="With note",
        description=None,
        columns=full_columns,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": reader.id},
        profile_id=full["profile"]["id"],
        row_rule={"gte": {"attr": ids["qty"], "value": 10}},
        actions=["read"],
        status="active",
        valid_until=None,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    partial = create_profile(
        entity_id,
        key="without_note",
        name="Without note",
        description=None,
        columns=omitted_note,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": reader.id},
        profile_id=partial["profile"]["id"],
        row_rule={"lt": {"attr": ids["qty"], "value": 10}},
        actions=["read"],
        status="active",
        valid_until=None,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)

    client.post("/auth/logout")
    login = client.post("/auth/login", json={"account": "combo", "password": "secret"})
    assert login.status_code == 200, login.text

    schema = client.post(f"/data/v1/entities/{stem}/schema", json={})
    assert schema.status_code == 200, schema.text
    assert schema.json()["withheld_field"] == "__withheld"
    note = next(item for item in schema.json()["attributes"] if item["name"] == "note")
    assert note["presentation"]["may_be_withheld"] is True

    got_high = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": high_id})
    assert got_high.status_code == 200, got_high.text
    assert got_high.json()["row"]["note"] == "shown-note"
    assert got_high.json()["row"]["__withheld"] == []

    got_low = client.post(f"/data/v1/entities/{stem}/get", json={"row_id": low_id})
    assert got_low.status_code == 200, got_low.text
    assert got_low.json()["row"]["note"] is None
    assert got_low.json()["row"]["__withheld"] == ["note"]
    assert "secret-note" not in got_low.text

    queried = client.post(f"/data/v1/entities/{stem}/query", json={})
    assert queried.status_code == 200, queried.text
    by_sku = {item["sku"]: item for item in queried.json()["items"]}
    assert by_sku["HIGH"]["note"] == "shown-note"
    assert by_sku["HIGH"]["__withheld"] == []
    assert by_sku["LOW"]["note"] is None
    assert by_sku["LOW"]["__withheld"] == ["note"]
    assert "secret-note" not in queried.text

    subset = client.post(f"/data/v1/entities/{stem}/query", json={"fields": ["sku"]})
    assert subset.status_code == 200, subset.text
    subset_by_sku = {item["sku"]: item for item in subset.json()["items"]}
    assert set(subset_by_sku["HIGH"]) == {"sku", "__withheld"}
    assert subset_by_sku["HIGH"]["__withheld"] == []
    assert set(subset_by_sku["LOW"]) == {"sku", "__withheld"}
    assert subset_by_sku["LOW"]["__withheld"] == ["note"]

    rejected_fields = client.post(
        f"/data/v1/entities/{stem}/query", json={"fields": ["__withheld"]}
    )
    assert rejected_fields.status_code == 422
    assert rejected_fields.json()["code"] == "ENTITY_ROW_INVALID"
    rejected_filter = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"filters": {"field": "__withheld", "op": "is_null"}},
    )
    assert rejected_filter.status_code == 422
    assert rejected_filter.json()["code"] == "ENTITY_ROW_INVALID"


def test_un_narrowed_combination_pages_the_most_revealing_level(data_client) -> None:
    """Two effective read grants page together, one level per covered row.

    The grants' row rules are disjoint except one overlap. A row covered by
    both takes the clearer level. A row covered by neither is absent.
    Narrowing to one identity reads only that identity's profile.
    """
    client, stem, _physical, entity_id = data_client
    from backend.admin.roles import create_role
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.access.service import create_grant, create_profile, put_ladder
    from backend.tests.entity_access_oracle import rebuild_entity_views

    for sku, qty, note in (
        ("ABCDWXYZ", 5, "secret-note-narrow"),
        ("BOTHCODE", 10, "shown-both"),
        ("WIDESKU1", 20, "shown-wide"),
        ("GONE0001", -1, "secret-gone"),
    ):
        response = client.post(
            f"/data/v1/entities/{stem}/create",
            json={"values": {"sku": sku, "qty": qty, "note": note}},
        )
        assert response.status_code == 201, response.text

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    role = create_role(
        get_role_store(),
        key="span_reader",
        name="Span reader",
        permissions=["console:access", "entity:data_read"],
    )
    reader = get_user_store().create_user(
        account="span",
        display_name="Span",
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    put_ladder(
        entity_id,
        ids["sku"],
        [
            {"key": "clear", "mode": "clear"},
            {"key": "last4", "mode": {"type": "partial", "keep_first": 0, "keep_last": 4}},
        ],
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    wide_columns = [
        {"attribute_id": ids["sku"], "level": "clear"},
        {"attribute_id": ids["qty"], "level": "clear"},
        {"attribute_id": ids["flag"], "level": "clear"},
        {"attribute_id": ids["note"], "level": "clear"},
    ]
    narrow_columns = [
        {"attribute_id": ids["sku"], "level": "last4"},
        {"attribute_id": ids["qty"], "level": "clear"},
        {"attribute_id": ids["flag"], "level": "clear"},
    ]
    wide = create_profile(
        entity_id,
        key="wide",
        name="Wide",
        description=None,
        columns=wide_columns,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "user", "id": reader.id},
        profile_id=wide["profile"]["id"],
        row_rule={"gte": {"attr": ids["qty"], "value": 10}},
        actions=["read"],
        status="active",
        valid_until=None,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)

    client.post("/auth/logout")
    login = client.post("/auth/login", json={"account": "span", "password": "secret"})
    assert login.status_code == 200, login.text
    alone = client.post(f"/data/v1/entities/{stem}/query", json={})
    assert alone.status_code == 200, alone.text
    alone_skus = {item["sku"] for item in alone.json()["items"]}
    assert alone_skus == {"BOTHCODE", "WIDESKU1"}
    assert "ABCDWXYZ" not in alone.text
    assert "secret-note-narrow" not in alone.text

    narrow = create_profile(
        entity_id,
        key="narrow",
        name="Narrow",
        description=None,
        columns=narrow_columns,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    create_grant(
        entity_id,
        subject={"type": "role", "id": role.id},
        profile_id=narrow["profile"]["id"],
        row_rule={
            "and": [
                {"gt": {"attr": ids["qty"], "value": 0}},
                {"lte": {"attr": ids["qty"], "value": 10}},
            ]
        },
        actions=["read"],
        status="active",
        valid_until=None,
        actor_user_id=reader.id,
        actor_token_id=None,
    )
    rebuild_entity_views(entity_id)

    queried = client.post(f"/data/v1/entities/{stem}/query", json={})
    assert queried.status_code == 200, queried.text
    by_qty = {item["qty"]: item for item in queried.json()["items"]}
    assert set(by_qty) == {5, 10, 20}
    assert by_qty[5]["sku"] == "****WXYZ"
    assert by_qty[5]["note"] is None
    assert by_qty[5]["__withheld"] == ["note"]
    assert "ABCDWXYZ" not in queried.text
    assert "secret-note-narrow" not in queried.text
    assert by_qty[20]["sku"] == "WIDESKU1"
    assert by_qty[20]["note"] == "shown-wide"
    assert by_qty[20]["__withheld"] == []
    assert by_qty[10]["sku"] == "BOTHCODE"
    assert by_qty[10]["note"] == "shown-both"
    assert by_qty[10]["__withheld"] == []
    assert "GONE0001" not in queried.text
    assert "secret-gone" not in queried.text

    sorted_notes = client.post(f"/data/v1/entities/{stem}/query", json={
        "sort": {"field": "note", "direction": "asc"}, "fields": ["qty"],
    })
    assert sorted_notes.status_code == 200, sorted_notes.text
    assert [row["qty"] for row in sorted_notes.json()["items"]] == [10, 20, 5]

    as_user = client.post(
        f"/data/v1/entities/{stem}/query", json={"narrow": {"type": "user"}}
    )
    assert as_user.status_code == 200, as_user.text
    user_rows = {item["sku"]: item for item in as_user.json()["items"]}
    assert set(user_rows) == {"BOTHCODE", "WIDESKU1"}
    assert user_rows["BOTHCODE"]["sku"] == "BOTHCODE"
    assert user_rows["BOTHCODE"]["note"] == "shown-both"
    assert "__withheld" not in user_rows["BOTHCODE"]
    assert "ABCDWXYZ" not in as_user.text

    as_role = client.post(
        f"/data/v1/entities/{stem}/query",
        json={"narrow": {"type": "role", "id": role.id}, "sort": {"field": "sku", "direction": "asc"}},
    )
    assert as_role.status_code == 200, as_role.text
    assert [item["sku"] for item in as_role.json()["items"]] == ["****CODE", "****WXYZ"]
    role_rows = {item["qty"]: item for item in as_role.json()["items"]}
    assert set(role_rows) == {5, 10}
    assert role_rows[5]["sku"] == "****WXYZ"
    assert role_rows[10]["sku"] == "****CODE"
    assert "note" not in role_rows[10]
    assert "__withheld" not in role_rows[10]
    assert "shown-both" not in as_role.text
    assert "WIDESKU1" not in as_role.text
    assert "ABCDWXYZ" not in as_role.text

    for field in ["note", "missing"]:
        invalid = client.post(f"/data/v1/entities/{stem}/query", json={
            "narrow": {"type": "role", "id": role.id}, "sort": {"field": field, "direction": "asc"},
        })
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "ENTITY_ROW_INVALID"
        assert invalid.json()["detail"] == f"Unknown sort field '{field}'"


def test_heterogeneous_partial_upsert_and_replace_preserve_omitted_and_clear_null(
    data_client,
) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.lifecycle import latest_published_of
    from backend.entity.rows import read_rows, write_rows
    from backend.entity.store import get_entity_store

    attrs = [
        AttributeRecord(
            name="sku",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(name="qty", type="integer"),
        AttributeRecord(name="note", type="text"),
        AttributeRecord(name="extra", type="text"),
    ]
    entity_id = _publish_entity(attrs)
    entity = get_entity_store().get_entity(entity_id)
    assert entity is not None
    version = latest_published_of(get_entity_store().list_all_versions(entity_id))
    assert version is not None
    physical, _ = compose_physical(entity.table_name, version.version, version.id)
    _arm_change_log(entity_id, physical, recording=True)
    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    seed = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[
            {"sku": "H1", "qty": 1, "note": "keep-1", "extra": "ex-1"},
            {"sku": "H2", "qty": 2, "note": "keep-2", "extra": "ex-2"},
            {"sku": "H3", "qty": 3, "note": "keep-3", "extra": "ex-3"},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (seed.inserted, seed.updated, seed.unchanged) == (3, 0, 0)

    upserted = write_rows(
        entity_id,
        mode="upsert",
        match_key="sku",
        rows=[
            {"sku": "H1", "qty": 1, "note": "keep-1", "extra": "ex-1"},
            {"sku": "H2", "qty": 20},
            {"sku": "H3", "note": None, "extra": "new-3"},
            {"sku": "H4", "qty": 4},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (
        upserted.inserted,
        upserted.updated,
        upserted.unchanged,
        upserted.deleted,
        upserted.unmatched,
    ) == (1, 2, 1, 0, 0)

    rows, _ = read_rows(entity_id, filters=None, user=admin, limit=20)
    by_sku = {row["sku"]: row for row in rows}
    assert by_sku["H1"] == {**by_sku["H1"], "qty": 1, "note": "keep-1", "extra": "ex-1"}
    assert by_sku["H2"] == {**by_sku["H2"], "qty": 20, "note": "keep-2", "extra": "ex-2"}
    assert by_sku["H3"] == {**by_sku["H3"], "qty": 3, "note": None, "extra": "new-3"}
    assert by_sku["H4"] == {**by_sku["H4"], "qty": 4, "note": None, "extra": None}

    entries = _change_log(entity_id, attrs)
    # 3 initial inserts + 1 insert (H4) + 2 updates (H2, H3); H1 was unchanged.
    assert len(entries) == 6
    assert sum(1 for entry in entries if entry.operation == "update") == 2

    replaced = write_rows(
        entity_id,
        mode="replace",
        match_key="sku",
        rows=[
            {"sku": "H1", "qty": 1, "note": "keep-1", "extra": "ex-1"},
            {"sku": "H2", "extra": None},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (
        replaced.inserted,
        replaced.updated,
        replaced.unchanged,
        replaced.deleted,
        replaced.unmatched,
    ) == (0, 1, 1, 2, 0)
    after_rows, _ = read_rows(entity_id, filters=None, user=admin, limit=20)
    after_by_sku = {row["sku"]: row for row in after_rows}
    assert set(after_by_sku) == {"H1", "H2"}
    assert after_by_sku["H2"]["qty"] == 20
    assert after_by_sku["H2"]["note"] == "keep-2"
    assert after_by_sku["H2"]["extra"] is None


def test_replace_nullable_unique_match_key_and_row_rule_delete(data_client) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.access.plan import load_head
    from backend.entity.errors import EntityRowWriteFailed
    from backend.entity.rows import read_rows, write_rows

    entity_id = _publish_entity(
        [
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(
                name="tag",
                type="string",
                unique=True,
                max_length=32,
            ),
            AttributeRecord(name="qty", type="integer"),
        ]
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    write_rows(
        entity_id,
        mode="create",
        match_key="tag",
        rows=[
            {"code": "A", "tag": "t1", "qty": 1},
            {"code": "B", "tag": None, "qty": 2},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    replaced = write_rows(
        entity_id,
        mode="replace",
        match_key="tag",
        rows=[{"code": "C", "tag": None, "qty": 3}],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert (
        replaced.inserted,
        replaced.updated,
        replaced.unchanged,
        replaced.deleted,
        replaced.unmatched,
    ) == (1, 0, 0, 2, 0)
    rows, _ = read_rows(entity_id, filters=None, user=admin, limit=20)
    assert [row["code"] for row in rows] == ["C"]

    ids = {attr.name: attr.attribute_id for attr in load_head(entity_id).attributes}
    writer = _writer(
        entity_id,
        account="rep_ruled",
        columns=[
            {"attribute_id": ids["code"], "level": "clear"},
            {"attribute_id": ids["tag"], "level": "clear"},
            {"attribute_id": ids["qty"], "level": "clear"},
        ],
        row_rule={"lte": {"attr": ids["qty"], "value": 5}},
    )
    write_rows(
        entity_id,
        mode="replace",
        match_key="code",
        rows=[
            {"code": "OK", "tag": "ok", "qty": 1},
            {"code": "LOCKED", "tag": "lk", "qty": 9},
        ],
        user=admin,
        statement_timeout_ms=5000,
    )
    with pytest.raises(EntityRowWriteFailed) as raised:
        write_rows(
            entity_id,
            mode="replace",
            match_key="code",
            rows=[{"code": "OK", "tag": "ok", "qty": 1}],
            user=writer,
            statement_timeout_ms=5000,
        )
    assert raised.value.reason == "row_rule"
    kept, _ = read_rows(entity_id, filters=None, user=admin, limit=20)
    assert sorted(row["code"] for row in kept) == ["LOCKED", "OK"]


def test_staged_write_explain_plans_avoid_subplan_seq_scans(data_client) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.data import sql as data_sql
    from backend.entity.data.head import resolve_head
    from backend.entity.entity_db import get_entity_engine
    from backend.entity.rows import write_rows
    from backend.entity.store import get_entity_store

    attrs = [
        AttributeRecord(
            name="sku",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(name="qty", type="integer"),
        AttributeRecord(name="note", type="text"),
        AttributeRecord(name="extra", type="text"),
    ]
    entity_id = _publish_entity(attrs)
    entity = get_entity_store().get_entity(entity_id)
    assert entity is not None
    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    n_rows = 1000
    seed_rows = [
        {"sku": f"S{i:05d}", "qty": i, "note": None, "extra": f"e{i}"}
        for i in range(n_rows)
    ]
    write_rows(
        entity_id,
        mode="create",
        match_key="sku",
        rows=seed_rows,
        user=admin,
        statement_timeout_ms=10000,
    )

    target = resolve_head(entity.table_name, for_write=True)
    columns = ["sku", "qty", "note", "extra"]

    def collect_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
        out = [node]
        for child in node.get("Plans") or []:
            out.extend(collect_nodes(child))
        return out

    with get_entity_engine().begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {target.qualified_table} "
                '("sku", "qty", "note", "extra") '
                "SELECT 'X' || lpad(g::text, 6, '0'), g, NULL, 'x' || g "
                "FROM generate_series(1, 20000) AS g"
            )
        )
        conn.execute(text(f"ANALYZE {target.qualified_table}"))
        stage = data_sql.create_write_stage(
            conn,
            [
                ("sku", "varchar(32)"),
                ("qty", "bigint"),
                ("note", "text"),
                ("extra", "text"),
            ],
        )
        data_sql.copy_write_stage(
            conn,
            stage,
            columns,
            [
                (i, ["sku", "qty", "note", "extra"], f"S{i:05d}", i, f"filled-{i}", f"e{i}")
                for i in range(n_rows)
            ],
        )

        def relation_names(node: dict[str, Any]) -> list[str]:
            names = [node["Relation Name"]] if node.get("Relation Name") else []
            for child in node.get("Plans") or []:
                names.extend(relation_names(child))
            return names

        def find_anti(node: dict[str, Any]) -> dict[str, Any] | None:
            if node.get("Join Type") == "Anti":
                return node
            for child in node.get("Plans") or []:
                found = find_anti(child)
                if found is not None:
                    return found
            return None

        uniform_present = {"sku": True, "qty": True, "note": True, "extra": True}
        uniform_sql = data_sql._staged_sql(
            target.qualified_table,
            stage,
            "upsert",
            "sku",
            columns,
            uniform_present,
            total=n_rows,
        )
        uniform_plan = conn.execute(text(f"EXPLAIN (FORMAT JSON) {uniform_sql}")).scalar_one()[0]["Plan"]
        uniform_nodes = collect_nodes(uniform_plan)
        assert not any(
            node.get("Node Type") in {"Hash Join", "Merge Join", "Nested Loop"}
            for node in uniform_nodes
        )
        assert not any(
            node.get("Parent Relationship") == "SubPlan"
            and str(node.get("Relation Name", "")).startswith("wstage_")
            for node in uniform_nodes
        )

        data_sql.analyze_write_stage(conn, stage, "sku")
        replace_sql = data_sql._staged_sql(
            target.qualified_table,
            stage,
            "replace",
            "sku",
            columns,
            uniform_present,
            total=n_rows,
        )
        replace_plan = conn.execute(text(f"EXPLAIN (FORMAT JSON) {replace_sql}")).scalar_one()[0]["Plan"]
        anti = find_anti(replace_plan)
        assert anti is not None
        assert anti.get("Node Type") == "Hash Join"
        inner = next(
            child
            for child in anti.get("Plans") or []
            if child.get("Parent Relationship") == "Inner"
        )
        inner_relations = relation_names(inner)
        assert any(name.startswith("wstage_") for name in inner_relations)
        assert target.physical_table not in inner_relations

        data_sql.index_write_stage(conn, stage, "sku")
        hetero_sql = data_sql._staged_sql(
            target.qualified_table,
            stage,
            "upsert",
            "sku",
            columns,
            {"sku": True, "qty": True, "note": False, "extra": False},
            total=n_rows,
        )
        hetero_plan = conn.execute(text(f"EXPLAIN (FORMAT JSON) {hetero_sql}")).scalar_one()[0]["Plan"]
        hetero_nodes = collect_nodes(hetero_plan)
        subplan_wstage_scans = [
            node
            for node in hetero_nodes
            if node.get("Relation Name", "").startswith("wstage_")
            and node.get("Parent Relationship") == "SubPlan"
        ]
        assert len(subplan_wstage_scans) <= 2
        assert all(node.get("Node Type") != "Seq Scan" for node in subplan_wstage_scans)
        conn.rollback()

