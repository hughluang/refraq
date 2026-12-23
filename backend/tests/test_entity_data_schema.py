"""Entity Data API schema discovery (memory metadata; no entity connection)."""

from __future__ import annotations

import os
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.pop("ENTITY_DATABASE_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.entity.attribute_type import resolve  # noqa: E402
from backend.entity.data.capabilities import (  # noqa: E402
    FILTER_DEPTH_MAX,
    FILTER_IN_VALUES_MAX,
    FILTER_LEAVES_MAX,
    PAGE_LIMIT_DEFAULT,
    ROW_WRITE_LIMIT,
    upsert_key_for,
)
from backend.entity.ids import new_entity_id, new_version_id  # noqa: E402
from backend.entity.data import sql as data_sql  # noqa: E402
from backend.entity.data.head import resolve_head  # noqa: E402
from backend.entity.errors import EntityPublishing  # noqa: E402
from backend.entity.lifecycle import PUBLISHED, PUBLISHING  # noqa: E402
from backend.entity.records import (  # noqa: E402
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.tests.entity_access_oracle import prepare_legacy_entity  # noqa: E402
from backend.entity.store import get_entity_store  # noqa: E402
from backend.main import app  # noqa: E402


@pytest.fixture()
def client() -> TestClient:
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
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "admin", "password": "secret"}
        )
        assert login.status_code == 200, login.text
        yield test_client


def _seed_serving(
    *,
    table_name: str = "material",
    attributes: list[AttributeRecord] | None = None,
    publishing: bool = False,
    deprecated: bool = False,
) -> BusinessEntityRecord:
    now = datetime.now(timezone.utc)
    attrs = attributes or [
        AttributeRecord(
            name="sku",
            type="string",
            required=True,
            unique=True,
            max_length=32,
        ),
        AttributeRecord(
            name="active",
            type="boolean",
            required=False,
            unique=True,
        ),
        AttributeRecord(name="note", type="text"),
    ]
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=table_name,
        name="Material",
        description="Stock material",
        deprecated_at=now if deprecated else None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    store = get_entity_store()
    store.create_entity(entity, version)
    prepare_legacy_entity(entity.id)
    if publishing:
        store.create_version(
            EntityVersionRecord(
                id=new_version_id(),
                entity_id=entity.id,
                version=2,
                attributes=list(attrs),
                materialized_attributes=[],
                publish_status=PUBLISHING,
                latest_reconcile_job_id=None,
                created_at=now,
                updated_at=now,
            )
        )
    return entity


