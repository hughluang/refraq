"""Smoke tests for GET /users/facets, GET /jobs/facets, /entities/serving-health, /mcp/metadata/health, and /sources/collection-health."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.entity.access.records import AccessLogRecord
from backend.entity.access.store import get_access_store
from backend.entity.records import AttributeRecord
from backend.entity.service import create_entity
from backend.jobs.store import claim_queued, create_queued_job, mark_failed, mark_succeeded
from backend.main import app
from backend.metadata.source_schedules import seed_default_source_schedules
from backend.metadata.sources.store import SourceRecord, get_source_store


def _make_client_and_admin() -> tuple[TestClient, str]:
    client = TestClient(app)
    users = get_user_store()
    roles = get_role_store()
    seed_roles(roles)
    admin_role = roles.get_by_key(SUPER_ADMIN_KEY)
    assert admin_role is not None
    admin = users.create_user(
        account="admin_test",
        display_name="Admin Test",
        password_hash=hash_password("pw"),
        role_id=admin_role.id,
        status="active",
        identity_source="local",
    )
    login_resp = client.post(
        "/auth/login", json={"account": "admin_test", "password": "pw"}
    )
    assert login_resp.status_code == 200
    return client, admin.id


def test_users_and_jobs_facets() -> None:
    client, admin_id = _make_client_and_admin()
    roles = get_role_store()
    op_role = roles.get_by_key("operator")
    assert op_role is not None
    get_user_store().create_user(
        account="op_disabled",
        display_name="Op Disabled",
        password_hash=hash_password("pw"),
        role_id=op_role.id,
        status="disabled",
        identity_source="local",
    )

    resp = client.get("/users/facets")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 2
    assert body["active"] >= 1
    assert body["disabled"] >= 1

    j1 = create_queued_job(
        kind="structure",
        input={"source_id": "src_a"},
        created_by=admin_id,
        summary="structure a",
        access_stamp="src_a",
    )
    claim_queued(j1.id, claimed_by="w1")
    mark_succeeded(j1.id)

    j2 = create_queued_job(
        kind="join_detection",
        input={"source_id": "src_b"},
        created_by=admin_id,
        summary="join b",
        access_stamp="src_b",
    )
    claim_queued(j2.id, claimed_by="w1")
    mark_failed(j2.id, error_code="JOB_SECRET_MISSING", error_summary="missing")

    create_queued_job(
        kind="structure",
        input={"source_id": "src_a"},
        created_by=admin_id,
        summary="queued a",
        access_stamp="src_a",
    )

    jresp = client.get("/jobs/facets")
    assert jresp.status_code == 200
    jbody = jresp.json()
    assert jbody["queued"] == 1
    assert jbody["succeeded_24h"] == 1
    assert jbody["failed_24h"] == 1
    assert jbody["by_kind"]["structure"] == 2


def test_entity_serving_health_aggregates_api_mcp_and_views() -> None:
    client, admin_id = _make_client_and_admin()
    user = get_user_store().get_by_id(admin_id)
    assert user is not None

    ent = create_entity(
        name="Orders",
        table_name="orders",
        description="Order entity",
        attributes=[
            AttributeRecord(
                name="order_no",
                type="string",
                required=True,
                unique=True,
                indexed=True,
                business_key=True,
                display_name="Order No",
                max_length=64,
            )
        ],
        actor_user_id=admin_id,
        actor_token_id=None,
    )
    eid = ent["id"]
    now = utc_now()
    acc = get_access_store()
    acc.append_log(
        AccessLogRecord(
            id="log_1",
            created_at=now - timedelta(minutes=5),
            user_id=admin_id,
            pat_id=None,
            request_id="r1",
            entity_id=eid,
            verb="query",
            effective_grant_ids=[],
            narrowing=None,
            view_name=None,
            policy_revision=1,
            row_count=10,
            outcome_code="OK",
            preview_subject_user_id=None,
            duration_ms=12,
            sql_sha256=None,
            statement_summary=None,
        )
    )
    acc.append_log(
        AccessLogRecord(
            id="log_2",
            created_at=now - timedelta(minutes=2),
            user_id=admin_id,
            pat_id=None,
            request_id="r2",
            entity_id=eid,
            verb="sql",
            effective_grant_ids=[],
            narrowing=None,
            view_name=None,
            policy_revision=1,
            row_count=2,
            outcome_code="ENTITY_ACCESS_PENDING",
            preview_subject_user_id=None,
            duration_ms=25,
            sql_sha256="abc",
            statement_summary="select 1",
        )
    )

    resp = client.get("/entities/serving-health?window=1h")
    assert resp.status_code == 200
    data = resp.json()
    assert data["readiness"]["visible_total"] == 1
    assert data["readiness"]["entity_mcp_status"] == "in_process"
    assert data["traffic"]["api_read_count"] == 1
    assert data["traffic"]["mcp_call_count"] == 1
    assert data["traffic"]["error_count"] == 1
    assert data["traffic"]["access_pending_rejects"] == 1
    assert data["traffic"]["p95_duration_ms"] == 25


def test_metadata_mcp_and_source_collection_health() -> None:
    client, admin_id = _make_client_and_admin()
    now = utc_now()
    src = get_source_store().create_source(
        SourceRecord(
            id="src_erp_pg",
            key="erp_pg",
            locator_key="erp_pg",
            name="ERP Postgres",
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
        src, actor_user_id=admin_id, actor_token_id=None
    )
    struct_sched = next(s for s in schedules if s.work_kind == "structure")
    failed_job = create_queued_job(
        kind="structure",
        input={"source_id": src.id},
        created_by=admin_id,
        summary="structure erp_pg",
        trigger_kind="schedule",
        trigger_ref=struct_sched.id,
        access_stamp=src.id,
    )
    claim_queued(failed_job.id, claimed_by="w1")
    mark_failed(
        failed_job.id,
        error_code="JOB_SECRET_MISSING",
        error_summary="missing secret",
    )

    mcp_resp = client.get("/mcp/metadata/health")
    assert mcp_resp.status_code == 200
    mcp_body = mcp_resp.json()
    assert mcp_body["endpoint_status"] == "in_process"
    assert mcp_body["search"]["mode"] == "lexical"
    assert mcp_body["tool_surface"]["total"] > 0

    col_resp = client.get("/sources/collection-health")
    assert col_resp.status_code == 200
    col_body = col_resp.json()
    assert col_body["summary"]["visible_sources"] == 1
    assert col_body["summary"]["structure_failed_sources"] == 1
    assert col_body["items"][0]["error_code"] == "JOB_SECRET_MISSING"
