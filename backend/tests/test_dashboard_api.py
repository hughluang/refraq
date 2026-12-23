"""Tests for /console/dashboard layout CRUD, validation, RBAC crop, and /console/dashboard/signals."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.admin.permissions import CATALOG_REVISION
from backend.admin.federation.pending_store import get_pending_store
from backend.admin.federation.spec import PendingRecord
from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.jobs.store import claim_queued, create_queued_job, mark_failed
from backend.main import app
from backend.metadata.source_schedules import seed_default_source_schedules
from backend.metadata.sources.store import SourceRecord, get_source_store


def _login_as(account: str, role_key: str) -> tuple[TestClient, str]:
    client = TestClient(app)
    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(role_key)
    assert role is not None
    user = get_user_store().create_user(
        account=account,
        display_name=account,
        password_hash=hash_password("pw"),
        role_ids=(role.id,),
        status="active",
        identity_source="local",
    )
    resp = client.post("/auth/login", json={"account": account, "password": "pw"})
    assert resp.status_code == 200
    return client, user.id


def test_default_layout_validation_rbac_crop_and_reset() -> None:
    client, user_id = _login_as("dash_admin", SUPER_ADMIN_KEY)

    res = client.get("/console/dashboard")
    assert res.status_code == 200
    body = res.json()
    assert body["is_customized"] is False
    kinds = [item["kind"] for item in body["items"]]
    assert "attention_signals" in kinds
    assert "entity_serving_health" in kinds
    assert "source_collection_health" in kinds
    assert "metadata_mcp_health" in kinds
    assert len(body["catalog"]) == 15

    # Overlapping items -> 422
    bad_overlap = client.put(
        "/console/dashboard",
        json={
            "schema_version": 1,
            "items": [
                {"id": "w1", "kind": "attention_signals", "x": 0, "y": 0, "w": 6, "h": 3, "config": {}},
                {"id": "w2", "kind": "recent_records", "x": 4, "y": 1, "w": 6, "h": 3, "config": {}},
            ],
        },
    )
    assert bad_overlap.status_code == 422

    # Valid save
    save = client.put(
        "/console/dashboard",
        json={
            "schema_version": 1,
            "items": [
                {"id": "w1", "kind": "entity_serving_health", "x": 0, "y": 0, "w": 6, "h": 4, "config": {"window": "24h"}},
                {"id": "w2", "kind": "recent_records", "x": 6, "y": 0, "w": 6, "h": 3, "config": {}},
            ],
        },
    )
    assert save.status_code == 200
    assert save.json()["is_customized"] is True
    assert len(save.json()["items"]) == 2

    # Downgrade user role to minimal custom role lacking entity:read -> entity_serving_health filtered out on GET
    r_resp = client.post(
        "/roles",
        json={
            "catalog_revision": CATALOG_REVISION,
            "key": "minimal_home",
            "name": "Minimal Home",
            "description": "minimal",
            "permissions": ["console:access", "dashboard:read"],
        },
    )
    assert r_resp.status_code == 201
    minimal_id = r_resp.json()["role"]["id"]
    get_user_store().replace_roles(user_id, (minimal_id,))

    cropped = client.get("/console/dashboard")
    assert cropped.status_code == 200
    assert [it["kind"] for it in cropped.json()["items"]] == ["recent_records"]

    # Forbidden widget on PUT -> 403
    forbidden_put = client.put(
        "/console/dashboard",
        json={
            "schema_version": 1,
            "items": [
                {"id": "w1", "kind": "entity_serving_health", "x": 0, "y": 0, "w": 6, "h": 3, "config": {}},
            ],
        },
    )
    assert forbidden_put.status_code == 403

    # Reset -> is_customized False
    reset = client.delete("/console/dashboard")
    assert reset.status_code == 200
    assert reset.json()["is_customized"] is False


def test_dashboard_signals_aggregation() -> None:
    client, user_id = _login_as("sig_admin", SUPER_ADMIN_KEY)
    now = utc_now()
    get_pending_store().save(
        PendingRecord(
            id="pend_1",
            provider_id="idp_1",
            issuer="https://idp.example.com",
            subject="sub_1",
            email="u1@example.com",
            display_name="User One",
            account_hint=None,
            admission_reason="unmatched",
            attempt_count=1,
            first_seen_at=now,
            last_attempt_at=now,
            expires_at=now + timedelta(days=2),
        )
    )
    src = get_source_store().create_source(
        SourceRecord(
            id="src_sig_1",
            key="sig_pg",
            locator_key="sig_pg",
            name="Sig PG",
            kind="database",
            engine="postgresql",
            status="enabled",
            description=None,
            access_ciphertext="enc",
            access_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    schedules = seed_default_source_schedules(
        src, actor_user_id=user_id, actor_token_id=None
    )
    struct_sched = next(s for s in schedules if s.work_kind == "structure")
    job = create_queued_job(
        kind="structure",
        input={"source_id": src.id},
        created_by=user_id,
        summary="structure sig_pg",
        trigger_kind="schedule",
        trigger_ref=struct_sched.id,
        access_stamp=src.id,
    )
    claim_queued(job.id, claimed_by="w1")
    mark_failed(job.id, error_code="JOB_SECRET_MISSING", error_summary="missing")

    resp = client.get("/console/dashboard/signals")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 2
    codes = {it["code"] for it in data["items"]}
    assert "PENDING_FEDERATED_IDENTITIES" in codes
    assert "JOB_SECRET_MISSING" in codes


def test_dashboard_signal_provider_fault_is_visible(monkeypatch) -> None:
    def boom(user, perms):
        del user, perms
        raise RuntimeError("boom")

    def empty(user, perms):
        del user, perms
        return []

    monkeypatch.setattr(
        "backend.admin.dashboard.signals.get_dashboard_signal_providers",
        lambda: (boom, empty),
    )
    client, _user_id = _login_as("sig_fault", SUPER_ADMIN_KEY)
    resp = client.get("/console/dashboard/signals")
    assert resp.status_code == 200
    failed = [it for it in resp.json()["items"] if it["code"] == "SIGNAL_PROVIDER_FAILED"]
    assert len(failed) == 1
    assert failed[0]["id"] == "signal_provider_failed:boom"
    assert failed[0]["severity"] == "warning"


def test_dashboard_signal_provider_timeout_is_visible(monkeypatch) -> None:
    import threading
    import time

    release = threading.Event()

    def slow(user, perms):
        del user, perms
        release.wait(timeout=2.0)
        return []

    def fast(user, perms):
        del user, perms
        return [
            {
                "id": "fast_item",
                "domain": "metadata",
                "severity": "info",
                "code": "FAST_OK",
                "title": "Fast signal",
                "meta": None,
                "href": "/console",
                "occurred_at": None,
            }
        ]

    monkeypatch.setattr(
        "backend.admin.dashboard.signals.get_dashboard_signal_providers",
        lambda: (slow, fast),
    )
    monkeypatch.setattr(
        "backend.admin.dashboard.signals._SIGNAL_DEADLINE_SECONDS",
        0.05,
    )
    client, _user_id = _login_as("sig_timeout", SUPER_ADMIN_KEY)
    try:
        started = time.monotonic()
        resp = client.get("/console/dashboard/signals")
        elapsed = time.monotonic() - started
    finally:
        release.set()

    assert resp.status_code == 200
    assert elapsed < 0.5
    items = resp.json()["items"]
    codes = {it["code"] for it in items}
    assert "FAST_OK" in codes
    timed_out = [it for it in items if it["code"] == "SIGNAL_PROVIDER_TIMEOUT"]
    assert len(timed_out) == 1
    assert timed_out[0]["id"] == "signal_provider_timeout:slow"
    assert timed_out[0]["severity"] == "warning"


def test_dashboard_vertical_capacity_bounds() -> None:
    from backend.admin.dashboard.catalog import MAX_DASHBOARD_ITEMS, MAX_GRID_ROWS

    client, _user_id = _login_as("bound_admin", SUPER_ADMIN_KEY)

    # 24 full-width h=5 widgets stack up to y=115 (bottom=120 <= 192) -> valid
    stacked = [
        {
            "id": f"w{i}",
            "kind": "biz_entity_data",
            "x": 0,
            "y": i * 5,
            "w": 12,
            "h": 5,
            "config": {},
        }
        for i in range(MAX_DASHBOARD_ITEMS)
    ]
    ok_stack = client.put("/console/dashboard", json={"schema_version": 1, "items": stacked})
    assert ok_stack.status_code == 200

    # Bottom edge == MAX_GRID_ROWS is valid
    ok_edge = client.put(
        "/console/dashboard",
        json={
            "schema_version": 1,
            "items": [
                {
                    "id": "edge_ok",
                    "kind": "attention_signals",
                    "x": 0,
                    "y": MAX_GRID_ROWS - 3,
                    "w": 6,
                    "h": 3,
                    "config": {},
                }
            ],
        },
    )
    assert ok_edge.status_code == 200

    # Bottom edge > MAX_GRID_ROWS -> 422
    bad_edge = client.put(
        "/console/dashboard",
        json={
            "schema_version": 1,
            "items": [
                {
                    "id": "edge_bad",
                    "kind": "attention_signals",
                    "x": 0,
                    "y": MAX_GRID_ROWS - 2,
                    "w": 6,
                    "h": 3,
                    "config": {},
                }
            ],
        },
    )
    assert bad_edge.status_code == 422


def test_place_flow_packs_side_by_side_and_rejects_unplaceable() -> None:
    from backend.admin.dashboard.catalog import GRID_COLUMNS, MAX_GRID_ROWS, _place_flow

    placed = _place_flow(
        [
            ("attention_signals", 6, 3, {}),
            ("recent_records", 6, 3, {"limit": 5}),
        ]
    )
    assert [(item["x"], item["y"], item["w"], item["h"]) for item in placed] == [
        (0, 0, 6, 3),
        (6, 0, 6, 3),
    ]
    assert placed[0]["id"] == "default_attention_signals_1"
    assert placed[1]["kind"] == "recent_records"
    assert placed[1]["config"] == {"limit": 5}

    with pytest.raises(ValueError, match=r"attention_signals \(13x3\)"):
        _place_flow([("attention_signals", GRID_COLUMNS + 1, 3, {})])

    with pytest.raises(ValueError, match=r"recent_records \(6x3\)"):
        _place_flow(
            [
                ("attention_signals", GRID_COLUMNS, MAX_GRID_ROWS, {}),
                ("recent_records", 6, 3, {}),
            ]
        )


def test_default_layout_metadata_mcp_health_follows_widget_permissions() -> None:
    from backend.admin.dashboard.catalog import (
        CATALOG_BY_KIND,
        is_window_permitted,
        synthesize_default_layout,
    )

    minimal = synthesize_default_layout(("console:access", "dashboard:read"))
    assert [item["kind"] for item in minimal] == ["attention_signals", "recent_records"]
    assert [(item["x"], item["y"]) for item in minimal] == [(0, 0), (6, 0)]
    assert all(
        is_window_permitted(CATALOG_BY_KIND[item["kind"]], ("console:access", "dashboard:read"))
        for item in minimal
    )

    for extra in ("metadata:read", "host:read"):
        laid_out = synthesize_default_layout(("console:access", "dashboard:read", extra))
        widget = next(item for item in laid_out if item["kind"] == "metadata_mcp_health")
        assert widget["config"] == {"window": "1h"}
        assert all(
            is_window_permitted(CATALOG_BY_KIND[item["kind"]], ("console:access", "dashboard:read", extra))
            for item in laid_out
        )