def test_schema_returns_head_metadata_and_shared_limits(client: TestClient) -> None:
    _seed_serving()
    response = client.post("/data/v1/entities/material/schema", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity"]["table_name"] == "material"
    assert body["entity"]["writable"] is True
    assert "table_name" not in body["head"]
    assert body["row_id"]["type"] == "integer"
    assert body["row_id"]["operators"] == list(resolve("integer").operators)
    names = [item["name"] for item in body["attributes"]]
    assert names == ["sku", "active", "note"]
    by_name = {item["name"]: item for item in body["attributes"]}
    assert by_name["sku"]["operators"] == list(resolve("string").operators)
    assert by_name["sku"]["upsert_key"] is True
    assert by_name["active"]["upsert_key"] is True
    assert by_name["note"]["upsert_key"] is False
    assert body["limits"] == {
        "page_limit_default": PAGE_LIMIT_DEFAULT,
        "page_limit_max": 200,
        "filter_leaves_max": FILTER_LEAVES_MAX,
        "filter_depth_max": FILTER_DEPTH_MAX,
        "filter_in_values_max": FILTER_IN_VALUES_MAX,
        "row_write_max": ROW_WRITE_LIMIT,
    }


def test_schema_page_limit_changes_without_restart(client: TestClient) -> None:
    from backend.admin.system_parameters import reset_parameter, set_parameter

    _seed_serving()
    for value in (1000, 50, 10000):
        set_parameter("entity_page_limit_max", value, actor_user_id=None)
        response = client.post("/data/v1/entities/material/schema", json={})
        assert response.status_code == 200, response.text
        assert response.json()["limits"]["page_limit_max"] == value
        assert response.json()["limits"]["page_limit_default"] == 50
    reset_parameter("entity_page_limit_max", actor_user_id=None)
    assert client.post("/data/v1/entities/material/schema", json={}).json()["limits"]["page_limit_max"] == 200


@pytest.mark.parametrize("body", [{"limit": 1000}, {"limit": 1000, "after_row_id": None}])
def test_query_resolves_page_limit_once(client: TestClient, monkeypatch, body) -> None:
    from contextlib import nullcontext
    from unittest.mock import Mock

    from backend.admin.system_parameters import resolve_int, set_parameter
    from backend.entity.data import service

    _seed_serving()
    set_parameter("entity_page_limit_max", 1000, actor_user_id=None)
    resolver = Mock(wraps=resolve_int)
    monkeypatch.setattr(service, "resolve_int", resolver)
    monkeypatch.setattr(
        service.data_sql, "entity_read_connection", lambda ctx, *, lane="fast": nullcontext(None)
    )
    offset = Mock(return_value=([], None))
    keyset = Mock(return_value=([], None))
    monkeypatch.setattr(service.data_sql, "query_offset", offset)
    monkeypatch.setattr(service.data_sql, "query_keyset", keyset)

    response = client.post("/data/v1/entities/material/query", json=body)

    assert response.status_code == 200, response.text
    assert response.json()["limit"] == 1000
    resolver.assert_called_once_with("entity_page_limit_max")
    if "after_row_id" in body:
        assert keyset.call_args.kwargs["limit"] == 1000
    else:
        assert offset.call_args.kwargs["limit"] == 1001
        assert response.json()["has_more"] is False


def test_schema_resolves_page_limit_once(client: TestClient, monkeypatch) -> None:
    from unittest.mock import Mock

    from backend.admin.system_parameters import resolve_int, set_parameter
    from backend.entity.data import service

    _seed_serving()
    set_parameter("entity_page_limit_max", 1000, actor_user_id=None)
    resolver = Mock(wraps=resolve_int)
    monkeypatch.setattr(service, "resolve_int", resolver)

    response = client.post("/data/v1/entities/material/schema", json={})

    assert response.status_code == 200, response.text
    assert response.json()["limits"]["page_limit_max"] == 1000
    resolver.assert_called_once_with("entity_page_limit_max")


def test_schema_unknown_table_name_is_404(client: TestClient) -> None:
    response = client.post("/data/v1/entities/missing_table/schema", json={})
    assert response.status_code == 404
    assert response.json()["code"] == "ENTITY_NOT_FOUND"


def test_unknown_table_beats_bad_body_structure(client: TestClient) -> None:
    """Contract §10: table_name / lifecycle before request structure.

    Authenticated callers with data permissions must still get
    ENTITY_NOT_FOUND for an unregistered table_name even when the body
    would otherwise be REQUEST_INVALID.
    """
    cases = [
        ("/data/v1/entities/missing_table/schema", {"extra": 1}),
        ("/data/v1/entities/missing_table/create", {"cursor": True}),
        ("/data/v1/entities/missing_table/create-many", {"items": []}),
        ("/data/v1/entities/missing_table/get", {"row_id": "bad", "extra": 1}),
        ("/data/v1/entities/missing_table/update", {"filters": []}),
        ("/data/v1/entities/missing_table/delete", {"row_id": 0}),
        ("/data/v1/entities/missing_table/query", {"cursor": "x"}),
        ("/data/v1/entities/missing_table/update-where", {"set": {}}),
        ("/data/v1/entities/missing_table/delete-where", {"extra": True}),
        ("/data/v1/entities/missing_table/upsert", {"key": "", "values": {}}),
    ]
    for path, body in cases:
        response = client.post(path, json=body)
        assert response.status_code == 404, (path, response.text)
        assert response.json()["code"] == "ENTITY_NOT_FOUND", path


def test_schema_id_path_does_not_resolve(client: TestClient) -> None:
    entity = _seed_serving()
    response = client.post(f"/data/v1/entities/{entity.id}/schema", json={})
    assert response.status_code == 404
    assert response.json()["code"] == "ENTITY_NOT_FOUND"


def test_schema_non_post_is_405(client: TestClient) -> None:
    _seed_serving()
    assert client.get("/data/v1/entities/material/schema").status_code == 405


def test_schema_deprecated_and_not_serving(client: TestClient) -> None:
    _seed_serving(table_name="gone", deprecated=True)
    deprecated = client.post("/data/v1/entities/gone/schema", json={})
    assert deprecated.status_code == 422
    assert deprecated.json()["code"] == "ENTITY_DEPRECATED"
    assert deprecated.json()["detail"] == "A deprecated Business Entity is closed"

    now = datetime.now(timezone.utc)
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="draft_only",
        name="Draft",
        description="No head",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[],
        materialized_attributes=[],
        publish_status="unpublished",
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    missing = client.post("/data/v1/entities/draft_only/schema", json={})
    assert missing.status_code == 404
    assert missing.json()["code"] == "ENTITY_NOT_FOUND"


def test_missing_reference_snapshot_is_not_serving(client: TestClient) -> None:
    ref = AttributeRecord(
        name="supplier_id",
        type="reference",
        required=False,
        target_entity_id="ent_supplier",
    )
    _seed_serving(table_name="legacy_ref", attributes=[ref])
    for path, body in (
        ("/data/v1/entities/legacy_ref/schema", {}),
        ("/data/v1/entities/legacy_ref/create", {"values": {"supplier_id": 1}}),
        ("/data/v1/entities/legacy_ref/query", {}),
    ):
        response = client.post(path, json=body)
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "ENTITY_NOT_SERVING"


def test_blank_string_business_key_is_rejected(client: TestClient) -> None:
    key = AttributeRecord(
        name="code",
        type="string",
        required=True,
        unique=True,
        business_key=True,
        max_length=32,
    )
    _seed_serving(table_name="keyed", attributes=[key])
    for value in ("", "  "):
        created = client.post(
            "/data/v1/entities/keyed/create", json={"values": {"code": value}}
        )
        assert created.status_code == 422, created.text
        assert created.json()["code"] == "ENTITY_ROW_INVALID"
        upserted = client.post(
            "/data/v1/entities/keyed/upsert", json={"values": {"code": value}}
        )
        assert upserted.status_code == 422, upserted.text
        assert upserted.json()["code"] == "ENTITY_ROW_INVALID"
    located = client.post("/data/v1/entities/keyed/get", json={"business_key": ""})
    assert located.status_code == 422, located.text
    assert located.json()["code"] == "REQUEST_INVALID"

    from backend.entity.data.filters import compile_filters
    from backend.entity.data.head import HeadTarget
    from backend.entity.ddl import qualified_table

    stored = get_entity_store().get_entity_by_table_name("keyed")
    assert stored is not None
    version = get_entity_store().current_version(stored.id)
    assert version is not None
    compiled = compile_filters(
        {"field": "code", "op": "eq", "value": ""},
        HeadTarget(
            entity=stored,
            head=version,
            attributes=tuple(version.attributes),
            physical_table="keyed__v1__x",
            qualified_table=qualified_table("public", "keyed__v1__x"),
            writable=True,
        ),
    )
    assert compiled is not None
    assert "" in compiled.params.values()


def test_schema_publishing_sets_writable_false(client: TestClient) -> None:
    _seed_serving(publishing=True)
    response = client.post("/data/v1/entities/material/schema", json={})
    assert response.status_code == 200
    assert response.json()["entity"]["writable"] is False


def test_pending_recording_refuses_writes_until_applied(client: TestClient) -> None:
    entity = _seed_serving()
    store = get_entity_store()
    version = store.list_all_versions(entity.id)[0]
    pending = replace(version, change_log_enabled=True, change_log_policy="pending")
    store.save_version(pending)
    assert not resolve_head(entity.table_name, for_write=False).writable
    with pytest.raises(EntityPublishing):
        resolve_head(entity.table_name, for_write=True)
    store.save_version(replace(pending, change_log_policy="applied"))
    assert resolve_head(entity.table_name, for_write=True).writable
    store.save_version(replace(pending, change_log_enabled=False))
    assert resolve_head(entity.table_name, for_write=True).writable


@pytest.mark.parametrize("switch", ["publishing", "published", "pending"])
def test_writer_rechecks_head_after_transaction_lock(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, switch: str
) -> None:
    entity = _seed_serving()
    target = resolve_head(entity.table_name, for_write=True)
    store = get_entity_store()
    engine = Mock()
    conn = Mock()

    def switch_head(statement, params):
        assert "pg_advisory_xact_lock_shared" in str(statement)
        assert entity.id in params["key"]
        if switch == "pending":
            store.save_version(
                replace(target.head, change_log_enabled=True, change_log_policy="pending")
            )
        else:
            store.create_version(
                replace(target.head, id=new_version_id(), version=2, publish_status=switch)
            )

    conn.execute.side_effect = switch_head
    engine.begin.return_value = nullcontext(conn)
    monkeypatch.setattr(data_sql, "require_entity_capacity", lambda: engine)
    with pytest.raises(EntityPublishing):
        with data_sql.entity_connection(target):
            pytest.fail("DML must not start on an outdated or unrecorded head")
    conn.execute.assert_called_once()


def test_action_verbs_503_in_memory_without_entity_url(client: TestClient) -> None:
    _seed_serving()
    created = client.post(
        "/data/v1/entities/material/create",
        json={"values": {"sku": "A1", "active": True}},
    )
    assert created.status_code == 503
    assert created.json()["code"] == "PLATFORM_CAPACITY_EXCEEDED"
    assert created.headers.get("retry-after") == "1"


def test_data_permissions_not_implied_by_entity_read_write(
    client: TestClient,
) -> None:
    roles = get_role_store()
    writer = create_role(
        roles,
        key="def_writer",
        name="Definition writer",
        permissions=["console:access", "entity:read", "entity:write"],
    )
    get_user_store().create_user(
        account="defwriter",
        display_name="Def",
        password_hash=hash_password("secret"),
        role_ids=(writer.id,),
        status="active",
    )
    _seed_serving()
    client.post("/auth/logout")
    assert (
        client.post(
            "/auth/login", json={"account": "defwriter", "password": "secret"}
        ).status_code
        == 200
    )
    denied = client.post("/data/v1/entities/material/schema", json={})
    assert denied.status_code == 403
    assert denied.json()["code"] == "AUTH_FORBIDDEN"

    operator = roles.get_by_key("operator")
    assert operator is not None
    assert "entity:data_read" not in operator.permissions
    assert "entity:data_write" not in operator.permissions


def test_super_admin_has_data_permissions_via_catalog(client: TestClient) -> None:
    catalog = client.get("/permissions")
    assert catalog.status_code == 200
    keys = {item["key"] for item in catalog.json()["items"]}
    assert "entity:data_read" in keys
    assert "entity:data_write" in keys


def test_upsert_key_includes_boolean_excludes_number_json() -> None:
    assert upsert_key_for(
        AttributeRecord(name="flag", type="boolean", unique=True)
    )
    assert not upsert_key_for(
        AttributeRecord(name="n", type="number", unique=True)
    )
    assert not upsert_key_for(
        AttributeRecord(name="j", type="json", unique=True)
    )


def test_schema_dictionary_codes_writable_intersection(client: TestClient) -> None:
    from backend.entity.dictionaries.records import (
        DictionaryEntryRecord,
        DictionaryRecord,
    )
    from backend.entity.dictionaries.store import get_dictionary_store

    now = datetime.now(timezone.utc)
    dictionary = DictionaryRecord(
        id="dict_status",
        name="status_codes",
        display_name="Status",
        description=None,
        revision=1,
        deprecated_at=None,
        created_at=now,
        updated_at=now,
        entries=(
            DictionaryEntryRecord(code="open", label="Open", active=True, position=0),
            DictionaryEntryRecord(code="closed", label="Closed", active=False, position=1),
            DictionaryEntryRecord(code="hold", label="Hold", active=True, position=2),
        ),
    )
    get_dictionary_store().create(dictionary)
    attrs = [
        AttributeRecord(
            name="status",
            type="dictionary",
            required=True,
            dictionary_id=dictionary.id,
        )
    ]
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="ticket",
        name="Ticket",
        description="Ticket",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
        dictionary_snapshots={
            "status": {
                "dictionary_id": dictionary.id,
                "revision": 1,
                "codes": ["open", "closed"],
            }
        },
    )
    get_entity_store().create_entity(entity, version)
    prepare_legacy_entity(entity.id)
    response = client.post("/data/v1/entities/ticket/schema", json={})
    assert response.status_code == 200, response.text
    codes = {
        item["code"]: item["writable"]
        for item in response.json()["attributes"][0]["codes"]
    }
    assert codes == {"open": True, "closed": False}
    assert "hold" not in codes


