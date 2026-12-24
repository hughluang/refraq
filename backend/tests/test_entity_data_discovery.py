"""HTTP Entity Data API discovery, inbound references, dictionary codes, and OpenAPI."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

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
from backend.admin.subjects.service import add_member, create_group  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.core.time import format_instant, utc_now  # noqa: E402
from backend.domains.service import create_domain  # noqa: E402
from backend.domains.store import reset_domain_store  # noqa: E402
from backend.entity.access.records import GrantRecord, ProfileRecord  # noqa: E402
from backend.entity.access.store import get_access_store  # noqa: E402
from backend.tests.entity_access_oracle import rebuild_entity_views  # noqa: E402
from backend.entity.dictionaries.records import (  # noqa: E402
    DictionaryEntryRecord,
    DictionaryRecord,
)
from backend.entity.dictionaries.store import get_dictionary_store  # noqa: E402
from backend.entity.ids import (  # noqa: E402
    new_access_grant_id,
    new_access_profile_id,
    new_entity_id,
    new_version_id,
)
from backend.entity.lifecycle import PUBLISHED  # noqa: E402
from backend.entity.records import (  # noqa: E402
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.entity.store import get_entity_store  # noqa: E402
from backend.main import app  # noqa: E402
from backend.tags.api import replace_assignment  # noqa: E402
from backend.tags.store import reset_tag_store  # noqa: E402
from backend.tests.entity_access_oracle import prepare_legacy_entity  # noqa: E402
from backend.worker.app import celery_app  # noqa: E402

celery_app.conf.task_always_eager = True
celery_app.conf.task_eager_propagates = True

PASSWORD = "secret"


@pytest.fixture()
def client() -> TestClient:
    reset_tag_store()
    reset_domain_store()
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password(PASSWORD),
        role_ids=(admin.id,),
        status="active",
    )
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "admin", "password": PASSWORD}
        )
        assert login.status_code == 200, login.text
        yield test_client
    reset_tag_store()
    reset_domain_store()


def _create_pat_account(
    client: TestClient, account: str, permissions: list[str]
) -> tuple[str, str, str]:
    role = create_role(
        get_role_store(),
        key=account,
        name=account,
        permissions=permissions,
    )
    user = get_user_store().create_user(
        account=account,
        display_name=account,
        password_hash=hash_password(PASSWORD),
        role_ids=(role.id,),
        status="active",
    )
    login = client.post(
        "/auth/login", json={"account": account, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    expires = format_instant(utc_now() + timedelta(days=7))
    created = client.post(
        "/tokens", json={"name": f"{account}-pat", "expires_at": expires}
    )
    assert created.status_code == 201, created.text
    return created.json()["secret"], user.id, role.id


def _bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def _seed_entity(
    *,
    table_name: str,
    name: str,
    description: str = "Description",
    attributes: list[AttributeRecord],
    domain_id: str | None = None,
    title_attribute: str | None = None,
    publish: bool = True,
    deprecated: bool = False,
) -> BusinessEntityRecord:
    now = datetime.now(timezone.utc)
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name=table_name,
        name=name,
        description=description,
        deprecated_at=now if deprecated else None,
        created_at=now,
        updated_at=now,
        domain_id=domain_id,
        title_attribute=title_attribute,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=list(attributes),
        materialized_attributes=(
            [attribute_to_dict(item) for item in attributes] if publish else []
        ),
        publish_status=PUBLISHED if publish else "unpublished",
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    if publish:
        prepare_legacy_entity(entity.id)
    return entity


def _grant_read(
    entity_id: str,
    subject_type: str,
    subject_id: str,
    attr_names: list[str],
) -> None:
    now = datetime.now(timezone.utc)
    store = get_entity_store()
    versions = store.list_all_versions(entity_id)
    head = versions[-1]
    by_name = {
        attr.name: attr.attribute_id
        for attr in head.attributes
        if attr.attribute_id is not None
    }
    profile_id = new_access_profile_id()
    get_access_store().insert_profile(
        ProfileRecord(
            id=profile_id,
            entity_id=entity_id,
            key=f"p_{profile_id[-6:]}",
            name="Read",
            description=None,
            columns=[
                {"attribute_id": by_name[name], "level": "clear"}
                for name in attr_names
                if name in by_name
            ],
            created_at=now,
            updated_at=now,
        )
    )
    get_access_store().insert_grant(
        GrantRecord(
            id=new_access_grant_id(),
            entity_id=entity_id,
            subject_type=subject_type,
            subject_id=subject_id,
            profile_id=profile_id,
            row_rule=None,
            actions=["read"],
            status="active",
            valid_until=None,
            created_at=now,
            updated_at=now,
        )
    )
    rebuild_entity_views(entity_id)


def test_http_domains_and_entities_with_data_read_only(client: TestClient) -> None:
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    commerce = create_domain(
        name="Commerce",
        description="Sales",
        parent_id=None,
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    orders_dom = create_domain(
        name="Orders",
        description=None,
        parent_id=commerce.id,
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    secret_dom = create_domain(
        name="Secret",
        description=None,
        parent_id=None,
        actor_user_id=admin.id,
        actor_token_id=None,
    )

    sku = AttributeRecord(
        name="sku", type="string", required=True, unique=True, business_key=True, max_length=32
    )
    title = AttributeRecord(name="title", type="string", max_length=64)
    hidden_title = AttributeRecord(name="secret_name", type="string", max_length=64)

    ent_a = _seed_entity(
        table_name="dim_customer",
        name="Customer",
        description="Master customer",
        attributes=[sku, title],
        domain_id=commerce.id,
        title_attribute="title",
    )
    ent_b = _seed_entity(
        table_name="fact_order",
        name="Sales Order",
        description="Order header",
        attributes=[sku, hidden_title],
        domain_id=orders_dom.id,
        title_attribute="secret_name",
    )
    ent_uncat = _seed_entity(
        table_name="misc_item",
        name="Misc Item",
        description="Uncategorized item",
        attributes=[sku],
        domain_id=None,
    )
    _seed_entity(
        table_name="hidden_entity",
        name="Hidden",
        description="No grant",
        attributes=[sku],
        domain_id=secret_dom.id,
    )
    _seed_entity(
        table_name="draft_entity",
        name="Draft",
        description="Unpublished",
        attributes=[sku],
        domain_id=commerce.id,
        publish=False,
    )

    replace_assignment(
        kind="entity",
        subject_id=ent_b.id,
        base_revision=1,
        tag_ids=[],
        names=["VIP"],
        actor_user_id=admin.id,
        actor_token_id=None,
    )

    reader_pat, reader_id, reader_role_id = _create_pat_account(
        client,
        "data_only_reader",
        ["console:access", "tokens:write", "entity:data_read"],
    )
    no_perm_pat, _no_perm_id, _ = _create_pat_account(
        client, "no_perm", ["console:access", "tokens:write"]
    )
    empty_pat, _empty_id, _ = _create_pat_account(
        client, "empty_reader", ["console:access", "tokens:write", "entity:data_read"]
    )

    group = create_group(
        key="sales_grp",
        name="Sales",
        description=None,
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    add_member(group.id, reader_id, actor_user_id=admin.id, actor_token_id=None)

    _grant_read(ent_a.id, "user", reader_id, ["sku", "title"])
    # On ent_b, only sku is granted; secret_name is hidden so title_attribute must be null.
    _grant_read(ent_b.id, "role", reader_role_id, ["sku"])
    _grant_read(ent_uncat.id, "group", group.id, ["sku"])

    # Auth & permission checks run before body validation.
    client.cookies.clear()
    assert client.post("/data/v1/domains", json={"bad": 1}).status_code == 401
    assert (
        client.post(
            "/data/v1/domains", json={"bad": 1}, headers=_bearer(no_perm_pat)
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/data/v1/entities", json={"bad": 1}, headers=_bearer(no_perm_pat)
        ).status_code
        == 403
    )

    # Domains tree: counts only readable serving entities + uncategorized count.
    dom_res = client.post("/data/v1/domains", json={}, headers=_bearer(reader_pat))
    assert dom_res.status_code == 200, dom_res.text
    dom_body = dom_res.json()
    assert dom_body["uncategorized_entity_count"] == 1
    by_name = {item["name"]: item for item in dom_body["items"]}
    assert by_name["Commerce"]["direct_entity_count"] == 1
    assert by_name["Commerce"]["entity_count"] == 2
    assert by_name["Orders"]["direct_entity_count"] == 1
    assert by_name["Orders"]["entity_count"] == 1
    assert by_name["Secret"]["direct_entity_count"] == 0
    assert by_name["Secret"]["entity_count"] == 0

    # Entities list: all readable serving entities.
    list_res = client.post("/data/v1/entities", json={}, headers=_bearer(reader_pat))
    assert list_res.status_code == 200, list_res.text
    list_body = list_res.json()
    assert list_body["total"] == 3
    assert [i["table_name"] for i in list_body["items"]] == [
        "dim_customer",
        "fact_order",
        "misc_item",
    ]
    cust_item, order_item, _ = list_body["items"]
    assert cust_item["entity_id"] == ent_a.id
    assert cust_item["business_key"] == "sku"
    assert cust_item["title_attribute"] == "title"
    assert cust_item["domain"]["id"] == commerce.id
    assert order_item["title_attribute"] is None
    assert [t["name"] for t in order_item["tags"]] == ["VIP"]

    # Domain filter with and without subdomains.
    sub_res = client.post(
        "/data/v1/entities",
        json={"domain_id": commerce.id, "include_subdomains": True},
        headers=_bearer(reader_pat),
    )
    assert [i["table_name"] for i in sub_res.json()["items"]] == [
        "dim_customer",
        "fact_order",
    ]
    direct_res = client.post(
        "/data/v1/entities",
        json={"domain_id": commerce.id, "include_subdomains": False},
        headers=_bearer(reader_pat),
    )
    assert [i["table_name"] for i in direct_res.json()["items"]] == ["dim_customer"]

    # Uncategorized filter.
    uncat_res = client.post(
        "/data/v1/entities",
        json={"uncategorized": True},
        headers=_bearer(reader_pat),
    )
    assert [i["table_name"] for i in uncat_res.json()["items"]] == ["misc_item"]

    # Tag query_text match.
    tag_res = client.post(
        "/data/v1/entities",
        json={"query_text": "vip"},
        headers=_bearer(reader_pat),
    )
    assert [i["table_name"] for i in tag_res.json()["items"]] == ["fact_order"]

    # Empty grant set returns empty list.
    empty_res = client.post("/data/v1/entities", json={}, headers=_bearer(empty_pat))
    assert empty_res.status_code == 200
    assert empty_res.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}


def test_http_schema_inbound_references_and_dictionary_codes(client: TestClient) -> None:
    now = datetime.now(timezone.utc)
    entries = tuple(
        DictionaryEntryRecord(
            code=f"c{index:02d}",
            label=f"Label {index:02d}",
            active=index != 2,
            position=index,
        )
        for index in range(52)
    )
    dictionary = DictionaryRecord(
        id="dict_http_long",
        name="http_long_codes",
        display_name="Long Codes",
        description=None,
        revision=1,
        deprecated_at=None,
        entries=entries,
        created_at=now,
        updated_at=now,
    )
    get_dictionary_store().create(dictionary)

    customer = _seed_entity(
        table_name="dim_cust",
        name="Customer",
        attributes=[
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(
                name="tier",
                type="dictionary",
                dictionary_id=dictionary.id,
            ),
        ],
    )
    cust_head = get_entity_store().list_all_versions(customer.id)[-1]
    cust_head.dictionary_snapshots = {
        "tier": {
            "dictionary_id": dictionary.id,
            "revision": 1,
            "codes": [f"c{index:02d}" for index in range(52)],
        }
    }
    get_entity_store().save_version(cust_head)

    order = _seed_entity(
        table_name="fact_sales_order",
        name="Sales Order",
        attributes=[
            AttributeRecord(
                name="order_no",
                type="string",
                required=True,
                unique=True,
                business_key=True,
                max_length=32,
            ),
            AttributeRecord(
                name="customer_id",
                display_name="Customer",
                type="reference",
                target_entity_id=customer.id,
            ),
            AttributeRecord(
                name="hidden_customer_id",
                display_name="Hidden Customer",
                type="reference",
                target_entity_id=customer.id,
            ),
        ],
    )
    order_head = get_entity_store().list_all_versions(order.id)[-1]
    order_head.reference_snapshots = {
        "customer_id": {"attribute": "code", "type": "string", "max_length": 32},
        "hidden_customer_id": {"attribute": "code", "type": "string", "max_length": 32},
    }
    get_entity_store().save_version(order_head)
    secret_order = _seed_entity(
        table_name="secret_order",
        name="Secret Order",
        attributes=[
            AttributeRecord(
                name="customer_id",
                display_name="Customer",
                type="reference",
                target_entity_id=customer.id,
            )
        ],
    )
    secret_head = get_entity_store().list_all_versions(secret_order.id)[-1]
    secret_head.reference_snapshots = {
        "customer_id": {"attribute": "code", "type": "string", "max_length": 32},
    }
    get_entity_store().save_version(secret_head)
    assert secret_order.id

    reader_pat, reader_id, _ = _create_pat_account(
        client, "schema_reader", ["console:access", "tokens:write", "entity:data_read"]
    )
    _grant_read(customer.id, "user", reader_id, ["code", "tier"])
    _grant_read(order.id, "user", reader_id, ["order_no", "customer_id"])

    client.cookies.clear()
    schema_res = client.post(
        "/data/v1/entities/dim_cust/schema", json={}, headers=_bearer(reader_pat)
    )
    assert schema_res.status_code == 200, schema_res.text
    schema_body = schema_res.json()

    # Inbound references strictly filtered to readable entity and readable attribute.
    assert schema_body["inbound_references"] == [
        {
            "entity_id": order.id,
            "table_name": "fact_sales_order",
            "entity_name": "Sales Order",
            "attribute": "customer_id",
            "attribute_display_name": "Customer",
        }
    ]

    # Dictionary codes truncated to 50 with codes_truncated=True and writable flag.
    tier_attr = next(a for a in schema_body["attributes"] if a["name"] == "tier")
    assert tier_attr["codes_truncated"] is True
    assert len(tier_attr["codes"]) == 50
    assert tier_attr["codes"][0] == {"code": "c00", "label": "Label 00", "writable": True}
    assert tier_attr["codes"][2] == {"code": "c02", "label": "Label 02", "writable": False}

    # Paginate and search full codes via HTTP /dictionary-codes.
    page_res = client.post(
        "/data/v1/entities/dim_cust/dictionary-codes",
        json={"attribute": "tier", "limit": 10, "offset": 45},
        headers=_bearer(reader_pat),
    )
    assert page_res.status_code == 200, page_res.text
    page_body = page_res.json()
    assert page_body["total"] == 52
    assert page_body["limit"] == 10
    assert page_body["offset"] == 45
    assert len(page_body["items"]) == 7
    assert page_body["items"][-1] == {
        "code": "c51",
        "label": "Label 51",
        "writable": True,
    }

    search_res = client.post(
        "/data/v1/entities/dim_cust/dictionary-codes",
        json={"attribute": "tier", "query_text": "Label 51"},
        headers=_bearer(reader_pat),
    )
    assert search_res.status_code == 200
    assert search_res.json()["items"] == [
        {"code": "c51", "label": "Label 51", "writable": True}
    ]

    # Non-dictionary attribute -> 422 REQUEST_INVALID.
    bad_attr = client.post(
        "/data/v1/entities/dim_cust/dictionary-codes",
        json={"attribute": "code"},
        headers=_bearer(reader_pat),
    )
    assert bad_attr.status_code == 422
    assert bad_attr.json()["code"] == "REQUEST_INVALID"


def test_only_data_operations_move_to_the_versioned_namespace() -> None:
    paths = app.openapi()["paths"]
    assert {"get", "post"} <= paths["/entities"].keys()
    assert "get" in paths["/entities/{entity_id}"]
    assert "post" in paths["/entities/{entity_id}/versions"]
    assert "/entity-data/domains" not in paths
    assert "/entity-data/entities" not in paths
    for verb in (
        "schema", "dictionary-codes", "get", "query", "create", "create-many",
        "update", "delete", "update-where", "delete-where", "upsert",
    ):
        suffix = f"/entities/{{table_name}}/{verb}"
        assert suffix not in paths
        assert "post" in paths[f"/data/v1{suffix}"]


def test_openapi_exposes_entity_data_discovery_and_schema_models(
    client: TestClient,
) -> None:
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    spec = openapi.json()
    paths = spec["paths"]

    for path in (
        "/data/v1/domains",
        "/data/v1/entities",
        "/data/v1/entities/{table_name}/schema",
        "/data/v1/entities/{table_name}/dictionary-codes",
    ):
        op = paths[path]["post"]
        assert "requestBody" in op, f"{path} missing requestBody in OpenAPI"
        resp_schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        assert "$ref" in resp_schema, f"{path} missing typed 200 response model"
