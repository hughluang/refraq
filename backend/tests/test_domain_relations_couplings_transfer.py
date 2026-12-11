"""Tests for Business Domain relations, couplings, transfer, and relaxed read access."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.admin.audit_store import get_audit_store
from backend.admin.role_store import RoleRecord, get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.channel.stats_store import RunFact, get_stats_store
from backend.channel.store import (
    ChannelRecord,
    ChannelVersionRecord,
    SqlChannelStore,
    get_channel_store,
)
from backend.core.config import reset_settings_cache
from backend.core.db import reset_db_singletons
from backend.core.entry import migrate_with_advisory_lock
from backend.core.time import utc_now
from backend.domain_composition import _DomainRelations
from backend.domains.errors import (
    DomainCycleInvalid,
    DomainInUse,
    DomainNameConflict,
    DomainTransferInvalid,
)
from backend.domains.ids import new_domain_id
from backend.domains.records import DomainRecord
from backend.domains.service import transfer_domain
from backend.domains.store import SqlDomainStore, get_domain_store, reset_domain_store
from backend.entity.access.records import OUTCOME_OK, AccessLogRecord
from backend.entity.access.store import get_access_store
from backend.entity.monitoring.volume import VolumeSnapshotRecord, get_volume_store
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_stored,
)
from backend.entity.store import SqlEntityStore, get_entity_store
from backend.main import app


@pytest.fixture()
def client() -> Iterator[TestClient]:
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
    with TestClient(app) as test_client:
        res = test_client.post(
            "/auth/login",
            json={"account": "domain-admin", "password": "s3cret-pass"},
        )
        assert res.status_code == 200, res.text
        yield test_client
    reset_domain_store()


def _create_entity(
    client: TestClient,
    *,
    table_name: str,
    name: str,
    domain_id: str | None = None,
    extra_attrs: list[dict] | None = None,
) -> dict:
    attrs = [
        {
            "name": "id",
            "display_name": "ID",
            "type": "string",
            "required": True,
            "unique": True,
            "indexed": False,
            "business_key": True,
            "config": {"max_length": 64},
        }
    ]
    if extra_attrs:
        attrs.extend(extra_attrs)
    res = client.post(
        "/entities",
        json={
            "name": name,
            "table_name": table_name,
            "description": f"{name} desc",
            "domain_id": domain_id,
            "attributes": attrs,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["entity"]


def _create_channel(
    client: TestClient,
    *,
    name: str,
    domain_id: str | None = None,
) -> dict:
    res = client.post(
        "/channels",
        json={
            "name": name,
            "description": f"{name} desc",
            "domain_id": domain_id,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["channel"]


def _set_channel_graph(
    client: TestClient,
    channel: dict,
    *,
    nodes: list[dict],
    edges: list[dict] | None = None,
    settings: dict | None = None,
    publish: bool = False,
) -> dict:
    rev = client.get(f"/channels/{channel['id']}").json()["channel"]["draft_revision"]
    put_res = client.put(
        f"/channels/{channel['id']}/draft",
        json={
            "base_revision": rev,
            "graph": {
                "settings": settings or {},
                "nodes": nodes,
                "edges": edges or [],
            },
        },
    )
    assert put_res.status_code == 200, put_res.text
    if publish:
        new_rev = put_res.json()["draft_revision"]
        pub_res = client.post(
            f"/channels/{channel['id']}/publish",
            json={"draft_revision": new_rev},
        )
        assert pub_res.status_code == 201, pub_res.text
    return client.get(f"/channels/{channel['id']}").json()["channel"]


def test_landscape_does_not_report_success_without_its_relations_adapter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backend.domains.service._relations_port", None)
    with pytest.raises(RuntimeError, match="Domain relations port is not bound"):
        client.get("/domains/landscape")


def test_landscape_contains_uncategorized_assets_and_effective_edges(
    client: TestClient,
) -> None:
    domain = client.post("/domains", json={"name": "Parent"}).json()["domain"]
    child = client.post(
        "/domains", json={"name": "Empty child", "parent_id": domain["id"]}
    ).json()["domain"]
    isolated = _create_entity(client, table_name="iso", name="Isolated")
    retired = _create_entity(client, table_name="retired", name="Retired")
    target = _create_entity(client, table_name="target_entity", name="Target")
    source = _create_entity(
        client, table_name="source_entity", name="Source", domain_id=domain["id"]
    )
    entities = get_entity_store()
    retired_row = entities.get_entity(retired["id"])
    assert retired_row is not None
    entities.save_entity(replace(retired_row, deprecated_at=utc_now()))
    current = entities.current_version(source["id"])
    assert current is not None
    entities.create_version(
        replace(
            current,
            id="entv_landscape",
            version=current.version + 1,
            attributes=[
                *current.attributes,
                AttributeRecord(
                    name="buyer",
                    type="reference",
                    display_name="Buyer",
                    target_entity_id=target["id"],
                ),
                AttributeRecord(
                    name="recipient", type="reference", target_entity_id=target["id"]
                ),
                AttributeRecord(
                    name="previous", type="reference", target_entity_id=source["id"]
                ),
                AttributeRecord(
                    name="historical", type="reference", target_entity_id=retired["id"]
                ),
            ],
        )
    )

    caller = _create_channel(client, name="Caller")
    callee = _create_channel(client, name="Callee")
    standalone = _create_channel(client, name="Standalone")
    channels = get_channel_store()
    now = utc_now()
    published = channels.replace_draft(
        caller["id"],
        base_revision=caller["draft_revision"],
        graph={
            "nodes": [
                {"type": "read.entity", "config": {"entity_id": target["id"]}},
                {"type": "write.entity", "config": {"entity_id": target["id"]}},
                {"type": "action.call_channel", "config": {"channel_id": callee["id"]}},
            ]
        },
        now=now,
    )
    assert published.active is False
    channels.publish_version(
        caller["id"],
        draft_revision=published.draft_revision,
        published_at=now,
        published_by_user_id="usr_test",
    )
    channels.replace_draft(
        caller["id"],
        base_revision=published.draft_revision,
        graph={"nodes": [{"type": "read.entity", "config": {"entity_id": isolated["id"]}}]},
        now=now,
    )
    channels.replace_draft(
        callee["id"],
        base_revision=callee["draft_revision"],
        graph={"nodes": [{"type": "write.entity", "config": {"entity_id": source["id"]}}]},
        now=now,
    )

    result = client.get("/domains/landscape")
    assert result.status_code == 200, result.text
    data = result.json()
    assert {item["id"]: item for item in data["domains"]} == {
        domain["id"]: {"id": domain["id"], "name": "Parent", "parent_id": None},
        child["id"]: {"id": child["id"], "name": "Empty child", "parent_id": domain["id"]},
    }
    assert {(item["id"], item["kind"], item["domain_id"]) for item in data["assets"]} == {
        (isolated["id"], "entity", None),
        (target["id"], "entity", None),
        (source["id"], "entity", domain["id"]),
        (caller["id"], "channel", None),
        (callee["id"], "channel", None),
        (standalone["id"], "channel", None),
    }
    assert len(data["edges"]) == 6
    assert {
        (item["source"], item["target"], item["kind"]): item["attributes"]
        for item in data["edges"]
    } == {
        (source["id"], target["id"], "reference"): ["Buyer", "recipient"],
        (source["id"], source["id"], "reference"): ["previous"],
        (caller["id"], target["id"], "read"): [],
        (caller["id"], target["id"], "write"): [],
        (caller["id"], callee["id"], "call"): [],
        (callee["id"], source["id"], "write"): [],
    }
    by_id = {item["id"]: item for item in data["assets"]}
    assert by_id[isolated["id"]]["status"] == "not_serving"
    assert by_id[caller["id"]]["status"] == "inactive"
    assert by_id[callee["id"]]["status"] == "draft"
    assert by_id[standalone["id"]]["status"] == "draft"
    assert "calls_7d" not in by_id[isolated["id"]]
    assert "row_estimate" not in by_id[isolated["id"]]

    act = client.get("/domains/landscape/activity").json()
    act_by_id = {item["id"]: item for item in act["assets"]}
    assert set(act_by_id) == set(by_id)
    assert act_by_id[isolated["id"]]["calls_7d"] == 0
    assert act_by_id[isolated["id"]]["row_estimate"] is None
    assert act_by_id[caller["id"]]["runs_7d"] == 0
    assert act_by_id[caller["id"]]["rows_written_7d"] == 0


def test_landscape_reports_readiness_heat_and_volume(client: TestClient) -> None:
    hot = _create_entity(client, table_name="hot_rows", name="Hot")
    stale = _create_entity(client, table_name="stale_rows", name="Stale")
    active = _create_channel(client, name="Active writer")
    draft = _create_channel(client, name="Draft writer")
    entities = get_entity_store()
    current = entities.current_version(hot["id"])
    assert current is not None
    entities.create_version(
        replace(
            current,
            id="entv_hot_serving",
            version=current.version + 1,
            publish_status="published",
        )
    )
    channels = get_channel_store()
    record = channels.get(active["id"])
    assert record is not None
    record.active = True
    record.published_version_number = 1
    channels.save(record)

    now = utc_now()
    get_volume_store().upsert_many(
        [
            VolumeSnapshotRecord(
                day=now.date() - timedelta(days=2),
                entity_id=hot["id"],
                row_estimate=40,
            ),
            VolumeSnapshotRecord(
                day=now.date(),
                entity_id=hot["id"],
                row_estimate=1250,
            ),
            VolumeSnapshotRecord(
                day=now.date() - timedelta(days=40),
                entity_id=stale["id"],
                row_estimate=9,
            ),
        ]
    )
    access = get_access_store()
    for index, age in enumerate((timedelta(hours=1), timedelta(days=2), timedelta(days=9))):
        access.append_log(
            AccessLogRecord(
                id=f"log_landscape_{index}",
                created_at=now - age,
                user_id="usr_test",
                pat_id=None,
                request_id=None,
                entity_id=hot["id"],
                verb="query",
                effective_grant_ids=[],
                narrowing=None,
                view_name=None,
                policy_revision=1,
                row_count=1,
                outcome_code=OUTCOME_OK,
                preview_subject_user_id=None,
            )
        )
    stats = get_stats_store()
    stats.add_fact(
        RunFact(
            job_id="job_landscape_ok",
            channel_id=active["id"],
            finished_at=now - timedelta(hours=3),
            trigger_kind="subchannel",
            status="succeeded",
            outcome="completed",
            duration_ms=20,
            error_code=None,
            failed_node_id=None,
            rows_inserted=4,
            rows_updated=1,
            rows_deleted=2,
            rows_unchanged=8,
            target="published",
        )
    )
    stats.add_fact(
        RunFact(
            job_id="job_landscape_failed",
            channel_id=active["id"],
            finished_at=now - timedelta(days=1),
            trigger_kind="error",
            status="failed",
            outcome=None,
            duration_ms=20,
            error_code="CHANNEL_RUN_FAILED",
            failed_node_id=None,
            rows_inserted=0,
            rows_updated=0,
            rows_deleted=0,
            rows_unchanged=0,
            target="published",
        )
    )
    stats.add_fact(
        RunFact(
            job_id="job_landscape_draft",
            channel_id=active["id"],
            finished_at=now - timedelta(hours=1),
            trigger_kind="manual",
            status="succeeded",
            outcome="completed",
            duration_ms=20,
            error_code=None,
            failed_node_id=None,
            rows_inserted=100,
            rows_updated=0,
            rows_deleted=0,
            rows_unchanged=0,
            target="draft",
        )
    )
    stats.add_fact(
        RunFact(
            job_id="job_landscape_old",
            channel_id=active["id"],
            finished_at=now - timedelta(days=10),
            trigger_kind="manual",
            status="succeeded",
            outcome="completed",
            duration_ms=20,
            error_code=None,
            failed_node_id=None,
            rows_inserted=500,
            rows_updated=0,
            rows_deleted=0,
            rows_unchanged=0,
            target="published",
        )
    )

    data = client.get("/domains/landscape").json()
    by_id = {item["id"]: item for item in data["assets"]}
    assert by_id[hot["id"]]["status"] == "serving"
    assert by_id[stale["id"]]["status"] == "not_serving"
    assert by_id[active["id"]]["status"] == "active"
    assert by_id[draft["id"]]["status"] == "draft"

    act = client.get("/domains/landscape/activity").json()
    act_by_id = {item["id"]: item for item in act["assets"]}
    assert set(act_by_id) == set(by_id)
    assert act_by_id[hot["id"]]["calls_7d"] == 2
    assert act_by_id[hot["id"]]["row_estimate"] == 1250
    assert act_by_id[hot["id"]]["runs_7d"] == 0
    assert act_by_id[stale["id"]]["calls_7d"] == 0
    assert act_by_id[stale["id"]]["row_estimate"] is None
    assert act_by_id[active["id"]]["calls_7d"] == 0
    assert act_by_id[active["id"]]["row_estimate"] is None
    assert act_by_id[active["id"]]["runs_7d"] == 2
    assert act_by_id[active["id"]]["rows_written_7d"] == 7
    assert act_by_id[draft["id"]]["runs_7d"] == 0


def test_landscape_filters_hidden_objects_and_reference_attributes(
    client: TestClient,
) -> None:
    roles = get_role_store()
    users = get_user_store()
    for name, permissions in (
        ("graph-reader", ["entity:read", "channel:read"]),
        ("channel-reader", ["channel:read"]),
    ):
        role_id = f"role_{name}"
        roles.insert(
            RoleRecord(
                id=role_id,
                key=name,
                name=name,
                permissions=["console:access", *permissions],
            )
        )
        users.create_user(
            account=name,
            display_name=name,
            password_hash=hash_password("s3cret-pass"),
            role_id=role_id,
            status="active",
        )

    source = _create_entity(client, table_name="visible_src", name="Visible Source")
    target = _create_entity(client, table_name="visible_tgt", name="Visible Target")
    hidden = _create_entity(client, table_name="hidden_tgt", name="Hidden Target")
    channel = _create_channel(client, name="Channel")
    get_channel_store().replace_draft(
        channel["id"],
        base_revision=channel["draft_revision"],
        graph={
            "nodes": [
                {"type": "read.entity", "config": {"entity_id": target["id"]}},
                {"type": "read.entity", "config": {"entity_id": hidden["id"]}},
            ]
        },
        now=utc_now(),
    )

    for entity, refs in (
        (
            source,
            [
                ("visible_ref", "Visible Reference", target["id"]),
                ("hidden_ref", "Hidden Reference", target["id"]),
                ("target_ref", "Hidden Target Reference", hidden["id"]),
            ],
        ),
        (target, []),
    ):
        version = get_entity_store().current_version(entity["id"])
        assert version is not None
        attrs = [
            replace(version.attributes[0], attribute_id="att_id"),
            *(
                AttributeRecord(
                    name=name,
                    type="reference",
                    display_name=label,
                    target_entity_id=target_id,
                    attribute_id=f"att_{name}",
                )
                for name, label, target_id in refs
            ),
        ]
        get_entity_store().save_version(
            replace(
                version,
                attributes=attrs,
                materialized_attributes=[attribute_to_stored(attr) for attr in attrs],
                publish_status="published",
            )
        )
        profile_response = client.post(
            f"/entities/{entity['id']}/access/profiles",
            json={
                "key": "graph_reader",
                "name": "Graph Reader",
                "columns": [
                    {"attribute_id": attr.attribute_id, "level": "clear"}
                    for attr in attrs
                    if attr.name != "hidden_ref"
                ],
            },
        )
        assert profile_response.status_code == 201, profile_response.text
        grant = client.post(
            f"/entities/{entity['id']}/access/grants",
            json={
                "subject": {"type": "role", "id": "role_graph-reader"},
                "profile_id": profile_response.json()["profile"]["id"],
                "actions": ["read"],
            },
        )
        assert grant.status_code == 201, grant.text

    assert client.post(
        "/auth/login", json={"account": "graph-reader", "password": "s3cret-pass"}
    ).status_code == 200
    response = client.get("/domains/landscape")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["domains"] == []
    assert {item["id"] for item in data["assets"]} == {
        source["id"], target["id"], channel["id"]
    }
    assert len(data["edges"]) == 2
    assert {
        (item["source"], item["target"], item["kind"]): item["attributes"]
        for item in data["edges"]
    } == {
        (source["id"], target["id"], "reference"): ["Visible Reference"],
        (channel["id"], target["id"], "read"): [],
    }

    assert client.post(
        "/auth/login", json={"account": "channel-reader", "password": "s3cret-pass"}
    ).status_code == 200
    response = client.get("/domains/landscape")
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["assets"]] == [channel["id"]]
    assert response.json()["edges"] == []


def test_relations_published_draft_rule_and_outside_ends(client: TestClient) -> None:
    dom_a = client.post("/domains", json={"name": "Domain A"}).json()["domain"]
    dom_a_sub = client.post(
        "/domains", json={"name": "Domain A Sub", "parent_id": dom_a["id"]}
    ).json()["domain"]
    dom_b = client.post("/domains", json={"name": "Domain B"}).json()["domain"]

    e_in = _create_entity(client, table_name="e_in", name="E In", domain_id=dom_a["id"])
    e_sub = _create_entity(
        client,
        table_name="e_sub",
        name="E Sub",
        domain_id=dom_a_sub["id"],
        extra_attrs=[
            {
                "name": "in_id",
                "display_name": "In Ref",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_in["id"]},
            }
        ],
    )
    e_out_written = _create_entity(
        client, table_name="e_out_w", name="E Out Written", domain_id=dom_b["id"]
    )
    e_out_ref_in = _create_entity(
        client,
        table_name="e_out_r",
        name="E Out Ref In",
        domain_id=dom_b["id"],
        extra_attrs=[
            {
                "name": "in_id",
                "display_name": "In Ref",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_in["id"]},
            }
        ],
    )
    e_isolated = _create_entity(
        client, table_name="e_iso", name="E Isolated", domain_id=dom_a["id"]
    )

    ch_in = _create_channel(client, name="Ch In", domain_id=dom_a["id"])
    ch_out_reader = _create_channel(
        client, name="Ch Out Reader", domain_id=dom_b["id"]
    )
    ch_out_callee = _create_channel(
        client, name="Ch Out Callee", domain_id=dom_b["id"]
    )
    ch_out_caller = _create_channel(
        client, name="Ch Out Caller", domain_id=dom_b["id"]
    )
    ch_isolated = _create_channel(
        client, name="Ch Isolated", domain_id=dom_a["id"]
    )
    # Published channel whose draft alone references e_in -> MUST be absent
    ch_pub_draft_only = _create_channel(
        client, name="Ch Pub Draft Only", domain_id=dom_b["id"]
    )
    _set_channel_graph(
        client,
        ch_pub_draft_only,
        nodes=[
            {
                "id": "n1",
                "ref": "trig",
                "type": "trigger.manual",
                "name": "Manual",
                "position": {"x": 0, "y": 0},
                "config": {},
            }
        ],
        publish=True,
    )
    _set_channel_graph(
        client,
        ch_pub_draft_only,
        nodes=[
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
                "ref": "rd",
                "type": "read.changes",
                "name": "Read E In",
                "position": {"x": 200, "y": 0},
                "config": {"entity_id": e_in["id"]},
            },
        ],
        edges=[
            {
                "id": "e1",
                "source": {"node_id": "n1", "port": "out"},
                "target": {"node_id": "n2", "port": "in"},
            }
        ],
        publish=False,
    )

    # ch_in writes outside entity e_out_written and calls outside ch_out_callee
    _set_channel_graph(
        client,
        ch_in,
        nodes=[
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
                "name": "Write Out",
                "position": {"x": 200, "y": 0},
                "config": {
                    "entity_id": e_out_written["id"],
                    "mode": "upsert",
                    "key_mapping": {"id": "{{ nodes.trig.id }}"},
                    "field_mappings": {},
                },
            },
            {
                "id": "n3",
                "ref": "call",
                "type": "action.call_channel",
                "name": "Call Out",
                "position": {"x": 400, "y": 0},
                "config": {"channel_id": ch_out_callee["id"], "inputs": {}},
            },
        ],
        edges=[
            {
                "id": "e1",
                "source": {"node_id": "n1", "port": "out"},
                "target": {"node_id": "n2", "port": "in"},
            }
        ],
    )
    # ch_out_reader reads e_in
    _set_channel_graph(
        client,
        ch_out_reader,
        nodes=[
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
                "ref": "rd",
                "type": "read.changes",
                "name": "Read In",
                "position": {"x": 200, "y": 0},
                "config": {"entity_id": e_in["id"]},
            },
        ],
        edges=[
            {
                "id": "e1",
                "source": {"node_id": "n1", "port": "out"},
                "target": {"node_id": "n2", "port": "in"},
            }
        ],
    )
    # ch_out_caller calls ch_in
    _set_channel_graph(
        client,
        ch_out_caller,
        nodes=[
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
                "ref": "call",
                "type": "action.call_channel",
                "name": "Call In",
                "position": {"x": 200, "y": 0},
                "config": {"channel_id": ch_in["id"], "inputs": {}},
            },
        ],
        edges=[
            {
                "id": "e1",
                "source": {"node_id": "n1", "port": "out"},
                "target": {"node_id": "n2", "port": "in"},
            }
        ],
    )

    # Default: include_subdomains=true, include_isolated=false
    res = client.get(f"/domains/{dom_a['id']}/relations")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["isolated_entity_count"] == 1
    assert data["isolated_channel_count"] == 1

    ent_ids = {e["id"] for e in data["entities"]}
    assert ent_ids == {e_in["id"], e_sub["id"], e_out_written["id"], e_out_ref_in["id"]}
    assert e_isolated["id"] not in ent_ids

    ch_ids = {c["id"] for c in data["channels"]}
    assert ch_ids == {
        ch_in["id"],
        ch_out_reader["id"],
        ch_out_callee["id"],
        ch_out_caller["id"],
    }
    assert ch_isolated["id"] not in ch_ids
    assert ch_pub_draft_only["id"] not in ch_ids

    assert {(e["channel_id"], e["entity_id"], e["role"]) for e in data["edges"]} == {
        (ch_in["id"], e_out_written["id"], "write"),
        (ch_out_reader["id"], e_in["id"], "read"),
    }
    assert {(c["channel_id"], c["target_channel_id"]) for c in data["channel_calls"]} == {
        (ch_in["id"], ch_out_callee["id"]),
        (ch_out_caller["id"], ch_in["id"]),
    }

    # include_isolated=true includes isolated nodes AND still reports isolated counts
    res_iso = client.get(
        f"/domains/{dom_a['id']}/relations", params={"include_isolated": "true"}
    )
    assert res_iso.status_code == 200
    iso_data = res_iso.json()
    assert iso_data["isolated_entity_count"] == 1
    assert iso_data["isolated_channel_count"] == 1
    assert e_isolated["id"] in {e["id"] for e in iso_data["entities"]}
    assert ch_isolated["id"] in {c["id"] for c in iso_data["channels"]}

    # include_subdomains=false: e_sub is still drawn as an outside node because it references e_in,
    # with in_domain=False; an isolated entity only in dom_a_sub is excluded.
    e_sub_iso = _create_entity(
        client, table_name="e_sub_iso", name="E Sub Iso", domain_id=dom_a_sub["id"]
    )
    res_nosub = client.get(
        f"/domains/{dom_a['id']}/relations",
        params={"include_subdomains": "false", "include_isolated": "true"},
    )
    assert res_nosub.status_code == 200
    nosub_ents = {e["id"]: e for e in res_nosub.json()["entities"]}
    assert nosub_ents[e_sub["id"]]["in_domain"] is False
    assert e_sub_iso["id"] not in nosub_ents


def test_relations_over_500_channels_no_truncation(client: TestClient) -> None:
    dom = client.post("/domains", json={"name": "Large Domain"}).json()["domain"]
    now = utc_now()
    ch_store = get_channel_store()
    for i in range(510):
        ch_store.create(
            ChannelRecord(
                id=f"chn_bulk_{i:04d}",
                name=f"Bulk Channel {i:04d}",
                description=None,
                active=False,
                domain_id=dom["id"],
                draft_revision=1,
                draft_graph={"settings": {}, "nodes": [], "edges": []},
                draft_trigger_type=None,
                published_version_number=None,
                published_trigger_type=None,
                draft_ahead=True,
                failure_streak=0,
                draft_updated_at=now,
                created_at=now,
                updated_at=now,
            )
        )

    res = client.get(
        f"/domains/{dom['id']}/relations", params={"include_isolated": "true"}
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["isolated_channel_count"] == 510
    assert len(data["channels"]) == 510


def test_relations_and_get_domain_relaxed_read_permissions(client: TestClient) -> None:
    roles = get_role_store()
    roles.insert(
        RoleRecord(
            id="role_only_ent",
            key="only_ent",
            name="Only Entity Read",
            permissions=["console:access", "entity:read"],
        )
    )
    roles.insert(
        RoleRecord(
            id="role_only_dom",
            key="only_dom",
            name="Only Domain Read",
            permissions=["console:access", "domain:read"],
        )
    )
    roles.insert(
        RoleRecord(
            id="role_none",
            key="no_read",
            name="No Read",
            permissions=["console:access"],
        )
    )
    users = get_user_store()
    for acct, rid in (
        ("only-ent-u", "role_only_ent"),
        ("only-dom-u", "role_only_dom"),
        ("no-read-u", "role_none"),
    ):
        users.create_user(
            account=acct,
            display_name=acct,
            password_hash=hash_password("s3cret-pass"),
            role_id=rid,
            status="active",
        )

    dom = client.post("/domains", json={"name": "Perm Dom"}).json()["domain"]
    e1 = _create_entity(client, table_name="perm_e1", name="Perm E1", domain_id=dom["id"])
    e2_hidden = _create_entity(
        client, table_name="perm_e2", name="Perm E2 Hidden", domain_id=dom["id"]
    )
    # Grant only-ent-u read access on e1 (but not e2_hidden)
    from dataclasses import replace as dc_replace
    from backend.entity.records import attribute_to_stored

    ver_e1 = get_entity_store().current_version(e1["id"])
    assert ver_e1 is not None
    stamped = [dc_replace(ver_e1.attributes[0], attribute_id="att_id")]
    ver_e1.attributes = stamped
    ver_e1.materialized_attributes = [attribute_to_stored(a) for a in stamped]
    ver_e1.publish_status = "published"
    get_entity_store().save_version(ver_e1)

    prof_res = client.post(
        f"/entities/{e1['id']}/access/profiles",
        json={
            "key": "reader_profile",
            "name": "Reader Profile",
            "columns": [{"attribute_id": "att_id", "level": "clear"}],
        },
    )
    assert prof_res.status_code == 201, prof_res.text
    profile_id = prof_res.json()["profile"]["id"]
    grant_res = client.post(
        f"/entities/{e1['id']}/access/grants",
        json={
            "subject": {"type": "role", "id": "role_only_ent"},
            "profile_id": profile_id,
            "actions": ["read"],
        },
    )
    assert grant_res.status_code == 201, grant_res.text
    assert e2_hidden["id"] != e1["id"]
    ch1 = _create_channel(client, name="Perm Ch1", domain_id=dom["id"])
    _set_channel_graph(
        client,
        ch1,
        nodes=[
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
        edges=[
            {
                "id": "e1",
                "source": {"node_id": "n1", "port": "out"},
                "target": {"node_id": "n2", "port": "in"},
            }
        ],
    )

    # 1. Only entity:read
    assert client.post(
        "/auth/login", json={"account": "only-ent-u", "password": "s3cret-pass"}
    ).status_code == 200
    assert client.get(f"/domains/{dom['id']}").status_code == 200
    assert client.get("/domains/tree").status_code == 200
    assert client.get("/domains/couplings").status_code == 200
    rel_ent = client.get(
        f"/domains/{dom['id']}/relations", params={"include_isolated": "true"}
    )
    assert rel_ent.status_code == 200
    assert [e["id"] for e in rel_ent.json()["entities"]] == [e1["id"]]
    assert rel_ent.json()["channels"] == []
    assert rel_ent.json()["edges"] == []

    # 2. Only domain:read
    assert client.post(
        "/auth/login", json={"account": "only-dom-u", "password": "s3cret-pass"}
    ).status_code == 200
    rel_dom = client.get(
        f"/domains/{dom['id']}/relations", params={"include_isolated": "true"}
    )
    assert rel_dom.status_code == 200
    assert rel_dom.json()["entities"] == []
    assert rel_dom.json()["channels"] == []
    assert rel_dom.json()["isolated_entity_count"] == 0
    assert rel_dom.json()["isolated_channel_count"] == 0
    assert client.get("/domains/couplings").json()["couplings"] == []
    assert client.get("/domains/landscape").json() == {
        "domains": [{"id": dom["id"], "name": dom["name"], "parent_id": None}],
        "assets": [],
        "edges": [],
    }

    # 3. None of the read permissions -> 403
    assert client.post(
        "/auth/login", json={"account": "no-read-u", "password": "s3cret-pass"}
    ).status_code == 200
    assert client.get(f"/domains/{dom['id']}").status_code == 403
    assert client.get(f"/domains/{dom['id']}/relations").status_code == 403
    assert client.get("/domains/couplings").status_code == 403
    assert client.get("/domains/landscape").status_code == 403


def test_couplings_counts_exclusions_and_visibility(client: TestClient) -> None:
    dom_a = client.post("/domains", json={"name": "Dom A"}).json()["domain"]
    dom_b = client.post("/domains", json={"name": "Dom B"}).json()["domain"]

    e_a1 = _create_entity(client, table_name="ca1", name="CA1", domain_id=dom_a["id"])
    e_a2 = _create_entity(
        client,
        table_name="ca2",
        name="CA2",
        domain_id=dom_a["id"],
        extra_attrs=[
            {
                "name": "a1_id",
                "display_name": "Same Dom",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_a1["id"]},
            }
        ],
    )
    e_b1 = _create_entity(
        client,
        table_name="cb1",
        name="CB1",
        domain_id=dom_b["id"],
        extra_attrs=[
            {
                "name": "a1_id",
                "display_name": "Ref A1",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_a1["id"]},
            }
        ],
    )
    e_uncat = _create_entity(
        client,
        table_name="cuncat",
        name="CUncat",
        domain_id=None,
        extra_attrs=[
            {
                "name": "a1_id",
                "display_name": "Ref A1",
                "type": "reference",
                "required": False,
                "unique": False,
                "indexed": False,
                "business_key": False,
                "config": {"target_entity_id": e_a1["id"]},
            }
        ],
    )

    ch_a = _create_channel(client, name="Ch A", domain_id=dom_a["id"])
    ch_b = _create_channel(client, name="Ch B", domain_id=dom_b["id"])
    ch_uncat = _create_channel(client, name="Ch Uncat", domain_id=None)

    # ch_a: reads e_b1 (A->B read=1), writes e_b1 (A->B write=1), writes e_a2 (same-domain, excluded), calls ch_b (A->B call=1)
    _set_channel_graph(
        client,
        ch_a,
        nodes=[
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
                "ref": "rd",
                "type": "read.changes",
                "name": "Read B1",
                "position": {"x": 100, "y": 0},
                "config": {"entity_id": e_b1["id"]},
            },
            {
                "id": "n3",
                "ref": "wr",
                "type": "write.entity",
                "name": "Write B1",
                "position": {"x": 200, "y": 0},
                "config": {
                    "entity_id": e_b1["id"],
                    "mode": "upsert",
                    "key_mapping": {"id": "{{ nodes.trig.id }}"},
                    "field_mappings": {},
                },
            },
            {
                "id": "n4",
                "ref": "wr_same",
                "type": "write.entity",
                "name": "Write A2",
                "position": {"x": 300, "y": 0},
                "config": {
                    "entity_id": e_a2["id"],
                    "mode": "upsert",
                    "key_mapping": {"id": "{{ nodes.trig.id }}"},
                    "field_mappings": {},
                },
            },
            {
                "id": "n5",
                "ref": "call",
                "type": "action.call_channel",
                "name": "Call B",
                "position": {"x": 400, "y": 0},
                "config": {"channel_id": ch_b["id"], "inputs": {}},
            },
        ],
    )
    # ch_uncat writes e_b1 -> excluded because ch_uncat is uncategorized
    _set_channel_graph(
        client,
        ch_uncat,
        nodes=[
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
                "name": "Write B1",
                "position": {"x": 100, "y": 0},
                "config": {
                    "entity_id": e_b1["id"],
                    "mode": "upsert",
                    "key_mapping": {"id": "{{ nodes.trig.id }}"},
                    "field_mappings": {},
                },
            },
        ],
    )
    assert e_uncat["domain"] is None

    res = client.get("/domains/couplings")
    assert res.status_code == 200, res.text
    couplings = {
        (c["source_domain_id"], c["target_domain_id"]): c
        for c in res.json()["couplings"]
    }
    assert set(couplings.keys()) == {
        (dom_a["id"], dom_b["id"]),
        (dom_b["id"], dom_a["id"]),
    }
    assert couplings[(dom_a["id"], dom_b["id"])] == {
        "source_domain_id": dom_a["id"],
        "target_domain_id": dom_b["id"],
        "entity_reference_count": 0,
        "channel_read_count": 1,
        "channel_write_count": 1,
        "channel_call_count": 1,
    }
    assert couplings[(dom_b["id"], dom_a["id"])] == {
        "source_domain_id": dom_b["id"],
        "target_domain_id": dom_a["id"],
        "entity_reference_count": 1,
        "channel_read_count": 0,
        "channel_write_count": 0,
        "channel_call_count": 0,
    }


def test_transfer_assets_subdomains_uncategorized_and_errors(client: TestClient) -> None:
    src = client.post("/domains", json={"name": "Source"}).json()["domain"]
    dst = client.post("/domains", json={"name": "Target"}).json()["domain"]
    sub1 = client.post(
        "/domains", json={"name": "Sub1", "parent_id": src["id"]}
    ).json()["domain"]
    grand = client.post(
        "/domains", json={"name": "Grand", "parent_id": sub1["id"]}
    ).json()["domain"]

    e_src = _create_entity(client, table_name="t_src", name="T Src", domain_id=src["id"])
    e_sub = _create_entity(client, table_name="t_sub", name="T Sub", domain_id=sub1["id"])
    ch_src = _create_channel(client, name="Ch Src", domain_id=src["id"])

    # 1. Nothing selected -> 422 DOMAIN_TRANSFER_INVALID
    bad_none = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": dst["id"],
            "move_subdomains": False,
            "move_entities": False,
            "move_channels": False,
            "delete_source": False,
        },
    )
    assert bad_none.status_code == 422
    assert bad_none.json()["code"] == "DOMAIN_TRANSFER_INVALID"

    # 2. Target inside source subtree while move_subdomains=true -> 422 DOMAIN_CYCLE_INVALID
    bad_cycle = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": grand["id"],
            "move_subdomains": True,
            "move_entities": False,
            "move_channels": False,
            "delete_source": False,
        },
    )
    assert bad_cycle.status_code == 422
    assert bad_cycle.json()["code"] == "DOMAIN_CYCLE_INVALID"

    # 3. Name conflict on target rejects everything and lists conflicting_names
    conflict_sub = client.post(
        "/domains", json={"name": "sub1", "parent_id": dst["id"]}
    ).json()["domain"]
    bad_conflict = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": dst["id"],
            "move_subdomains": True,
            "move_entities": True,
            "move_channels": True,
            "delete_source": False,
        },
    )
    assert bad_conflict.status_code == 409
    assert bad_conflict.json()["code"] == "DOMAIN_NAME_CONFLICT"
    assert bad_conflict.json()["conflicting_names"] == ["Sub1"]
    assert client.get(f"/entities/{e_src['id']}").json()["entity"]["domain"]["id"] == src["id"]
    assert client.delete(f"/domains/{conflict_sub['id']}").status_code == 204

    # 4. delete_source=true with leftovers -> 409 DOMAIN_IN_USE and rolls back
    bad_in_use = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": dst["id"],
            "move_subdomains": False,
            "move_entities": True,
            "move_channels": False,
            "delete_source": True,
        },
    )
    assert bad_in_use.status_code == 409
    assert bad_in_use.json()["code"] == "DOMAIN_IN_USE"
    assert client.get(f"/entities/{e_src['id']}").json()["entity"]["domain"]["id"] == src["id"]

    # 5. Assets only to dst
    ok_assets = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": dst["id"],
            "move_subdomains": False,
            "move_entities": True,
            "move_channels": True,
            "delete_source": False,
        },
    )
    assert ok_assets.status_code == 200, ok_assets.text
    assert ok_assets.json() == {
        "moved_subdomain_count": 0,
        "moved_entity_count": 1,
        "moved_channel_count": 1,
        "deleted": False,
    }
    assert client.get(f"/entities/{e_src['id']}").json()["entity"]["domain"]["id"] == dst["id"]
    assert client.get(f"/channels/{ch_src['id']}").json()["channel"]["domain"]["id"] == dst["id"]
    # Subdomain and its asset stayed under src
    assert client.get(f"/domains/{sub1['id']}").json()["domain"]["parent_id"] == src["id"]
    assert client.get(f"/entities/{e_sub['id']}").json()["entity"]["domain"]["id"] == sub1["id"]

    # 6. Subdomains + delete_source=true to root/uncategorized (target_domain_id=None)
    ok_sub_del = client.post(
        f"/domains/{src['id']}/transfer",
        json={
            "target_domain_id": None,
            "move_subdomains": True,
            "move_entities": True,
            "move_channels": True,
            "delete_source": True,
        },
    )
    assert ok_sub_del.status_code == 200, ok_sub_del.text
    assert ok_sub_del.json() == {
        "moved_subdomain_count": 1,
        "moved_entity_count": 0,
        "moved_channel_count": 0,
        "deleted": True,
    }
    assert client.get(f"/domains/{src['id']}").status_code == 404
    assert client.get(f"/domains/{sub1['id']}").json()["domain"]["parent_id"] is None
    assert client.get(f"/domains/{grand['id']}").json()["domain"]["parent_id"] == sub1["id"]

    # Transferring dst's assets to Uncategorized (target_domain_id=None)
    ok_uncat = client.post(
        f"/domains/{dst['id']}/transfer",
        json={
            "target_domain_id": None,
            "move_subdomains": False,
            "move_entities": True,
            "move_channels": True,
            "delete_source": True,
        },
    )
    assert ok_uncat.status_code == 200
    assert ok_uncat.json() == {
        "moved_subdomain_count": 0,
        "moved_entity_count": 1,
        "moved_channel_count": 1,
        "deleted": True,
    }
    assert client.get(f"/entities/{e_src['id']}").json()["entity"]["domain"] is None
    assert client.get(f"/channels/{ch_src['id']}").json()["channel"]["domain"] is None

    # One audit event per transfer, no per-asset assign events
    transfer_events, _ = get_audit_store().list_events(
        action="transfer", resource_type="domain", limit=50
    )
    assert len(transfer_events) == 3
    assign_events, _ = get_audit_store().list_events(
        action="entity.domain_assign", limit=50
    )
    assert len(assign_events) == 0


def test_sql_relations_couplings_transfer_and_slice04_readers_pg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import create_engine, text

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

    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_settings_cache()
    reset_db_singletons()
    reset_domain_store()
    migrate_with_advisory_lock(db_url)

    eng = create_engine(db_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE channel_call_refs, channel_entity_refs, "
                "channel_versions, channels, entity_versions, business_entities, "
                "domains, audit_events RESTART IDENTITY CASCADE"
            )
        )
    eng.dispose()

    try:
        dom_store = get_domain_store()
        ent_store = get_entity_store()
        ch_store = get_channel_store()
        assert isinstance(dom_store, SqlDomainStore)
        assert isinstance(ent_store, SqlEntityStore)
        assert isinstance(ch_store, SqlChannelStore)

        now = datetime.now(timezone.utc)
        d_src = dom_store.create(
            DomainRecord(
                id=new_domain_id(),
                name="SQL Source",
                name_key="sql source",
                description=None,
                parent_id=None,
                sort_order=0,
                created_at=now,
                updated_at=now,
            )
        )
        d_sub = dom_store.create(
            DomainRecord(
                id=new_domain_id(),
                name="SQL Sub",
                name_key="sql sub",
                description=None,
                parent_id=d_src.id,
                sort_order=0,
                created_at=now,
                updated_at=now,
            )
        )
        d_dst = dom_store.create(
            DomainRecord(
                id=new_domain_id(),
                name="SQL Target",
                name_key="sql target",
                description=None,
                parent_id=None,
                sort_order=1,
                created_at=now,
                updated_at=now,
            )
        )

        e1 = BusinessEntityRecord(
            id="ent_sql_1",
            name="SQL Entity 1",
            table_name="sql_entity_1",
            description="",
            domain_id=d_src.id,
            title_attribute=None,
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        )
        ev1 = EntityVersionRecord(
            id="ver_sql_1",
            entity_id=e1.id,
            version=1,
            publish_status="published",
            attributes=[
                AttributeRecord(
                    name="id",
                    display_name="ID",
                    type="string",
                    required=True,
                    unique=True,
                    indexed=False,
                    business_key=True,
                )
            ],
            materialized_attributes=[],
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        )
        ent_store.create_entity(e1, ev1)

        e2 = BusinessEntityRecord(
            id="ent_sql_2",
            name="SQL Entity 2",
            table_name="sql_entity_2",
            description="",
            domain_id=d_dst.id,
            title_attribute=None,
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        )
        ev2 = EntityVersionRecord(
            id="ver_sql_2",
            entity_id=e2.id,
            version=1,
            publish_status="unpublished",
            attributes=[
                AttributeRecord(
                    name="id",
                    display_name="ID",
                    type="string",
                    required=True,
                    unique=True,
                    indexed=False,
                    business_key=True,
                ),
                AttributeRecord(
                    name="e1_id",
                    display_name="E1 Ref",
                    type="reference",
                    required=False,
                    unique=False,
                    indexed=False,
                    business_key=False,
                    target_entity_id=e1.id,
                ),
            ],
            materialized_attributes=[],
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        )
        ent_store.create_entity(e2, ev2)

        ch1 = ch_store.create(
            ChannelRecord(
                id="chn_sql_1",
                name="SQL Ch 1",
                description=None,
                active=False,
                domain_id=d_src.id,
                draft_revision=1,
                draft_graph={
                    "settings": {},
                    "nodes": [
                        {
                            "id": "n1",
                            "ref": "wr",
                            "type": "write.entity",
                            "name": "W",
                            "position": {"x": 0, "y": 0},
                            "config": {"entity_id": e2.id},
                        },
                        {
                            "id": "n2",
                            "ref": "call",
                            "type": "action.call_channel",
                            "name": "C",
                            "position": {"x": 100, "y": 0},
                            "config": {"channel_id": "chn_sql_2"},
                        },
                    ],
                    "edges": [],
                },
                draft_trigger_type="trigger.manual",
                published_version_number=None,
                published_trigger_type=None,
                draft_ahead=True,
                failure_streak=0,
                draft_updated_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        ch2 = ch_store.create(
            ChannelRecord(
                id="chn_sql_2",
                name="SQL Ch 2",
                description=None,
                active=True,
                    domain_id=d_dst.id,
                    draft_revision=1,
                    draft_graph={
                        "settings": {},
                        "nodes": [
                            {
                                "id": "n1",
                                "ref": "trig",
                                "type": "trigger.manual",
                                "name": "Manual",
                                "position": {"x": 0, "y": 0},
                                "config": {},
                            }
                        ],
                        "edges": [],
                    },
                    draft_trigger_type="trigger.manual",
                published_version_number=None,
                published_trigger_type=None,
                draft_ahead=True,
                failure_streak=0,
                draft_updated_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        ch_store.publish_version(
            ch2.id,
            draft_revision=1,
            published_at=now,
            published_by_user_id="usr_admin",
        )

        # Exercise slice 04 SQL readers and grouped counts against refraq_test
        assert len(ch_store.list_effective_entity_refs()) == 1
        assert len(ch_store.list_effective_call_refs()) == 1
        ref_attrs = ent_store.list_current_reference_attrs()
        assert len(ref_attrs) == 1
        assert ref_attrs[0].entity_id == e2.id
        assert ref_attrs[0].target_entity_id == e1.id

        ent_by_dom, ent_uncat = ent_store.count_by_domain_grouped()
        assert ent_by_dom == {d_src.id: 1, d_dst.id: 1}
        assert ent_uncat == 0
        ent_total, ent_status, ent_pub = ent_store.facet_summary()
        assert ent_total == 2
        assert ent_status["serving"] == 1
        assert ent_pub["published"] == 1

        ch_by_dom, ch_uncat = ch_store.count_by_domain_grouped()
        assert ch_by_dom == {d_src.id: 1, d_dst.id: 1}
        assert ch_uncat == 0
        ch_total, ch_state, ch_trig = ch_store.facet_summary()
        assert ch_total == 2
        assert ch_state["active"] == 1
        assert ch_trig["trigger.manual"] == 1

        # Exercise _DomainRelations against SQL stores
        from backend.admin.user_store import UserRecord
        from backend.domain_composition import bind_domain_ports

        seed_roles(get_role_store())
        role_admin = get_role_store().get_by_key(SUPER_ADMIN_KEY)
        assert role_admin is not None
        bind_domain_ports()
        admin_user = UserRecord(
            id="usr_admin",
            account="admin",
            display_name="Admin",
            password_hash=None,
            role_id=role_admin.id,
            status="active",
            created_at=now,
        )
        rel_adapter = _DomainRelations()
        rel_payload = rel_adapter.build_relations(
            admin_user,
            domain_ids=frozenset({d_src.id, d_sub.id}),
            include_entities=True,
            include_channels=True,
            include_isolated=False,
        )
        assert len(rel_payload["edges"]) == 1
        assert len(rel_payload["entity_references"]) == 1
        assert len(rel_payload["channel_calls"]) == 1

        couplings = rel_adapter.build_couplings(
            admin_user, include_entities=True, include_channels=True
        )
        assert len(couplings) == 2
        assets, edges = rel_adapter.build_landscape(
            admin_user, include_entities=True, include_channels=True
        )
        assert {(asset["id"], asset["domain_id"]) for asset in assets} == {
            (e1.id, d_src.id), (e2.id, d_dst.id), (ch1.id, d_src.id), (ch2.id, d_dst.id)
        }
        by_id = {asset["id"]: asset for asset in assets}
        assert by_id[e1.id]["status"] == "serving"
        assert by_id[e2.id]["status"] == "not_serving"
        assert by_id[ch1.id]["status"] == "draft"
        assert by_id[ch2.id]["status"] == "active"
        act_rows = rel_adapter.build_landscape_activity(
            admin_user, include_entities=True, include_channels=True
        )
        act_by_id = {row["id"]: row for row in act_rows}
        assert act_by_id[e1.id]["row_estimate"] is None
        assert act_by_id[ch2.id]["runs_7d"] == 0
        assert {(edge["source"], edge["target"], edge["kind"]) for edge in edges} == {
            (e2.id, e1.id, "reference"),
            (ch1.id, e2.id, "write"),
            (ch1.id, ch2.id, "call"),
        }

        # Atomic rollback in SqlDomainStore.transfer when delete_source=True fails with DomainInUse
        with pytest.raises(DomainInUse):
            transfer_domain(
                d_src.id,
                target_domain_id=d_dst.id,
                move_subdomains=False,
                move_entities=True,
                move_channels=True,
                delete_source=True,
                actor_user_id=None,
                actor_token_id=None,
            )
        # Verify entity, channel, and audit rolled back completely
        assert ent_store.get_entity(e1.id).domain_id == d_src.id
        assert ch_store.get(ch1.id).domain_id == d_src.id
        assert get_audit_store().list_events(action="transfer", limit=10)[0] == []

        # Atomic commit in SqlDomainStore.transfer
        res = transfer_domain(
            d_src.id,
            target_domain_id=d_dst.id,
            move_subdomains=True,
            move_entities=True,
            move_channels=True,
            delete_source=True,
            actor_user_id=None,
            actor_token_id=None,
        )
        assert res == {
            "moved_subdomain_count": 1,
            "moved_entity_count": 1,
            "moved_channel_count": 1,
            "deleted": True,
        }
        assert dom_store.get(d_src.id) is None
        assert dom_store.get(d_sub.id).parent_id == d_dst.id
        assert ent_store.get_entity(e1.id).domain_id == d_dst.id
        assert ch_store.get(ch1.id).domain_id == d_dst.id
        events, _ = get_audit_store().list_events(action="transfer", limit=10)
        assert len(events) == 1
    finally:
        reset_domain_store()
        reset_db_singletons()
        reset_settings_cache()