def test_schema_names_business_key_and_reference_operators(client: TestClient) -> None:
    now = datetime.now(timezone.utc)
    supplier = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="supplier",
        name="Supplier",
        description="Party",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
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
    get_entity_store().create_entity(
        supplier,
        EntityVersionRecord(
            id=new_version_id(),
            entity_id=supplier.id,
            version=1,
            attributes=list(supplier_attrs),
            materialized_attributes=[attribute_to_dict(item) for item in supplier_attrs],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        ),
    )
    prepare_legacy_entity(supplier.id)
    ref = AttributeRecord(
        name="supplier_code",
        type="reference",
        required=False,
        target_entity_id=supplier.id,
    )
    sku = AttributeRecord(
        name="sku",
        type="string",
        required=True,
        unique=True,
        business_key=True,
        max_length=32,
    )
    linked = _seed_serving(table_name="linked", attributes=[sku, ref])
    version = get_entity_store().current_version(linked.id)
    assert version is not None
    version.reference_snapshots = {
        "supplier_code": {"attribute": "code", "type": "string", "max_length": 16}
    }
    get_entity_store().save_version(version)
    prepare_legacy_entity(linked.id)
    response = client.post("/data/v1/entities/linked/schema", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["business_key"] == "sku"
    by_name = {item["name"]: item for item in body["attributes"]}
    assert by_name["sku"]["business_key"] is True
    assert by_name["supplier_code"]["operators"] == list(resolve("string").operators)
    assert by_name["supplier_code"]["target"]["business_key"] == "code"

    both = client.post(
        "/data/v1/entities/linked/get",
        json={"row_id": 1, "business_key": "A"},
    )
    assert both.status_code == 422
    assert both.json()["code"] == "REQUEST_INVALID"
    neither = client.post("/data/v1/entities/linked/get", json={})
    assert neither.status_code == 422
    changed = client.post(
        "/data/v1/entities/linked/update",
        json={"row_id": 1, "values": {"sku": "B"}},
    )
    assert changed.status_code == 422
    assert changed.json()["code"] == "ENTITY_ROW_INVALID"
    default_key = client.post(
        "/data/v1/entities/linked/upsert",
        json={"values": {"qty": 1}},
    )
    assert default_key.status_code == 422
    assert default_key.json()["code"] == "ENTITY_ROW_INVALID"


def test_schema_reference_business_key_comes_from_snapshot(
    client: TestClient,
) -> None:
    now = datetime.now(timezone.utc)
    supplier = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="renamed_supplier",
        name="Supplier",
        description="Party",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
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
    get_entity_store().create_entity(
        supplier,
        EntityVersionRecord(
            id=new_version_id(),
            entity_id=supplier.id,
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
    prepare_legacy_entity(supplier.id)
    ref = AttributeRecord(
        name="supplier_code",
        type="reference",
        required=False,
        target_entity_id=supplier.id,
    )
    linked = _seed_serving(table_name="frozen_link", attributes=[ref])
    version = get_entity_store().current_version(linked.id)
    assert version is not None
    version.reference_snapshots = {
        "supplier_code": {
            "attribute": "legacy_code",
            "type": "string",
            "max_length": 16,
        }
    }
    get_entity_store().save_version(version)
    prepare_legacy_entity(linked.id)
    response = client.post("/data/v1/entities/frozen_link/schema", json={})
    assert response.status_code == 200, response.text
    by_name = {item["name"]: item for item in response.json()["attributes"]}
    assert by_name["supplier_code"]["target"]["business_key"] == "legacy_code"


def test_schema_hides_reference_target_without_a_read_grant(
    client: TestClient,
) -> None:
    """A reference target is null unless the caller has an effective read grant.

    ``entity:write`` does not make the target visible. Operators stay those of
    the snapshotted Business Key type.
    """
    now = datetime.now(timezone.utc)
    supplier = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="hidden_supplier",
        name="Hidden Supplier",
        description="Not granted",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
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
    get_entity_store().create_entity(
        supplier,
        EntityVersionRecord(
            id=new_version_id(),
            entity_id=supplier.id,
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
    roles = get_role_store()
    reader = create_role(
        roles,
        key="ref_reader",
        name="Reference reader",
        permissions=["console:access", "entity:data_read"],
    )
    writer = create_role(
        roles,
        key="ref_writer",
        name="Reference writer",
        permissions=["console:access", "entity:data_read", "entity:write"],
    )
    for role, account, display in (
        (reader, "refreader", "Reference reader"),
        (writer, "refwriter", "Reference writer"),
    ):
        get_user_store().create_user(
            account=account,
            display_name=display,
            password_hash=hash_password("secret"),
            role_ids=(role.id,),
            status="active",
        )
    ref = AttributeRecord(
        name="supplier_code",
        type="reference",
        required=False,
        target_entity_id=supplier.id,
    )
    sku = AttributeRecord(
        name="sku",
        type="string",
        required=True,
        unique=True,
        business_key=True,
        max_length=32,
    )
    linked = _seed_serving(table_name="hidden_link", attributes=[sku, ref])
    version = get_entity_store().current_version(linked.id)
    assert version is not None
    version.reference_snapshots = {
        "supplier_code": {"attribute": "code", "type": "string", "max_length": 16}
    }
    get_entity_store().save_version(version)
    prepare_legacy_entity(linked.id)
    string_operators = list(resolve("string").operators)
    for account in ("admin", "refreader", "refwriter"):
        client.post("/auth/logout")
        login = client.post(
            "/auth/login", json={"account": account, "password": "secret"}
        )
        assert login.status_code == 200, login.text
        response = client.post("/data/v1/entities/hidden_link/schema", json={})
        assert response.status_code == 200, response.text
        by_name = {item["name"]: item for item in response.json()["attributes"]}
        assert "target" in by_name["supplier_code"]
        assert by_name["supplier_code"]["target"] is None
        assert by_name["supplier_code"]["operators"] == string_operators


def test_schema_names_a_self_reference(client: TestClient) -> None:
    now = datetime.now(timezone.utc)
    entity_id = new_entity_id()
    sku = AttributeRecord(
        name="sku",
        type="string",
        required=True,
        unique=True,
        business_key=True,
        max_length=32,
    )
    ref = AttributeRecord(
        name="parent_sku",
        type="reference",
        required=False,
        target_entity_id=entity_id,
    )
    attrs = [sku, ref]
    entity = BusinessEntityRecord(
        id=entity_id,
        table_name="self_link",
        name="Self",
        description="Refers to itself",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity_id,
        version=1,
        attributes=list(attrs),
        materialized_attributes=[attribute_to_dict(item) for item in attrs],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    prepare_legacy_entity(entity.id)
    stored = get_entity_store().current_version(entity.id)
    assert stored is not None
    stored.reference_snapshots = {
        "parent_sku": {"attribute": "sku", "type": "string", "max_length": 32}
    }
    get_entity_store().save_version(stored)
    prepare_legacy_entity(entity.id)
    response = client.post("/data/v1/entities/self_link/schema", json={})
    assert response.status_code == 200, response.text
    by_name = {item["name"]: item for item in response.json()["attributes"]}
    assert by_name["parent_sku"]["target"] == {
        "entity_id": entity_id,
        "name": "Self",
        "table_name": "self_link",
        "business_key": "sku",
        "title_attribute": None,
    }
    assert by_name["parent_sku"]["operators"] == list(resolve("string").operators)


def test_reference_encoding_and_filters_follow_snapshot_type() -> None:
    from backend.entity.data.filters import compile_filters
    from backend.entity.data.head import HeadTarget
    from backend.entity.data.values import decode_row, encode_inbound
    from backend.entity.ddl import qualified_table

    now = datetime.now(timezone.utc)
    ref = AttributeRecord(
        name="supplier_code",
        type="reference",
        required=False,
        target_entity_id="ent_supplier",
    )
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="linked_values",
        name="Linked",
        description="Reference values",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    head = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[ref],
        materialized_attributes=[attribute_to_dict(ref)],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
        reference_snapshots={
            "supplier_code": {"attribute": "code", "type": "string", "max_length": 4}
        },
    )
    target = HeadTarget(
        entity=entity,
        head=head,
        attributes=(ref,),
        physical_table="linked_values__v1__x",
        qualified_table=qualified_table("public", "linked_values__v1__x"),
        writable=True,
    )
    assert encode_inbound(ref, "AB", target) == "AB"
    decoded = decode_row(["supplier_code"], ("AB",), target)
    assert decoded == {"supplier_code": "AB"}
    compiled = compile_filters(
        {"field": "supplier_code", "op": "contains", "value": "A"},
        target,
    )
    assert compiled is not None
    assert "ILIKE" in compiled.sql
    with pytest.raises(Exception):
        encode_inbound(ref, "ABCDE", target)

    integer_head = EntityVersionRecord(
        id=head.id,
        entity_id=entity.id,
        version=1,
        attributes=[ref],
        materialized_attributes=[attribute_to_dict(ref)],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
        reference_snapshots={
            "supplier_code": {"attribute": "num", "type": "integer"}
        },
    )
    integer_target = HeadTarget(
        entity=entity,
        head=integer_head,
        attributes=(ref,),
        physical_table=target.physical_table,
        qualified_table=target.qualified_table,
        writable=True,
    )
    assert encode_inbound(ref, 7, integer_target) == 7
    from backend.entity.errors import EntityRowInvalid

    with pytest.raises(EntityRowInvalid):
        compile_filters(
            {"field": "supplier_code", "op": "contains", "value": "7"},
            integer_target,
        )


def test_unauthenticated_schema_is_401() -> None:
    with TestClient(app) as anon:
        response = anon.post("/data/v1/entities/material/schema", json={})
        assert response.status_code == 401
