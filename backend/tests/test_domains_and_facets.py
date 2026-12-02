"""Tests for Business Domains, Panorama, Facets, and Write-Time Channel Projections."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.channel.write_targets import incompatible_writers
from backend.domains.store import reset_domain_store
from backend.main import app


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    del tmp_path
    reset_domain_store()
    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(SUPER_ADMIN_KEY)
    assert role is not None
    if get_user_store().get_by_account("domain-admin") is None:
        get_user_store().create_user(
            account="domain-admin",
            display_name="Domain Admin",
            password_hash=hash_password("s3cret-pass"),
            role_id=role.id,
            status="active",
        )
    with TestClient(app) as tc:
        res = tc.post(
            "/auth/login", json={"account": "domain-admin", "password": "s3cret-pass"}
        )
        assert res.status_code == 200, res.text
        yield tc
    reset_domain_store()


def _create_entity(
    tc: TestClient,
    *,
    table_name: str,
    name: str,
    domain_id: str | None = None,
    tag_names: list[str] | None = None,
) -> dict:
    payload = {
        "table_name": table_name,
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
            },
            {
                "name": "amount",
                "type": "decimal",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"precision": 10, "scale": 2},
            },
        ],
    }
    if domain_id is not None:
        payload["domain_id"] = domain_id
    if tag_names is not None:
        payload["tags"] = {"tag_ids": [], "names": tag_names}
    res = tc.post("/entities", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["entity"]


def _create_channel(
    tc: TestClient,
    *,
    name: str,
    domain_id: str | None = None,
    tag_names: list[str] | None = None,
) -> dict:
    payload: dict = {"name": name, "description": f"{name} desc"}
    if domain_id is not None:
        payload["domain_id"] = domain_id
    if tag_names is not None:
        payload["tags"] = {"tag_ids": [], "names": tag_names}
    res = tc.post("/channels", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["channel"]


def test_domain_tree_depth_cycle_and_in_use(client: TestClient) -> None:
    d1 = client.post("/domains", json={"name": "Commerce"})
    assert d1.status_code == 201, d1.text
    dom1 = d1.json()["domain"]

    d2 = client.post(
        "/domains",
        json={"name": "Orders", "parent_id": dom1["id"]},
    )
    assert d2.status_code == 201, d2.text
    dom2 = d2.json()["domain"]

    d3 = client.post(
        "/domains",
        json={"name": "Refunds", "parent_id": dom2["id"]},
    )
    assert d3.status_code == 201, d3.text
    dom3 = d3.json()["domain"]

    # Depth 4 is allowed (no business depth limit)
    d4 = client.post(
        "/domains",
        json={"name": "Disputes", "parent_id": dom3["id"]},
    )
    assert d4.status_code == 201, d4.text
    dom4 = d4.json()["domain"]

    # Cycle rejected
    cyc = client.patch(f"/domains/{dom1['id']}", json={"parent_id": dom2["id"]})
    assert cyc.status_code == 422
    assert cyc.json()["code"] == "DOMAIN_CYCLE_INVALID"

    # Cannot delete parent with children
    del_parent = client.delete(f"/domains/{dom2['id']}")
    assert del_parent.status_code == 409
    assert del_parent.json()["code"] == "DOMAIN_IN_USE"

    # Delete leaf succeeds
    del_leaf = client.delete(f"/domains/{dom4['id']}")
    assert del_leaf.status_code == 204
    assert client.delete(f"/domains/{dom3['id']}").status_code == 204


def test_entities_channels_facets_and_relations(client: TestClient) -> None:
    root_dom = client.post("/domains", json={"name": "Finance"}).json()["domain"]
    sub_dom = client.post(
        "/domains", json={"name": "Billing", "parent_id": root_dom["id"]}
    ).json()["domain"]
    other_dom = client.post("/domains", json={"name": "Marketing"}).json()["domain"]

    e_sub = _create_entity(
        client,
        table_name="invoices",
        name="Invoices",
        domain_id=sub_dom["id"],
        tag_names=["pii", "tier-1"],
    )
    e_uncat = _create_entity(
        client,
        table_name="leads",
        name="Leads",
        tag_names=["pii"],
    )

    ch_sub = _create_channel(
        client,
        name="Invoice Sync",
        domain_id=sub_dom["id"],
        tag_names=["etl", "tier-1"],
    )
    ch_ext = _create_channel(
        client,
        name="Marketing Attribution",
        domain_id=other_dom["id"],
        tag_names=["etl"],
    )

    # Save draft on ch_ext that reads e_sub and writes nothing, and draft on ch_sub that writes e_sub
    draft_sub = {
        "base_revision": ch_sub["draft_revision"],
        "graph": {
            "settings": {},
            "nodes": [
                {
                    "id": "n1",
                    "ref": "trig",
                    "type": "trigger.manual",
                    "name": "Manual",
                    "position": {"x": 0, "y": 0},
                    "config": {},
                },
                {
                    "id": "n2",
                    "ref": "wr",
                    "type": "write.entity",
                    "name": "Write Invoices",
                    "position": {"x": 200, "y": 0},
                    "config": {
                        "entity_id": e_sub["id"],
                        "mode": "upsert",
                        "key_mapping": {"id": "{{ nodes.trig.id }}"},
                        "field_mappings": {"amount": "{{ nodes.trig.amount }}"},
                    },
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": {"node_id": "n1", "port": "out"},
                    "target": {"node_id": "n2", "port": "in"},
                }
            ],
        },
    }
    put_sub = client.put(f"/channels/{ch_sub['id']}/draft", json=draft_sub)
    assert put_sub.status_code == 200, put_sub.text

    draft_ext = {
        "base_revision": ch_ext["draft_revision"],
        "graph": {
            "settings": {},
            "nodes": [
                {
                    "id": "n1",
                    "ref": "trig",
                    "type": "trigger.inbound",
                    "name": "Webhook",
                    "position": {"x": 0, "y": 0},
                    "config": {"path": "mkt-attr", "method": "POST"},
                },
                {
                    "id": "n2",
                    "ref": "rd",
                    "type": "read.changes",
                    "name": "Read Invoices",
                    "position": {"x": 200, "y": 0},
                    "config": {"entity_id": e_sub["id"]},
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": {"node_id": "n1", "port": "out"},
                    "target": {"node_id": "n2", "port": "in"},
                }
            ],
        },
    }
    put_ext = client.put(f"/channels/{ch_ext['id']}/draft", json=draft_ext)
    assert put_ext.status_code == 200, put_ext.text

    # Entity facets
    ef = client.get("/entities/facets")
    assert ef.status_code == 200, ef.text
    ef_data = ef.json()
    assert ef_data["total"] == 2
    assert ef_data["uncategorized_count"] == 1
    assert ef_data["untagged_count"] == 0

    # Entity tag_match=all vs any
    pii_tag = next(t for t in ef_data["top_tags"] if t["name"] == "pii")
    t1_tag = next(t for t in ef_data["top_tags"] if t["name"] == "tier-1")

    res_and = client.get(
        "/entities",
        params={"tag_id": [pii_tag["id"], t1_tag["id"]], "tag_match": "all"},
    )
    assert res_and.status_code == 200
    assert [i["id"] for i in res_and.json()["items"]] == [e_sub["id"]]

    res_any = client.get(
        "/entities",
        params={"tag_id": [pii_tag["id"], t1_tag["id"]], "tag_match": "any"},
    )
    assert res_any.status_code == 200
    assert res_any.json()["total"] == 2

    # Entity domain filter with include_subdomains=true
    res_sub = client.get("/entities", params={"domain_id": root_dom["id"]})
    assert res_sub.status_code == 200
    assert [i["id"] for i in res_sub.json()["items"]] == [e_sub["id"]]
    assert res_sub.json()["items"][0]["channel_links"] == {
        "writer_count": 1,
        "reader_count": 1,
        "writes": [
            {
                "channel_id": ch_sub["id"],
                "name": "Invoice Sync",
                "inaccessible": False,
            }
        ],
        "reads": [
            {
                "channel_id": ch_ext["id"],
                "name": "Marketing Attribution",
                "inaccessible": False,
            }
        ],
    }

    # Uncategorized entities
    res_uncat = client.get("/entities", params={"uncategorized": "true"})
    assert res_uncat.status_code == 200
    assert [i["id"] for i in res_uncat.json()["items"]] == [e_uncat["id"]]

    # Assign domain via PUT /entities/{id}/domain
    moved = client.put(
        f"/entities/{e_uncat['id']}/domain", json={"domain_id": other_dom["id"]}
    )
    assert moved.status_code == 200
    assert moved.json()["entity"]["domain"]["id"] == other_dom["id"]

    # Channel facets & list filters
    cf = client.get("/channels/facets")
    assert cf.status_code == 200, cf.text
    cf_data = cf.json()
    assert cf_data["total"] == 2
    assert cf_data["by_state"]["never_published"] == 2
    assert cf_data["by_trigger"]["trigger.manual"] == 1
    assert cf_data["by_trigger"]["trigger.inbound"] == 1

    # Filter channels by entity_id & trigger_type
    ch_by_ent = client.get("/channels", params={"entity_id": e_sub["id"]})
    assert ch_by_ent.status_code == 200
    assert {i["id"] for i in ch_by_ent.json()["items"]} == {ch_sub["id"], ch_ext["id"]}

    ch_inbound = client.get("/channels", params={"trigger_type": "trigger.inbound"})
    assert ch_inbound.status_code == 200
    assert [i["id"] for i in ch_inbound.json()["items"]] == [ch_ext["id"]]
    assert ch_inbound.json()["items"][0]["entity_targets"]["reads"][0]["entity_id"] == e_sub["id"]

    # Domain tree counts
    tree = client.get("/domains/tree")
    assert tree.status_code == 200, tree.text
    tree_data = tree.json()
    fin_node = next(d for d in tree_data["domains"] if d["id"] == root_dom["id"])
    assert fin_node["entity_count"] == 1
    assert fin_node["channel_count"] == 1

    # Panorama is removed with no alias
    assert client.get(f"/domains/{root_dom['id']}/panorama").status_code == 404

    # Domain Relations (Finance includes Billing subdomain + cross-domain ch_ext)
    rel = client.get(f"/domains/{root_dom['id']}/relations")
    assert rel.status_code == 200, rel.text
    rel_data = rel.json()
    assert [e["id"] for e in rel_data["entities"]] == [e_sub["id"]]
    ch_map = {c["id"]: c for c in rel_data["channels"]}
    assert ch_map[ch_sub["id"]]["in_domain"] is True
    assert ch_map[ch_ext["id"]]["in_domain"] is False
    edges = {(e["channel_id"], e["entity_id"], e["role"]) for e in rel_data["edges"]}
    assert (ch_sub["id"], e_sub["id"], "write") in edges
    assert (ch_ext["id"], e_sub["id"], "read") in edges

    # write_targets check (no published channels yet -> empty)
    assert incompatible_writers(e_sub["id"], []) == []
    assert SUPER_ADMIN_KEY == "super_admin"


def test_channel_single_and_bulk_domain_assignment_and_in_use(
    client: TestClient,
) -> None:
    from backend.admin.audit_store import get_audit_store

    dom1 = client.post("/domains", json={"name": "Operations"}).json()["domain"]
    dom2 = client.post("/domains", json={"name": "Analytics"}).json()["domain"]
    ch1 = _create_channel(client, name="Order Sync")
    ch2 = _create_channel(client, name="Invoice Sync")

    res = client.put(f"/channels/{ch1['id']}/domain", json={"domain_id": dom1["id"]})
    assert res.status_code == 200, res.text
    assigned = res.json()["channel"]
    assert assigned["domain"]["id"] == dom1["id"]
    assert assigned["draft_revision"] == ch1["draft_revision"]
    assert assigned["active"] is False

    events, _ = get_audit_store().list_events(
        action="channel.domain_assign", resource_type="channel", limit=50
    )
    assert len(events) == 1

    # Idempotent repeat succeeds without deadlock or extra audit
    repeat = client.put(f"/channels/{ch1['id']}/domain", json={"domain_id": dom1["id"]})
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["channel"]["domain"]["id"] == dom1["id"]
    events, _ = get_audit_store().list_events(
        action="channel.domain_assign", resource_type="channel", limit=50
    )
    assert len(events) == 1

    # Bound channel blocks domain deletion
    in_use = client.delete(f"/domains/{dom1['id']}")
    assert in_use.status_code == 409, in_use.text
    body = in_use.json()
    assert body["code"] == "DOMAIN_IN_USE"
    assert body["channel_count"] == 1
    assert body["entity_count"] == 0
    assert body["child_count"] == 0

    # Unassign channel and verify domain can now be deleted
    unassign = client.put(f"/channels/{ch1['id']}/domain", json={"domain_id": None})
    assert unassign.status_code == 200, unassign.text
    assert unassign.json()["channel"]["domain"] is None
    assert client.delete(f"/domains/{dom1['id']}").status_code == 204

    # Nonexistent domain on single assign -> 404 DOMAIN_NOT_FOUND
    missing_dom = client.put(
        f"/channels/{ch1['id']}/domain", json={"domain_id": "dom_missing0000"}
    )
    assert missing_dom.status_code == 404
    assert missing_dom.json()["code"] == "DOMAIN_NOT_FOUND"

    # Empty bulk list -> 422 REQUEST_INVALID
    empty_bulk = client.post(
        "/channels/domain", json={"channel_ids": [], "domain_id": dom2["id"]}
    )
    assert empty_bulk.status_code == 422
    assert empty_bulk.json()["code"] == "REQUEST_INVALID"

    # Partial missing channel id -> atomic rollback (no partial write or audit)
    before_events, _ = get_audit_store().list_events(
        action="channel.domain_assign", resource_type="channel", limit=50
    )
    partial = client.post(
        "/channels/domain",
        json={"channel_ids": [ch1["id"], "chn_missing0000"], "domain_id": dom2["id"]},
    )
    assert partial.status_code == 404, partial.text
    assert partial.json()["code"] == "CHANNEL_NOT_FOUND"
    assert partial.json()["subjects"] == [{"kind": "channel", "id": "chn_missing0000"}]
    assert client.get(f"/channels/{ch1['id']}").json()["channel"]["domain"] is None
    after_events, _ = get_audit_store().list_events(
        action="channel.domain_assign", resource_type="channel", limit=50
    )
    assert len(after_events) == len(before_events)

    # Bulk assign deduplicates and updates both channels
    bulk_ok = client.post(
        "/channels/domain",
        json={"channel_ids": [ch1["id"], ch2["id"], ch1["id"]], "domain_id": dom2["id"]},
    )
    assert bulk_ok.status_code == 200, bulk_ok.text
    items = bulk_ok.json()["items"]
    assert [item["id"] for item in items] == [ch1["id"], ch2["id"]]
    assert all(item["domain"]["id"] == dom2["id"] for item in items)

    # Bulk unassign
    bulk_clear = client.post(
        "/channels/domain",
        json={"channel_ids": [ch1["id"], ch2["id"]], "domain_id": None},
    )
    assert bulk_clear.status_code == 200, bulk_clear.text
    assert all(item["domain"] is None for item in bulk_clear.json()["items"])


def test_entity_bulk_domain_assignment_atomic(client: TestClient) -> None:
    from backend.admin.audit_store import get_audit_store

    dom = client.post("/domains", json={"name": "Warehouse"}).json()["domain"]
    e1 = _create_entity(client, table_name="warehouses", name="Warehouses")
    e2 = _create_entity(client, table_name="bins", name="Bins")

    empty_bulk = client.post(
        "/entities/domain", json={"entity_ids": [], "domain_id": dom["id"]}
    )
    assert empty_bulk.status_code == 422
    assert empty_bulk.json()["code"] == "REQUEST_INVALID"

    before_events, _ = get_audit_store().list_events(
        action="entity.domain_assign", resource_type="entity", limit=50
    )
    partial = client.post(
        "/entities/domain",
        json={"entity_ids": [e1["id"], "ent_missing0000"], "domain_id": dom["id"]},
    )
    assert partial.status_code == 404, partial.text
    assert partial.json()["code"] == "ENTITY_NOT_FOUND"
    assert partial.json()["subjects"] == [{"kind": "entity", "id": "ent_missing0000"}]
    assert client.get(f"/entities/{e1['id']}").json()["entity"]["domain"] is None
    after_events, _ = get_audit_store().list_events(
        action="entity.domain_assign", resource_type="entity", limit=50
    )
    assert len(after_events) == len(before_events)

    bulk_ok = client.post(
        "/entities/domain",
        json={"entity_ids": [e1["id"], e2["id"], e1["id"]], "domain_id": dom["id"]},
    )
    assert bulk_ok.status_code == 200, bulk_ok.text
    items = bulk_ok.json()["items"]
    assert [item["id"] for item in items] == [e1["id"], e2["id"]]
    assert all(item["domain"]["id"] == dom["id"] for item in items)


@pytest.mark.parametrize("backend_mode", ["memory", "sql"])
def test_domain_assign_store_conformance(
    backend_mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from sqlalchemy import create_engine, text

    from backend.channel.errors import ChannelNotFound
    from backend.channel.ids import new_channel_id
    from backend.channel.store import (
        ChannelRecord,
        empty_graph,
        get_channel_store,
        reset_channel_store,
    )
    from backend.core.config import reset_settings_cache
    from backend.core.db import reset_db_singletons
    from backend.core.time import utc_now
    from backend.entity.errors import EntityNotFound
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.records import (
        AttributeRecord,
        BusinessEntityRecord,
        EntityVersionRecord,
    )
    from backend.domains.errors import DomainNotFound
    from backend.domains.ids import new_domain_id
    from backend.domains.records import DomainRecord
    from backend.domains.store import get_domain_store, reset_domain_store
    from backend.entity.store import get_entity_store, reset_entity_store

    if backend_mode == "sql":
        db_url = os.getenv(
            "REFRAQ_INTEGRATION_DATABASE_URL",
            "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
        )
        maint_url = os.getenv(
            "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
            "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
        )
        try:
            probe = create_engine(maint_url)
            with probe.connect() as conn:
                conn.execute(text("SELECT 1"))
            probe.dispose()
        except Exception:
            pytest.skip("Postgres not available (start: docker compose up -d)")
        from backend.core.entry import migrate_with_advisory_lock

        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
        monkeypatch.setenv("DATABASE_URL", db_url)
        reset_settings_cache()
        reset_db_singletons()
        reset_domain_store()
        reset_channel_store()
        reset_entity_store()
        migrate_with_advisory_lock(db_url)
        eng = create_engine(db_url)
        with eng.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE channels, business_entities, entity_versions, domains RESTART IDENTITY CASCADE"
                )
            )
        eng.dispose()
    else:
        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
        monkeypatch.setenv("DATABASE_URL", "")
        reset_settings_cache()
        reset_db_singletons()
        reset_domain_store()
        reset_channel_store()
        reset_entity_store()

    try:
        now = utc_now()
        dom = DomainRecord(
            id=new_domain_id(),
            name="Core",
            name_key="core",
            description=None,
            parent_id=None,
            sort_order=0,
            created_at=now,
            updated_at=now,
        )
        get_domain_store().create(dom)

        ch_store = get_channel_store()
        ch = ch_store.create(
            ChannelRecord(
                id=new_channel_id(),
                name="Ch",
                description=None,
                active=False,
                draft_graph=empty_graph(),
                draft_revision=1,
                draft_updated_at=now,
                created_at=now,
                updated_at=now,
            )
        )

        # Rollback when after-callback fails
        with pytest.raises(RuntimeError):
            ch_store.assign_domains(
                [ch.id],
                domain_id=dom.id,
                now=now,
                after=lambda _s, _c: (_ for _ in ()).throw(RuntimeError("boom")),
            )
        assert ch_store.get(ch.id).domain_id is None

        # Successful assign + idempotent repeat emits empty changed list
        seen_changed: list[int] = []
        assigned = ch_store.assign_domains(
            [ch.id],
            domain_id=dom.id,
            now=now,
            after=lambda _s, changed: seen_changed.append(len(changed)),
        )
        assert assigned[0].domain_id == dom.id
        ch_store.assign_domains(
            [ch.id],
            domain_id=dom.id,
            now=now,
            after=lambda _s, changed: seen_changed.append(len(changed)),
        )
        assert seen_changed == [1, 0]

        # Bulk missing raises ChannelNotFound with subjects
        with pytest.raises(ChannelNotFound) as exc_info:
            ch_store.assign_domains(
                [ch.id, "chn_missing0000"],
                domain_id=None,
                now=now,
                bulk=True,
            )
        assert exc_info.value.subjects == [{"kind": "channel", "id": "chn_missing0000"}]
        assert ch_store.get(ch.id).domain_id == dom.id

        ent_store = get_entity_store()
        ent_id = new_entity_id()
        ent = BusinessEntityRecord(
            id=ent_id,
            table_name="tbl_conformance",
            name="Conformance",
            description="Conformance test",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        )
        ver = EntityVersionRecord(
            id=new_version_id(),
            entity_id=ent_id,
            version=1,
            attributes=[
                AttributeRecord(
                    name="id",
                    type="integer",
                    required=True,
                    unique=True,
                    indexed=True,
                    business_key=True,
                )
            ],
            materialized_attributes=[],
            publish_status="unpublished",
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        )
        ent_store.create_entity(ent, ver)

        with pytest.raises(RuntimeError):
            ent_store.assign_domains(
                [ent_id],
                domain_id=dom.id,
                now=now,
                after=lambda _s, _c: (_ for _ in ()).throw(RuntimeError("boom")),
            )
        assert ent_store.get_entity(ent_id).domain_id is None

        with pytest.raises(EntityNotFound) as ent_exc:
            ent_store.assign_domains(
                [ent_id, "ent_missing0000"],
                domain_id=dom.id,
                now=now,
                bulk=True,
            )
        assert ent_exc.value.subjects == [{"kind": "entity", "id": "ent_missing0000"}]

        if backend_mode == "sql":
            with pytest.raises(DomainNotFound):
                ch_store.assign_domains([ch.id], domain_id="dom_gone000000", now=now)
            with pytest.raises(DomainNotFound):
                ent_store.assign_domains([ent_id], domain_id="dom_gone000000", now=now)
    finally:
        reset_domain_store()
        reset_channel_store()
        reset_entity_store()
        reset_db_singletons()
        reset_settings_cache()


def _create_entity_with_attrs(
    tc: TestClient,
    *,
    table_name: str,
    name: str,
    domain_id: str | None = None,
    extra_attrs: list[dict] | None = None,
) -> dict:
    attrs = [
        {
            "name": "id",
            "type": "integer",
            "required": True,
            "unique": True,
            "indexed": True,
            "business_key": True,
            "config": {},
        },
        *(extra_attrs or []),
    ]
    payload: dict = {
        "table_name": table_name,
        "name": name,
        "description": f"{name} description",
        "attributes": attrs,
    }
    if domain_id is not None:
        payload["domain_id"] = domain_id
    res = tc.post("/entities", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["entity"]


def _save_and_publish_channel(
    tc: TestClient,
    channel_id: str,
    graph: dict,
) -> None:
    cur = tc.get(f"/channels/{channel_id}")
    assert cur.status_code == 200, cur.text
    rev = cur.json()["channel"]["draft_revision"]
    saved = tc.put(
        f"/channels/{channel_id}/draft",
        json={"base_revision": rev, "graph": graph},
    )
    assert saved.status_code == 200, saved.text
    pub_rev = saved.json()["draft_revision"]
    pub = tc.post(
        f"/channels/{channel_id}/publish",
        json={"draft_revision": pub_rev},
    )
    assert pub.status_code == 201, pub.text


def test_relations_subdomains_references_calls_and_one_hop(
    client: TestClient,
) -> None:
    # Hierarchy: root -> child_a, child_b (reordered) -> grandchild
    root = client.post("/domains", json={"name": "Root"}).json()["domain"]
    child_b = client.post(
        "/domains",
        json={"name": "Child B", "parent_id": root["id"]},
    ).json()["domain"]
    child_a = client.post(
        "/domains",
        json={"name": "Child A", "parent_id": root["id"]},
    ).json()["domain"]
    reordered = client.post(
        "/domains/reorder",
        json={"parent_id": root["id"], "ordered_ids": [child_a["id"], child_b["id"]]},
    )
    assert reordered.status_code == 200, reordered.text
    grandchild = client.post(
        "/domains",
        json={"name": "Grandchild", "parent_id": child_a["id"]},
    ).json()["domain"]
    outside_dom = client.post("/domains", json={"name": "Outside"}).json()["domain"]

    # Entities:
    # - e_target in child_a
    # - e_source in grandchild, references e_target (in-domain) and itself (self-ref)
    # - e_far_out in outside_dom (2-hop, only connected to e_out_in)
    # - e_out_in in outside_dom, references e_target (1-hop inbound) AND e_far_out
    e_target = _create_entity_with_attrs(
        client,
        table_name="customers",
        name="Customers",
        domain_id=child_a["id"],
    )
    e_source = _create_entity_with_attrs(
        client,
        table_name="orders",
        name="Orders",
        domain_id=grandchild["id"],
        extra_attrs=[
            {
                "name": "customer_id",
                "display_name": "Customer Ref",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_target["id"]},
            }
        ],
    )
    e_far_out = _create_entity_with_attrs(
        client,
        table_name="regions",
        name="Regions",
        domain_id=outside_dom["id"],
    )
    e_out_in = _create_entity_with_attrs(
        client,
        table_name="tickets",
        name="Tickets",
        domain_id=outside_dom["id"],
        extra_attrs=[
            {
                "name": "cust_id",
                "display_name": "Ticket Customer",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_target["id"]},
            },
            {
                "name": "region_id",
                "display_name": "Region",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_far_out["id"]},
            },
        ],
    )

    # Channels:
    # - ch_far_callee (outside_dom), published trigger.subchannel
    # - ch_outside_callee (outside_dom), published trigger.subchannel, calls ch_far_callee
    # - ch_error_only (outside_dom), referenced only via settings.error_channel_id
    # - ch_caller (child_b), manual trigger, calls ch_outside_callee, error_channel_id=ch_error_only
    ch_far_callee = _create_channel(
        client, name="Far Callee", domain_id=outside_dom["id"]
    )
    _save_and_publish_channel(
        client,
        ch_far_callee["id"],
        {
            "settings": {},
            "nodes": [
                {
                    "id": "n1",
                    "ref": "sub",
                    "type": "trigger.subchannel",
                    "name": "Sub",
                    "position": {"x": 0, "y": 0},
                    "config": {"input": []},
                }
            ],
            "edges": [],
        },
    )

    ch_outside_callee = _create_channel(
        client, name="Outside Callee", domain_id=outside_dom["id"]
    )
    _save_and_publish_channel(
        client,
        ch_outside_callee["id"],
        {
            "settings": {},
            "nodes": [
                {
                    "id": "n1",
                    "ref": "sub",
                    "type": "trigger.subchannel",
                    "name": "Sub",
                    "position": {"x": 0, "y": 0},
                    "config": {"input": []},
                },
                {
                    "id": "n2",
                    "ref": "call_far",
                    "type": "action.call_channel",
                    "name": "Call Far",
                    "position": {"x": 200, "y": 0},
                    "config": {"channel_id": ch_far_callee["id"], "inputs": {}},
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": {"node_id": "n1", "port": "main"},
                    "target": {"node_id": "n2", "port": "main"},
                }
            ],
        },
    )

    ch_error_only = _create_channel(
        client, name="Error Sink", domain_id=outside_dom["id"]
    )
    ch_caller = _create_channel(client, name="Root Caller", domain_id=child_b["id"])
    caller_rev = client.get(f"/channels/{ch_caller['id']}").json()["channel"][
        "draft_revision"
    ]
    put_caller = client.put(
        f"/channels/{ch_caller['id']}/draft",
        json={
            "base_revision": caller_rev,
            "graph": {
                "settings": {"error_channel_id": ch_error_only["id"]},
                "nodes": [
                    {
                        "id": "n1",
                        "ref": "trig",
                        "type": "trigger.manual",
                        "name": "Manual",
                        "position": {"x": 0, "y": 0},
                        "config": {},
                    },
                    {
                        "id": "n2",
                        "ref": "call_out",
                        "type": "action.call_channel",
                        "name": "Call Outside",
                        "position": {"x": 200, "y": 0},
                        "config": {
                            "channel_id": ch_outside_callee["id"],
                            "inputs": {},
                        },
                    },
                    {
                        "id": "n3",
                        "ref": "wr_out",
                        "type": "write.entity",
                        "name": "Write Tickets",
                        "position": {"x": 400, "y": 0},
                        "config": {
                            "entity_id": e_out_in["id"],
                            "mode": "upsert",
                            "key_mapping": {"id": "{{ nodes.trig.id }}"},
                            "field_mappings": {},
                        },
                    },
                ],
                "edges": [
                    {
                        "id": "e1",
                        "source": {"node_id": "n1", "port": "main"},
                        "target": {"node_id": "n2", "port": "main"},
                    }
                ],
            },
        },
    )
    assert put_caller.status_code == 200, put_caller.text

    # 1. include_subdomains=true (default)
    res = client.get(f"/domains/{root['id']}/relations")
    assert res.status_code == 200, res.text
    data = res.json()
    assert "subdomains" not in data

    ent_by_id = {e["id"]: e for e in data["entities"]}
    assert set(ent_by_id.keys()) == {
        e_target["id"],
        e_source["id"],
        e_out_in["id"],
    }
    assert e_far_out["id"] not in ent_by_id
    assert ent_by_id[e_target["id"]]["in_domain"] is True
    assert ent_by_id[e_target["id"]]["domain"] == {
        "id": child_a["id"],
        "name": "Child A",
    }
    assert ent_by_id[e_source["id"]]["in_domain"] is True
    assert ent_by_id[e_out_in["id"]]["in_domain"] is False
    assert ent_by_id[e_out_in["id"]]["domain"] == {
        "id": outside_dom["id"],
        "name": "Outside",
    }

    assert data["entity_references"] == sorted(
        [
            {
                "entity_id": e_source["id"],
                "attribute_name": "customer_id",
                "attribute_display_name": "Customer Ref",
                "target_entity_id": e_target["id"],
            },
            {
                "entity_id": e_out_in["id"],
                "attribute_name": "cust_id",
                "attribute_display_name": "Ticket Customer",
                "target_entity_id": e_target["id"],
            },
        ],
        key=lambda r: (r["entity_id"], r["attribute_name"]),
    )

    ch_by_id = {c["id"]: c for c in data["channels"]}
    assert set(ch_by_id.keys()) == {ch_caller["id"], ch_outside_callee["id"]}
    assert ch_far_callee["id"] not in ch_by_id
    assert ch_error_only["id"] not in ch_by_id
    assert ch_by_id[ch_caller["id"]]["in_domain"] is True
    assert ch_by_id[ch_caller["id"]]["domain"] == {
        "id": child_b["id"],
        "name": "Child B",
    }
    assert ch_by_id[ch_outside_callee["id"]]["in_domain"] is False
    assert ch_by_id[ch_outside_callee["id"]]["domain"] == {
        "id": outside_dom["id"],
        "name": "Outside",
    }
    assert data["channel_calls"] == [
        {
            "channel_id": ch_caller["id"],
            "target_channel_id": ch_outside_callee["id"],
        }
    ]
    edges = {(e["channel_id"], e["entity_id"], e["role"]) for e in data["edges"]}
    assert (ch_caller["id"], e_out_in["id"], "write") in edges
    assert all(e["entity_id"] != e_far_out["id"] for e in data["edges"])

    # 2. include_subdomains=false -> grandchild entity not in-domain
    res_no_sub = client.get(
        f"/domains/{root['id']}/relations",
        params={"include_subdomains": "false"},
    )
    assert res_no_sub.status_code == 200, res_no_sub.text
    no_sub_data = res_no_sub.json()
    assert no_sub_data["entities"] == []
    assert no_sub_data["entity_references"] == []
    assert no_sub_data["channels"] == []
    assert no_sub_data["channel_calls"] == []


def test_relations_permission_scoping(client: TestClient) -> None:
    from backend.admin.role_store import RoleRecord

    roles = get_role_store()
    roles.insert(
        RoleRecord(
            id="role_dom_ent",
            key="dom_ent_reader",
            name="Domain + Entity Reader",
            permissions=["console:access", "domain:read", "entity:read"],
        )
    )
    roles.insert(
        RoleRecord(
            id="role_dom_chn",
            key="dom_chn_reader",
            name="Domain + Channel Reader",
            permissions=["console:access", "domain:read", "channel:read"],
        )
    )
    users = get_user_store()
    users.create_user(
        account="dom-ent-user",
        display_name="Dom Ent",
        password_hash=hash_password("s3cret-pass"),
        role_id="role_dom_ent",
        status="active",
    )
    users.create_user(
        account="dom-chn-user",
        display_name="Dom Chn",
        password_hash=hash_password("s3cret-pass"),
        role_id="role_dom_chn",
        status="active",
    )

    dom = client.post("/domains", json={"name": "Scoped"}).json()["domain"]
    e1 = _create_entity_with_attrs(
        client, table_name="scoped_t1", name="Scoped T1", domain_id=dom["id"]
    )
    _create_entity_with_attrs(
        client,
        table_name="scoped_t2",
        name="Scoped T2",
        domain_id=dom["id"],
        extra_attrs=[
            {
                "name": "t1_id",
                "display_name": "T1",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e1["id"]},
            }
        ],
    )
    ch1 = _create_channel(client, name="Scoped Ch1", domain_id=dom["id"])
    rev = client.get(f"/channels/{ch1['id']}").json()["channel"]["draft_revision"]
    client.put(
        f"/channels/{ch1['id']}/draft",
        json={
            "base_revision": rev,
            "graph": {
                "settings": {},
                "nodes": [
                    {
                        "id": "n1",
                        "ref": "trig",
                        "type": "trigger.manual",
                        "name": "Manual",
                        "position": {"x": 0, "y": 0},
                        "config": {},
                    },
                    {
                        "id": "n2",
                        "ref": "wr",
                        "type": "write.entity",
                        "name": "Write",
                        "position": {"x": 200, "y": 0},
                        "config": {
                            "entity_id": e1["id"],
                            "mode": "upsert",
                            "key_mapping": {"id": "{{ nodes.trig.id }}"},
                            "field_mappings": {},
                        },
                    },
                ],
                "edges": [
                    {
                        "id": "e1",
                        "source": {"node_id": "n1", "port": "out"},
                        "target": {"node_id": "n2", "port": "in"},
                    }
                ],
            },
        },
    )

    # Caller with domain:read + entity:read (no channel:read)
    res_ent_login = client.post(
        "/auth/login", json={"account": "dom-ent-user", "password": "s3cret-pass"}
    )
    assert res_ent_login.status_code == 200
    ent_only = client.get(f"/domains/{dom['id']}/relations")
    assert ent_only.status_code == 200, ent_only.text
    ent_only_data = ent_only.json()
    assert ent_only_data["channels"] == []
    assert ent_only_data["edges"] == []
    assert ent_only_data["channel_calls"] == []

    # Caller with domain:read + channel:read (no entity:read)
    res_chn_login = client.post(
        "/auth/login", json={"account": "dom-chn-user", "password": "s3cret-pass"}
    )
    assert res_chn_login.status_code == 200
    chn_only = client.get(f"/domains/{dom['id']}/relations")
    assert chn_only.status_code == 200, chn_only.text
    chn_only_data = chn_only.json()
    assert chn_only_data["entities"] == []
    assert chn_only_data["entity_references"] == []
    assert chn_only_data["isolated_channel_count"] == 1
    assert chn_only_data["channels"] == []
    chn_only_iso = client.get(
        f"/domains/{dom['id']}/relations", params={"include_isolated": "true"}
    )
    assert chn_only_iso.status_code == 200, chn_only_iso.text
    assert len(chn_only_iso.json()["channels"]) == 1
