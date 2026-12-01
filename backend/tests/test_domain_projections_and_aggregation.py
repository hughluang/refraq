"""Focused tests for issue 04: channel_call_refs, batch readers, and SQL aggregation."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.admin.role_store import RoleRecord, get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.channel.entity_refs import (
    effective_call_refs,
    effective_entity_refs,
)
from backend.channel.store import (
    ChannelRecord,
    get_channel_store,
    reset_channel_store,
)
from backend.core.time import utc_now
from backend.domains.store import reset_domain_store
from backend.entity.heads import EntityReferenceAttr, list_current_reference_attrs
from backend.entity.records import AttributeRecord, BusinessEntityRecord, EntityVersionRecord
from backend.entity.store import get_entity_store, reset_entity_store
from backend.main import app


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    del tmp_path
    reset_domain_store()
    reset_channel_store()
    reset_entity_store()
    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(SUPER_ADMIN_KEY)
    assert role is not None
    if get_user_store().get_by_account("proj-admin") is None:
        get_user_store().create_user(
            account="proj-admin",
            display_name="Projection Admin",
            password_hash=hash_password("s3cret-pass"),
            role_id=role.id,
            status="active",
        )
    with TestClient(app) as tc:
        res = tc.post(
            "/auth/login", json={"account": "proj-admin", "password": "s3cret-pass"}
        )
        assert res.status_code == 200, res.text
        yield tc
    reset_domain_store()
    reset_channel_store()
    reset_entity_store()


def _call_graph(*target_channel_ids: str, error_channel_id: str | None = None, entity_id: str | None = None) -> dict:
    nodes = [
        {
            "id": "n_trig",
            "type": "trigger.manual",
            "config": {},
        }
    ]
    for idx, tid in enumerate(target_channel_ids):
        nodes.append(
            {
                "id": f"n_call_{idx}",
                "type": "action.call_channel",
                "config": {"channel_id": tid},
            }
        )
    if entity_id is not None:
        nodes.append(
            {
                "id": "n_read",
                "type": "read.entity",
                "config": {"entity_id": entity_id},
            }
        )
    return {
        "nodes": nodes,
        "edges": [],
        "settings": {
            "error_channel_id": error_channel_id,
        },
    }


def test_channel_call_refs_lifecycle_and_effective_scope() -> None:
    reset_channel_store()
    store = get_channel_store()
    now = utc_now()

    # Create with action.call_channel and error_channel_id; only action.call_channel is recorded.
    ch1 = store.create(
        ChannelRecord(
            id="ch_caller",
            name="Caller",
            description=None,
            active=True,
            draft_graph=_call_graph("ch_t1", error_channel_id="ch_err", entity_id="ent_1"),
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    assert ch1.published_version_number is None

    # Unpublished channel uses draft rows for effective scope.
    assert [(r.channel_id, r.scope, r.target_channel_id) for r in effective_call_refs(channel_ids=["ch_caller"])] == [
        ("ch_caller", "draft", "ch_t1")
    ]
    assert effective_call_refs(target_channel_ids=["ch_err"]) == []
    assert [(r.channel_id, r.scope, r.entity_id, r.role) for r in effective_entity_refs(channel_ids=["ch_caller"])] == [
        ("ch_caller", "draft", "ent_1", "read")
    ]

    # Draft replace updates draft refs.
    store.replace_draft(
        "ch_caller",
        base_revision=1,
        graph=_call_graph("ch_t2", "ch_t1", entity_id="ent_2"),
        now=now,
    )
    assert [(r.channel_id, r.scope, r.target_channel_id) for r in sorted(effective_call_refs(channel_ids=["ch_caller"]), key=lambda r: r.target_channel_id)] == [
        ("ch_caller", "draft", "ch_t1"),
        ("ch_caller", "draft", "ch_t2"),
    ]
    assert effective_entity_refs(entity_ids=["ent_1"]) == []
    assert [(r.channel_id, r.scope, r.entity_id) for r in effective_entity_refs(entity_ids=["ent_2"])] == [
        ("ch_caller", "draft", "ent_2")
    ]

    # Publish writes published refs; effective scope switches to published.
    store.publish_version(
        "ch_caller",
        draft_revision=2,
        published_at=now,
        published_by_user_id="usr_1",
    )
    assert [(r.channel_id, r.scope, r.target_channel_id) for r in sorted(effective_call_refs(channel_ids=["ch_caller"]), key=lambda r: r.target_channel_id)] == [
        ("ch_caller", "published", "ch_t1"),
        ("ch_caller", "published", "ch_t2"),
    ]

    # Draft ahead after publish: effective scope MUST stay published!
    store.replace_draft(
        "ch_caller",
        base_revision=2,
        graph=_call_graph("ch_t3", entity_id="ent_3"),
        now=now,
    )
    assert effective_call_refs(target_channel_ids=["ch_t3"]) == []
    assert effective_entity_refs(entity_ids=["ent_3"]) == []
    assert [(r.channel_id, r.scope, r.target_channel_id) for r in effective_call_refs(target_channel_ids=["ch_t2"])] == [
        ("ch_caller", "published", "ch_t2")
    ]
    assert [(r.channel_id, r.scope, r.entity_id) for r in effective_entity_refs(entity_ids=["ent_2"])] == [
        ("ch_caller", "published", "ent_2")
    ]

    # Empty input sets return [] immediately.
    assert effective_call_refs(channel_ids=[]) == []
    assert effective_call_refs(target_channel_ids=[]) == []
    assert effective_entity_refs(channel_ids=[]) == []
    assert effective_entity_refs(entity_ids=[]) == []

    # Delete cleans up call refs.
    assert store.delete("ch_caller") is True
    assert effective_call_refs() == []
    assert effective_entity_refs() == []


def test_migration_0111_backfill_helper() -> None:
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0111_channel_call_refs.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0111", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.revision == "0111_channel_call_refs"
    assert mod.down_revision == "0110_entity_title_attribute"

    # Graph with action.call_channel (including duplicate) and error_channel_id.
    g_with = {
        "nodes": [
            {"id": "n1", "type": "trigger.manual", "config": {}},
            {"id": "n2", "type": "action.call_channel", "config": {"channel_id": "ch_b"}},
            {"id": "n3", "type": "action.call_channel", "config": {"channel_id": "ch_a"}},
            {"id": "n4", "type": "action.call_channel", "config": {"channel_id": "ch_b"}},
        ],
        "settings": {"error_channel_id": "ch_err"},
    }
    assert mod._extract_call_refs(g_with) == ["ch_a", "ch_b"]

    # Graph without action.call_channel (only error_channel_id and read.entity).
    g_without = {
        "nodes": [
            {"id": "n1", "type": "read.entity", "config": {"entity_id": "ent_1"}},
        ],
        "settings": {"error_channel_id": "ch_err"},
    }
    assert mod._extract_call_refs(g_without) == []
    assert mod._extract_call_refs(None) == []


def test_list_current_reference_attrs_batch_reader() -> None:
    reset_entity_store()
    store = get_entity_store()
    now = utc_now()

    e1 = BusinessEntityRecord(
        id="ent_1",
        table_name="orders",
        name="Orders",
        description="",
        deprecated_at=None,
        domain_id=None,
        created_at=now,
        updated_at=now,
    )
    v1_old = EntityVersionRecord(
        id="ver_1a",
        entity_id="ent_1",
        version=1,
        attributes=[
            AttributeRecord(
                name="old_ref",
                type="reference",
                required=False,
                unique=False,
                indexed=False,
                description="",
                target_entity_id="ent_old",
            )
        ],
        materialized_attributes=[],
        publish_status="published",
        latest_reconcile_job_id=None,
        dictionary_snapshots={},
        created_at=now,
        updated_at=now,
    )
    v1_cur = EntityVersionRecord(
        id="ver_1b",
        entity_id="ent_1",
        version=2,
        attributes=[
            AttributeRecord(
                name="customer_id",
                display_name="Customer",
                type="reference",
                required=True,
                unique=False,
                indexed=True,
                description="",
                target_entity_id="ent_cust",
            ),
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                indexed=True,
                description="",
            ),
        ],
        materialized_attributes=[],
        publish_status="unpublished",
        latest_reconcile_job_id=None,
        dictionary_snapshots={},
        created_at=now,
        updated_at=now,
    )
    store.create_entity(e1, v1_old)
    store.create_version(v1_cur)

    e2 = BusinessEntityRecord(
        id="ent_2",
        table_name="invoices",
        name="Invoices",
        description="",
        deprecated_at=None,
        domain_id=None,
        created_at=now,
        updated_at=now,
    )
    v2_cur = EntityVersionRecord(
        id="ver_2a",
        entity_id="ent_2",
        version=1,
        attributes=[
            AttributeRecord(
                name="order_id",
                display_name="Order",
                type="reference",
                required=True,
                unique=False,
                indexed=True,
                description="",
                target_entity_id="ent_1",
            )
        ],
        materialized_attributes=[],
        publish_status="unpublished",
        latest_reconcile_job_id=None,
        dictionary_snapshots={},
        created_at=now,
        updated_at=now,
    )
    store.create_entity(e2, v2_cur)

    # By entity_ids (only current version, ignores old_ref from v1).
    assert list_current_reference_attrs(entity_ids=["ent_1"]) == [
        EntityReferenceAttr(
            entity_id="ent_1",
            attribute_name="customer_id",
            attribute_display_name="Customer",
            target_entity_id="ent_cust",
        )
    ]
    assert list_current_reference_attrs(target_entity_ids=["ent_old"]) == []

    # By target_entity_ids.
    assert list_current_reference_attrs(target_entity_ids=["ent_1"]) == [
        EntityReferenceAttr(
            entity_id="ent_2",
            attribute_name="order_id",
            attribute_display_name="Order",
            target_entity_id="ent_1",
        )
    ]

    # Empty sets.
    assert list_current_reference_attrs(entity_ids=[]) == []
    assert list_current_reference_attrs(target_entity_ids=[]) == []


def test_tree_and_facets_aggregation_and_restricted_reader(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    d_root = client.post("/domains", json={"name": "Root"}).json()["domain"]
    d_sub = client.post(
        "/domains", json={"name": "Sub", "parent_id": d_root["id"]}
    ).json()["domain"]

    def _mk_entity(table: str, name: str, domain_id: str | None) -> str:
        payload: dict = {
            "table_name": table,
            "name": name,
            "description": f"{name} description",
            "attributes": [
                {
                    "name": "id",
                    "type": "integer",
                    "required": True,
                    "unique": True,
                    "indexed": True,
                    "business_key": True,
                    "config": {},
                }
            ],
        }
        if domain_id is not None:
            payload["domain_id"] = domain_id
        res = client.post("/entities", json=payload)
        assert res.status_code == 201, res.text
        return res.json()["entity"]["id"]

    def _mk_channel(name: str, domain_id: str | None) -> str:
        payload: dict = {"name": name}
        if domain_id is not None:
            payload["domain_id"] = domain_id
        res = client.post("/channels", json=payload)
        assert res.status_code == 201, res.text
        return res.json()["channel"]["id"]

    ent_root = _mk_entity("t_root", "RootEnt", d_root["id"])
    _ent_sub = _mk_entity("t_sub", "SubEnt", d_sub["id"])
    ent_uncat = _mk_entity("t_uncat", "UncatEnt", None)

    _mk_channel("ChRoot", d_root["id"])
    _mk_channel("ChSub", d_sub["id"])
    _mk_channel("ChUncat", None)

    # Guard against full-row list_all_* calls on tree and facets paths.
    def _forbid(*_args, **_kwargs):
        raise AssertionError("list_all_* must not be called on aggregation paths")

    monkeypatch.setattr(get_entity_store(), "list_all_entities", _forbid)
    monkeypatch.setattr(get_channel_store(), "list_all_channels", _forbid)

    tree_res = client.get("/domains/tree")
    assert tree_res.status_code == 200, tree_res.text
    tree_body = tree_res.json()
    assert tree_body["uncategorized_entity_count"] == 1
    assert tree_body["uncategorized_channel_count"] == 1
    root_node = tree_body["domains"][0]
    assert root_node["direct_entity_count"] == 1
    assert root_node["entity_count"] == 2
    assert root_node["direct_channel_count"] == 1
    assert root_node["channel_count"] == 2

    ent_facets = client.get("/entities/facets")
    assert ent_facets.status_code == 200, ent_facets.text
    ef = ent_facets.json()
    assert ef["total"] == 3
    assert ef["uncategorized_count"] == 1
    assert {item["domain_id"]: item["count"] for item in ef["by_domain"]} == {
        d_root["id"]: 1,
        d_sub["id"]: 1,
    }

    ch_facets = client.get("/channels/facets")
    assert ch_facets.status_code == 200, ch_facets.text
    cf = ch_facets.json()
    assert cf["total"] == 3
    assert cf["uncategorized_count"] == 1
    assert {item["domain_id"]: item["count"] for item in cf["by_domain"]} == {
        d_root["id"]: 1,
        d_sub["id"]: 1,
    }

    # Restricted reader (only entity:read + channel:read + domain:read; no entity:write/access_manage).
    # Grant read access only to ent_root and ent_uncat (NOT _ent_sub).
    reader_role = RoleRecord(
        id="role_restricted_reader",
        key="restricted_reader",
        name="Restricted Reader",
        permissions=["console:access", "domain:read", "entity:read", "channel:read"],
    )
    get_role_store().insert(reader_role)
    reader_user = get_user_store().create_user(
        account="restricted-reader",
        display_name="Restricted Reader",
        password_hash=hash_password("reader-pass"),
        role_id=reader_role.id,
        status="active",
    )

    from dataclasses import replace as dc_replace
    from backend.entity.records import attribute_to_stored

    for eid in (ent_root, ent_uncat):
        ver = get_entity_store().current_version(eid)
        assert ver is not None
        stamped = [dc_replace(ver.attributes[0], attribute_id="att_id")]
        ver.attributes = stamped
        ver.materialized_attributes = [attribute_to_stored(a) for a in stamped]
        ver.publish_status = "published"
        get_entity_store().save_version(ver)

        prof_res = client.post(
            f"/entities/{eid}/access/profiles",
            json={
                "key": "reader_profile",
                "name": "Reader Profile",
                "columns": [{"attribute_id": "att_id", "level": "clear"}],
            },
        )
        assert prof_res.status_code == 201, prof_res.text
        profile_id = prof_res.json()["profile"]["id"]
        grant_res = client.post(
            f"/entities/{eid}/access/grants",
            json={
                "subject": {"type": "user", "id": reader_user.id},
                "profile_id": profile_id,
                "actions": ["read"],
            },
        )
        assert grant_res.status_code == 201, grant_res.text

    login_res = client.post(
        "/auth/login",
        json={"account": "restricted-reader", "password": "reader-pass"},
    )
    assert login_res.status_code == 200, login_res.text

    r_tree = client.get("/domains/tree").json()
    assert r_tree["uncategorized_entity_count"] == 1
    assert r_tree["uncategorized_channel_count"] == 1
    r_root = r_tree["domains"][0]
    assert r_root["direct_entity_count"] == 1
    assert r_root["entity_count"] == 1  # _ent_sub is hidden
    assert r_root["children"][0]["direct_entity_count"] == 0
    assert r_root["channel_count"] == 2  # channels stay global

    r_ef = client.get("/entities/facets").json()
    assert r_ef["total"] == 2
    assert r_ef["uncategorized_count"] == 1
    assert {item["domain_id"]: item["count"] for item in r_ef["by_domain"]} == {
        d_root["id"]: 1,
    }

    r_cf = client.get("/channels/facets").json()
    assert r_cf["total"] == 3
    assert r_cf["uncategorized_count"] == 1
