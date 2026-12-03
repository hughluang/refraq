"""Focused tests for Entity Monitoring Center deep module, telemetry fan-out, usage ledger, and HTTP RBAC."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.service_health.usage import observe_call_usage, read_call_usage
from backend.admin.user_store import get_user_store
from backend.core.telemetry import (
    CallObservation,
    bind_call_observers,
    record_mcp_tool_result,
    set_telemetry_actor,
)
from backend.core.time import utc_now
from backend.entity.access.records import AccessLogRecord, OUTCOME_OK
from backend.entity.access.store import get_access_store
from backend.entity.channel_links import (
    EntityChannelLinkSummary,
    EntityChannelLinkTarget,
    bind_channel_link_port,
)
from backend.entity.liveness import (
    EntityMcpLiveness,
    FakeProcessLiveness,
    bind_process_liveness_port,
)
from backend.entity.monitoring import (
    FleetFilters,
    Viewer,
    assess_entity,
    assess_entity_mcp,
    assess_fleet,
    viewer_for,
)
from backend.entity.monitoring.volume import VolumeSnapshotRecord, get_volume_store
from backend.entity.records import AttributeRecord
from backend.entity.service import create_entity
from backend.main import app


def _create_user(account: str, role_key: str) -> tuple[str, TestClient]:
    users = get_user_store()
    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(role_key)
    assert role is not None
    user = users.create_user(
        account=account,
        display_name=f"User {account}",
        password_hash=hash_password("pw"),
        role_id=role.id,
        status="active",
        identity_source="local",
    )
    client = TestClient(app)
    resp = client.post("/auth/login", json={"account": account, "password": "pw"})
    assert resp.status_code == 200
    return user.id, client


def _create_sample_entity(actor_user_id: str, name: str = "Orders") -> str:
    ent = create_entity(
        name=name,
        table_name=name.lower(),
        description=f"{name} entity",
        attributes=[
            AttributeRecord(
                name="code",
                type="string",
                required=True,
                unique=True,
                indexed=True,
                business_key=True,
                display_name="Code",
                max_length=64,
            )
        ],
        actor_user_id=actor_user_id,
        actor_token_id=None,
    )
    return str(ent["id"])


def test_assess_fleet_and_entity_pillars_and_outcome_ok_regression() -> None:
    admin_id, _ = _create_user("mon_admin", SUPER_ADMIN_KEY)
    admin_user = get_user_store().get_by_id(admin_id)
    assert admin_user is not None

    eid = _create_sample_entity(admin_id, "Invoices")
    acc = get_access_store()
    now = utc_now()

    # 20 OUTCOME_OK logs must yield 0 errors and healthy service pillar
    for idx in range(20):
        acc.append_log(
            AccessLogRecord(
                id=f"ok_{idx}",
                created_at=now - timedelta(minutes=idx + 1),
                user_id=admin_id,
                pat_id=None,
                request_id=f"req_ok_{idx}",
                entity_id=eid,
                verb="query",
                effective_grant_ids=[],
                narrowing=None,
                view_name=None,
                policy_revision=1,
                row_count=5,
                outcome_code=OUTCOME_OK,
                preview_subject_user_id=None,
                duration_ms=15,
                sql_sha256=None,
                statement_summary=None,
            )
        )

    viewer = viewer_for(admin_user)
    fleet = assess_fleet(viewer, window="1h", filters=FleetFilters(), limit=50, offset=0)
    assert fleet.error_count == 0
    assert len(fleet.items) == 1
    assert fleet.items[0].pillars["service"].status == "healthy"

    # Adding 1 error out of 21 -> ~4.76% (<5%), adding another -> 2/22 (~9.1%) -> unhealthy
    for err_idx in range(2):
        acc.append_log(
            AccessLogRecord(
                id=f"err_{err_idx}",
                created_at=now - timedelta(minutes=1),
                user_id=admin_id,
                pat_id=None,
                request_id=f"req_err_{err_idx}",
                entity_id=eid,
                verb="query",
                effective_grant_ids=[],
                narrowing=None,
                view_name=None,
                policy_revision=1,
                row_count=0,
                outcome_code="ENTITY_ACCESS_PENDING",
                preview_subject_user_id=None,
                duration_ms=20,
                sql_sha256=None,
                statement_summary=None,
            )
        )

    detail = assess_entity(viewer, eid, window="1h")
    assert detail.pillars["service"].status == "unhealthy"
    assert detail.pillars["service"].reason_code == "HIGH_ERROR_RATE"


def test_assess_fleet_redacts_consumer_identities_for_non_access_manager() -> None:
    admin_id, _ = _create_user("mon_admin2", SUPER_ADMIN_KEY)
    op_id, _ = _create_user("mon_op", "operator")
    admin_user = get_user_store().get_by_id(admin_id)
    op_user = get_user_store().get_by_id(op_id)
    assert admin_user is not None and op_user is not None

    eid = _create_sample_entity(admin_id, "Customers")
    acc = get_access_store()
    acc.append_log(
        AccessLogRecord(
            id="log_c1",
            created_at=utc_now() - timedelta(minutes=2),
            user_id=admin_id,
            pat_id="pat_secret_123",
            request_id="req_c1",
            entity_id=eid,
            verb="query",
            effective_grant_ids=[],
            narrowing=None,
            view_name=None,
            policy_revision=1,
            row_count=3,
            outcome_code=OUTCOME_OK,
            preview_subject_user_id=None,
            duration_ms=10,
            sql_sha256=None,
            statement_summary=None,
        )
    )

    admin_fleet = assess_fleet(
        viewer_for(admin_user), window="1h", filters=FleetFilters(), limit=50, offset=0
    )
    assert admin_fleet.consumers[0].pat_id == "pat_secret_123"
    assert admin_fleet.consumers[0].anonymized is False

    op_viewer = Viewer(
        user_id=op_id,
        visible_entity_ids=frozenset({eid}),
        can_see_identities=False,
    )
    op_fleet = assess_fleet(
        op_viewer, window="1h", filters=FleetFilters(), limit=50, offset=0
    )
    assert op_fleet.consumers[0].pat_id is None
    assert op_fleet.consumers[0].user_id is None
    assert op_fleet.consumers[0].anonymized is True


def test_call_observation_fanout_and_usage_ledger_and_mcp_liveness() -> None:
    admin_id, _ = _create_user("mon_admin3", SUPER_ADMIN_KEY)
    admin_user = get_user_store().get_by_id(admin_id)
    assert admin_user is not None

    def _boom(_obs: CallObservation) -> None:
        raise RuntimeError("observer failure must not propagate")

    bind_call_observers([_boom, observe_call_usage])
    set_telemetry_actor(user_id=admin_id, actor_token_id="pat_1", credential_kind="pat")
    try:
        # Gate / admission rejection is still observed in Call Usage Ledger
        record_mcp_tool_result(
            surface="entity_mcp",
            tool="run_sql",
            seconds=0.042,
            outcome="ENTITY_SQL_INVALID",
            message="invalid sql",
        )
        record_mcp_tool_result(
            surface="entity_mcp",
            tool="run_sql",
            seconds=0.080,
            outcome="PLATFORM_CAPACITY_EXCEEDED",
            message="capacity",
        )
        usage = read_call_usage(
            surface="entity_mcp", since=utc_now() - timedelta(hours=1)
        )
        assert sum(r.call_count for r in usage) == 2
        assert sum(r.error_count for r in usage) == 2
    finally:
        set_telemetry_actor(user_id=None, actor_token_id=None, credential_kind=None)
        bind_call_observers([])

    bind_process_liveness_port(
        FakeProcessLiveness(
            EntityMcpLiveness(
                probe_status="ready",
                probe_target="http://127.0.0.1:8002/readyz",
                prom_up=False,
            )
        )
    )
    try:
        mcp = assess_entity_mcp(viewer_for(admin_user), window="1h")
        assert mcp.inconsistent is True
        assert mcp.probe_target == "http://127.0.0.1:8002/readyz"
        rej_map = {r.code: r.count for r in mcp.rejections}
        assert rej_map["PLATFORM_CAPACITY_EXCEEDED"] == 1
        assert rej_map["ENTITY_SQL_INVALID"] == 1
    finally:
        bind_process_liveness_port(None)


def test_freshness_and_volume_pillars_via_ports() -> None:
    admin_id, _ = _create_user("mon_admin4", SUPER_ADMIN_KEY)
    admin_user = get_user_store().get_by_id(admin_id)
    assert admin_user is not None

    eid = _create_sample_entity(admin_id, "Shipments")
    vol_store = get_volume_store()
    today = utc_now().date()
    records = [
        VolumeSnapshotRecord(
            entity_id=eid, day=today - timedelta(days=d), row_estimate=1000
        )
        for d in range(1, 5)
    ]
    records.append(VolumeSnapshotRecord(entity_id=eid, day=today, row_estimate=100))
    vol_store.upsert_many(records)

    class _FakeLinks:
        def links_for_entities(self, entity_ids, *, user):  # type: ignore[no-untyped-def]
            return {
                eid: EntityChannelLinkSummary(
                    writes=(
                        EntityChannelLinkTarget(
                            channel_id="ch_1",
                            name="ERP Sync",
                            schedule_interval_seconds=3600,
                        ),
                    )
                )
            }

    bind_channel_link_port(_FakeLinks())
    try:
        detail = assess_entity(viewer_for(admin_user), eid, window="24h")
        assert detail.pillars["volume"].status == "unhealthy"
        assert detail.pillars["volume"].reason_code == "VOLUME_DROP"
        assert detail.pillars["freshness"].status == "unhealthy"
        assert detail.pillars["freshness"].reason_code == "NEVER_WRITTEN"
    finally:
        bind_channel_link_port(None)


def test_http_monitoring_and_access_logs_rbac() -> None:
    admin_id, admin_client = _create_user("mon_http_admin", SUPER_ADMIN_KEY)
    _, op_client = _create_user("mon_http_op", "operator")
    eid = _create_sample_entity(admin_id, "Payments")

    get_access_store().append_log(
        AccessLogRecord(
            id="log_http_1",
            created_at=utc_now() - timedelta(minutes=1),
            user_id=admin_id,
            pat_id=None,
            request_id="req_http_1",
            entity_id=eid,
            verb="read",
            effective_grant_ids=["g1"],
            narrowing=None,
            view_name="v_payments",
            policy_revision=1,
            row_count=4,
            outcome_code=OUTCOME_OK,
            preview_subject_user_id=None,
            duration_ms=8,
            sql_sha256=None,
            statement_summary=None,
        )
    )

    assert admin_client.get("/entities/monitoring?window=24h").status_code == 200
    assert admin_client.get(f"/entities/monitoring/{eid}?window=24h").status_code == 200
    assert admin_client.get("/entities/monitoring/mcp?window=24h").status_code == 200
    assert admin_client.get("/entities/access-logs?window=24h").status_code == 200
    assert admin_client.get("/entities/access-logs/log_http_1").status_code == 200

    # Operator lacks entity:access_manage -> 403 on access logs
    assert op_client.get("/entities/access-logs?window=24h").status_code == 403
    assert op_client.get("/entities/access-logs/log_http_1").status_code == 403
