"""Focused tests for Entity Monitoring Center deep module, telemetry fan-out, usage ledger, and HTTP RBAC."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.service_health.usage import (
    observe_call_usage,
    reset_call_usage_store,
    summarize_call_usage,
)
from backend.admin.user_store import get_user_store
from backend.core.db import Base
from backend.core.telemetry import (
    CallObservation,
    bind_call_observers,
    record_mcp_tool_result,
    set_telemetry_actor,
)
from backend.core.time import FixedClock, set_clock, utc_now
from backend.entity.access.models import EntityAccessLogRow
from backend.entity.access.records import AccessLogRecord, OUTCOME_OK
from backend.entity.access.store import MemoryAccessStore, SqlAccessStore, get_access_store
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
    collect_entity_health_signals,
    viewer_for,
)
from backend.entity.monitoring.policy import classify_entity_outcome
from backend.entity.records import AttributeRecord
from backend.entity.service import create_entity
from backend.main import app


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw) -> str:  # noqa: ANN001
    return "JSON"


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
        role_ids=(role.id,),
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

    signals = collect_entity_health_signals(admin_user, frozenset({"entity:read"}))
    issue = next(signal for signal in signals if signal["id"] == f"entity_issue_{eid}")
    assert issue["href"] == f"/console/monitoring/entities/{eid}"


def test_classify_entity_outcome_keeps_serving_failures_as_service() -> None:
    assert classify_entity_outcome("ENTITY_NOT_SERVING") == "service"
    assert classify_entity_outcome("ENTITY_ACCESS_PENDING") == "service"
    assert classify_entity_outcome("ENTITY_SQL_TIMEOUT") == "service"
    assert classify_entity_outcome("ENTITY_SQL_FAILED") == "service"
    assert classify_entity_outcome("PLATFORM_CAPACITY_EXCEEDED") == "service"
    assert classify_entity_outcome("ENTITY_DEPRECATED") == "caller"
    assert classify_entity_outcome("ENTITY_ACCESS_COMBINATION_LIMIT") == "caller"
    assert classify_entity_outcome("ENTITY_SQL_CANCELLED") == "caller"
    assert classify_entity_outcome("entity_row_conflict") == "caller"
    assert classify_entity_outcome("AUTH_FORBIDDEN") == "caller"


def test_service_and_caller_counts_stay_split_on_entity_and_fleet() -> None:
    admin_id, _ = _create_user("mon_split", SUPER_ADMIN_KEY)
    admin_user = get_user_store().get_by_id(admin_id)
    assert admin_user is not None
    eid = _create_sample_entity(admin_id, "SplitBeta")
    acc = get_access_store()
    now = utc_now()

    def _log(log_id: str, outcome: str, verb: str = "query") -> None:
        acc.append_log(
            AccessLogRecord(
                id=log_id,
                created_at=now - timedelta(minutes=1),
                user_id=admin_id,
                pat_id=None,
                request_id=log_id,
                entity_id=eid,
                verb=verb,
                surface="data_api",
                effective_grant_ids=[],
                narrowing=None,
                view_name=None,
                policy_revision=1,
                row_count=0,
                outcome_code=outcome,
                preview_subject_user_id=None,
                duration_ms=10,
                sql_sha256=None,
                statement_summary=None,
            )
        )

    for idx in range(4):
        _log(f"split_ok_{idx}", OUTCOME_OK)
    for idx in range(5):
        _log(f"split_pending_{idx}", "ENTITY_ACCESS_PENDING")
    _log("split_conflict", "ENTITY_ROW_CONFLICT", verb="create")

    viewer = viewer_for(admin_user)
    detail = assess_entity(viewer, eid, window="1h")
    assert detail.request_count == 10
    assert detail.service_errors == 5
    assert detail.caller_rejects == 1
    assert detail.error_count == 6
    assert detail.pillars["service"].sli_value == 0.5
    assert detail.pillars["service"].status == "attention"
    assert detail.pillars["service"].detail["service_errors"] == 5
    assert detail.pillars["service"].detail["errors"] == 5
    assert detail.pillars["service"].detail["caller_rejects"] == 1
    assert detail.pillars["quality"].detail["failed_writes"] == 1
    surface = detail.by_surface[0]
    assert surface.surface == "data_api"
    assert surface.calls == 10
    assert surface.errors == 6
    assert surface.service_errors == 5
    assert surface.caller_rejects == 1
    codes = {item.code: item for item in detail.top_codes}
    assert codes["ENTITY_ACCESS_PENDING"].count == 5
    assert codes["ENTITY_ACCESS_PENDING"].classification == "service"
    assert codes["ENTITY_ROW_CONFLICT"].count == 1
    assert codes["ENTITY_ROW_CONFLICT"].classification == "caller"

    fleet = assess_fleet(viewer, window="1h", limit=50, offset=0)
    row = next(item for item in fleet.items if item.entity_id == eid)
    assert row.service_errors == 5
    assert row.caller_rejects == 1
    assert row.error_count == 6
    assert fleet.service_errors == 5
    assert fleet.caller_rejects == 1
    assert fleet.error_count == 6


def test_entity_mcp_sql_invalid_stays_caller_attention() -> None:
    reset_call_usage_store()
    admin_id, _ = _create_user("mon_mcp_sql", SUPER_ADMIN_KEY)
    admin_user = get_user_store().get_by_id(admin_id)
    assert admin_user is not None
    bind_call_observers([observe_call_usage])
    bind_process_liveness_port(
        FakeProcessLiveness(
            EntityMcpLiveness(
                probe_status="ready",
                probe_target="http://127.0.0.1:8002/readyz",
                prom_up=True,
            )
        )
    )
    set_telemetry_actor(user_id=admin_id, actor_token_id=None, credential_kind="session")
    try:
        for _idx in range(13):
            record_mcp_tool_result(
                surface="entity_mcp",
                tool="run_sql",
                seconds=0.01,
                outcome="ok",
                message="ok",
            )
        for _idx in range(7):
            record_mcp_tool_result(
                surface="entity_mcp",
                tool="run_sql",
                seconds=0.02,
                outcome="ENTITY_SQL_INVALID",
                message="invalid",
            )
        mcp = assess_entity_mcp(viewer_for(admin_user), window="1h")
    finally:
        set_telemetry_actor(user_id=None, actor_token_id=None, credential_kind=None)
        bind_call_observers([])
        bind_process_liveness_port(None)
        reset_call_usage_store()

    assert mcp.total_calls == 20
    assert mcp.service_errors == 0
    assert mcp.caller_rejects == 7
    assert mcp.error_calls == 7
    assert mcp.status == "attention"
    assert "MCP_SQL_INVALID_HIGH" in mcp.reasons
    assert "MCP_TOOL_HIGH_ERROR_RATE" not in mcp.reasons
    tool = next(item for item in mcp.tools if item.tool == "run_sql")
    assert tool.calls == 20
    assert tool.service_errors == 0
    assert tool.caller_rejects == 7
    assert tool.service_error_rate == 0
    classified = {item.code: item.classification for item in tool.top_codes}
    assert classified["ENTITY_SQL_INVALID"] == "caller"


def test_entity_health_signals_link_to_monitoring_and_mcp_tab() -> None:
    admin_id, _ = _create_user("mon_signals", SUPER_ADMIN_KEY)
    user = get_user_store().get_by_id(admin_id)
    assert user is not None
    fleet = assess_fleet(viewer_for(user), window="1h", limit=50, offset=0)
    for inconsistent, code in (
        (True, "ENTITY_MCP_PROBE_INCONSISTENT"),
        (False, "ENTITY_MCP_UNREACHABLE"),
    ):
        unhealthy = replace(
            fleet,
            entity_mcp_inconsistent=inconsistent,
            entity_mcp_status="unreachable",
            entity_index_rebuild_owed=True,
        )
        with patch("backend.entity.monitoring.service.assess_fleet", return_value=unhealthy):
            signals = collect_entity_health_signals(user, frozenset({"entity:read"}))
        assert {signal["code"]: signal["href"] for signal in signals} == {
            code: "/console/monitoring/entities?tab=mcp",
            "ENTITY_INDEX_REBUILD_OWED": "/console/monitoring/entities",
        }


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
        usage = summarize_call_usage(
            "entity_mcp", since=utc_now() - timedelta(hours=1)
        )
        assert usage.total == 2
        assert usage.errors == 2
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

    class _FakeLinks:
        def links_for_entities(self, entity_ids, *, user):  # type: ignore[no-untyped-def]
            return {
                eid: EntityChannelLinkSummary(
                    writes=(
                        EntityChannelLinkTarget(
                            channel_id="ch_1",
                            name="ERP Sync",
                            schedule_interval_seconds=86400,
                        ),
                    )
                )
            }

    bind_channel_link_port(_FakeLinks())
    try:
        detail = assess_entity(viewer_for(admin_user), eid, window="24h")
        assert detail.pillars["volume"].status == "unknown"
        assert detail.pillars["volume"].reason_code == "NO_VOLUME_SNAPSHOT"
        assert detail.pillars["freshness"].status == "unhealthy"
        assert detail.pillars["freshness"].reason_code == "NEVER_WRITTEN"

        set_clock(FixedClock(_LOG_T))
        written_at = utc_now() - timedelta(hours=6)
        get_access_store().append_log(
            _access_log(
                "scheduled_write_6h_ago",
                written_at,
                entity_id=eid,
                verb="channel-write",
                outcome_code=OUTCOME_OK,
                user_id=admin_id,
                pat_id=None,
                request_id="scheduled_write_6h_ago",
            )
        )
        recent = assess_entity(viewer_for(admin_user), eid, window="1h")
        assert recent.request_count == 0
        assert recent.pillars["volume"].detail["written_rows"] == 0
        assert recent.pillars["freshness"].status == "healthy"
        assert recent.pillars["freshness"].sli_value == 21600
        fleet = assess_fleet(viewer_for(admin_user), window="1h")
        assert fleet.items[0].pillars["freshness"] == recent.pillars["freshness"]
        assert recent.pillars["freshness"].detail["last_write_at"] == written_at.isoformat()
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
            verb="query",
            surface="data_api",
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

    # The same user with only a delegated policy scope sees anonymized consumers.
    from backend.admin.oauth.runtime_store import get_oauth_runtime_store

    _, secret = get_oauth_runtime_store().issue_token(
        user_id=admin_id, client_id="policy-client", provider_id="test-idp",
        scopes=("entity:access_manage",), surfaces=("api",), ttl_sec=60,
    )
    with TestClient(app) as delegated:
        delegated.headers["Authorization"] = f"Bearer {secret}"
        assert delegated.get("/entities/access-logs/log_http_1").status_code == 403
        consumer = delegated.get("/entities/monitoring?window=24h").json()["consumers"][0]
        assert consumer["anonymized"] and consumer["user_id"] is None

    # Operator lacks entity:access_log_read -> 403 on access logs
    assert op_client.get("/entities/access-logs?window=24h").status_code == 403
    assert op_client.get("/entities/access-logs/log_http_1").status_code == 403

    omitted = admin_client.get("/entities/monitoring")
    assert omitted.status_code == 200, omitted.text
    assert omitted.json()["window"] == "1h"
    mcp = admin_client.get("/entities/monitoring/mcp")
    assert mcp.status_code == 200, mcp.text
    assert mcp.json()["window"] == "1h"
    detail = admin_client.get(f"/entities/monitoring/{eid}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["window"] == "1h"

    too_many = admin_client.get("/entities/monitoring?limit=201")
    assert too_many.status_code == 422, too_many.text
    assert too_many.json()["code"] == "REQUEST_INVALID"
    logs_too_many = admin_client.get("/entities/access-logs?limit=201")
    assert logs_too_many.status_code == 422, logs_too_many.text
    assert logs_too_many.json()["code"] == "REQUEST_INVALID"

    bad_verb = admin_client.get("/entities/access-logs?verb=not-a-verb")
    assert bad_verb.status_code == 422, bad_verb.text
    assert bad_verb.json()["code"] == "REQUEST_INVALID"

    get_access_store().append_log(
        AccessLogRecord(
            id="log_http_old",
            created_at=utc_now() - timedelta(days=3),
            user_id=admin_id,
            pat_id=None,
            request_id="req_http_old",
            entity_id=eid,
            verb="query",
            surface="data_api",
            effective_grant_ids=["g1"],
            narrowing=None,
            view_name=None,
            policy_revision=1,
            row_count=1,
            outcome_code=OUTCOME_OK,
            preview_subject_user_id=None,
            duration_ms=1,
            sql_sha256=None,
            statement_summary=None,
        )
    )
    recent = admin_client.get("/entities/access-logs")
    assert recent.status_code == 200, recent.text
    recent_ids = {item["id"] for item in recent.json()["items"]}
    assert "log_http_1" in recent_ids
    assert "log_http_old" not in recent_ids
    widened = admin_client.get("/entities/access-logs?window=7d")
    assert "log_http_old" in {item["id"] for item in widened.json()["items"]}
    explicit = admin_client.get(
        "/entities/access-logs",
        params={"since": (utc_now() - timedelta(days=4)).isoformat()},
    )
    assert explicit.status_code == 200, explicit.text
    assert "log_http_old" in {item["id"] for item in explicit.json()["items"]}


_LOG_T = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def _access_log(
    log_id: str,
    created_at: datetime,
    *,
    entity_id: str,
    verb: str,
    outcome_code: str,
    user_id: str,
    pat_id: str | None,
    request_id: str,
) -> AccessLogRecord:
    return AccessLogRecord(
        id=log_id,
        created_at=created_at,
        user_id=user_id,
        pat_id=pat_id,
        request_id=request_id,
        entity_id=entity_id,
        verb=verb,
        effective_grant_ids=["g1"],
        narrowing=None,
        view_name=None,
        policy_revision=1,
        row_count=1,
        outcome_code=outcome_code,
        preview_subject_user_id=None,
        duration_ms=5,
        sql_sha256=None,
        statement_summary=None,
    )


def _seed_access_logs(store: MemoryAccessStore | SqlAccessStore) -> None:
    store.append_log(
        _access_log(
            "log_a",
            _LOG_T,
            entity_id="e1",
            verb="query",
            outcome_code=OUTCOME_OK,
            user_id="u1",
            pat_id="p1",
            request_id="r1",
        )
    )
    store.append_log(
        _access_log(
            "log_b",
            _LOG_T,
            entity_id="e1",
            verb="query",
            outcome_code=OUTCOME_OK,
            user_id="u1",
            pat_id="p1",
            request_id="r1",
        )
    )
    store.append_log(
        _access_log(
            "log_c",
            _LOG_T + timedelta(hours=1),
            entity_id="e2",
            verb="sql",
            outcome_code="ENTITY_X",
            user_id="u2",
            pat_id="p2",
            request_id="r2",
        )
    )
    store.append_log(
        _access_log(
            "log_d",
            _LOG_T - timedelta(hours=1),
            entity_id="e1",
            verb="get",
            outcome_code="DENIED",
            user_id="u1",
            pat_id=None,
            request_id="r3",
        )
    )


def _ids(rows: list[AccessLogRecord]) -> list[str]:
    return [row.id for row in rows]


def _assert_access_log_queries(store: MemoryAccessStore | SqlAccessStore) -> None:
    _seed_access_logs(store)

    rows, total = store.list_logs(limit=50, offset=0)
    assert total == 4
    assert _ids(rows) == ["log_c", "log_b", "log_a", "log_d"]

    page, page_total = store.list_logs(limit=2, offset=1)
    assert page_total == 4
    assert _ids(page) == ["log_b", "log_a"]

    ok_rows, ok_total = store.list_logs(outcome="ok", limit=1, offset=0)
    assert ok_total == 2
    assert _ids(ok_rows) == ["log_b"]

    err_rows, err_total = store.list_logs(outcome="error")
    assert err_total == 2
    assert _ids(err_rows) == ["log_c", "log_d"]

    exact_rows, exact_total = store.list_logs(outcome="ENTITY_X")
    assert exact_total == 1
    assert _ids(exact_rows) == ["log_c"]

    empty_rows, empty_total = store.list_logs(entity_ids=[])
    assert empty_rows == []
    assert empty_total == 0

    scoped_rows, scoped_total = store.list_logs(entity_ids=["e1", "e1"])
    assert scoped_total == 3
    assert _ids(scoped_rows) == ["log_b", "log_a", "log_d"]

    one_entity, one_total = store.list_logs(entity_id="e2")
    assert one_total == 1
    assert _ids(one_entity) == ["log_c"]

    verb_rows, verb_total = store.list_logs(verb="sql")
    assert verb_total == 1
    assert _ids(verb_rows) == ["log_c"]

    request_rows, request_total = store.list_logs(request_id="r1")
    assert request_total == 2
    assert _ids(request_rows) == ["log_b", "log_a"]

    user_rows, user_total = store.list_logs(user_id="u2")
    assert user_total == 1
    assert _ids(user_rows) == ["log_c"]

    pat_rows, pat_total = store.list_logs(pat_id="p1")
    assert pat_total == 2
    assert _ids(pat_rows) == ["log_b", "log_a"]

    since_rows, since_total = store.list_logs(since=_LOG_T)
    assert since_total == 3
    assert _ids(since_rows) == ["log_c", "log_b", "log_a"]

    until_rows, until_total = store.list_logs(until=_LOG_T)
    assert until_total == 3
    assert _ids(until_rows) == ["log_b", "log_a", "log_d"]

    found = store.get_log("log_a")
    assert found is not None
    assert found.id == "log_a"
    assert found.entity_id == "e1"
    assert store.get_log("missing") is None


@contextmanager
def _sqlite_access_logs() -> Iterator[None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine, tables=[EntityAccessLogRow.__table__])

    @contextmanager
    def session_scope() -> Iterator[Session]:
        session = Session(engine, autoflush=False, autocommit=False)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    try:
        with patch("backend.entity.access.store.session_scope", session_scope):
            yield
    finally:
        engine.dispose()


def test_access_log_list_matches_on_memory_and_sql() -> None:
    _assert_access_log_queries(MemoryAccessStore())
    with _sqlite_access_logs():
        _assert_access_log_queries(SqlAccessStore())


def test_unchanged_channel_matches_refresh_freshness_without_writes() -> None:
    store = MemoryAccessStore()
    log = replace(
        _access_log(
            "log_unchanged", _LOG_T, entity_id="e1", verb="channel-write",
            outcome_code=OUTCOME_OK, user_id="system", pat_id=None, request_id="req",
        ),
        row_count=0,
        unchanged_rows=12,
    )
    for item in (
        replace(log, id="empty", unchanged_rows=0),
        replace(log, id="legacy", unchanged_rows=None),
        replace(log, id="failed", outcome_code="error"),
        replace(log, id="api", verb="upsert"),
    ):
        store.append_log(item)
    assert store.entity_monitoring_facts("e1", since=_LOG_T).last_write_at is None
    store.append_log(log)
    facts = store.fleet_monitoring_facts(["e1"], since=_LOG_T)
    assert facts.last_write_ok_by_entity == {"e1": _LOG_T}
    assert sum(item.row_sum for item in facts.counts) == 0
    with _sqlite_access_logs():
        sql = SqlAccessStore()
        sql.append_log(log)
        stored = sql.get_log(log.id)
        assert stored is not None
        assert (stored.row_count, stored.unchanged_rows) == (0, 12)


def test_fleet_and_detail_use_retained_writes_but_windowed_calls() -> None:
    store = MemoryAccessStore()
    write = _access_log(
        "write", _LOG_T - timedelta(hours=6), entity_id="e1",
        verb="create", outcome_code=OUTCOME_OK, user_id="u1", pat_id=None,
        request_id="old",
    )
    store.append_log(write)
    store.append_log(replace(write, id="late", created_at=_LOG_T - timedelta(hours=8)))
    store.append_log(replace(write, id="failed", created_at=_LOG_T, outcome_code="error"))
    store.append_log(replace(write, id="read", created_at=_LOG_T, verb="query"))
    fleet = store.fleet_monitoring_facts(["e1", "e2"], since=_LOG_T)
    assert fleet.last_write_ok_by_entity == {"e1": write.created_at}
    assert sum(c.count for c in fleet.counts) == 2
    detail = store.entity_monitoring_facts("e1", since=_LOG_T)
    assert detail.counts == fleet.counts
    assert detail.last_write_at == write.created_at
    assert store.delete_logs_before(_LOG_T) == 2
    assert store.entity_monitoring_facts("e1", since=_LOG_T).last_write_at is None


def test_assess_fleet_shares_evaluation_across_page_limits(monkeypatch) -> None:
    from backend.entity.access.store import get_access_store

    admin_id, _ = _create_user("shared_viewer", SUPER_ADMIN_KEY)
    user = get_user_store().get_by_id(admin_id)
    assert user is not None
    _create_sample_entity(admin_id, "Shared")
    viewer = viewer_for(user)

    real_store = get_access_store()
    calls = 0

    class _CountingAccessStore:
        def __getattr__(self, name: str):
            return getattr(real_store, name)

        def fleet_monitoring_facts(self, entity_ids, *, since):
            nonlocal calls
            calls += 1
            return real_store.fleet_monitoring_facts(entity_ids, since=since)

    monkeypatch.setattr(
        "backend.entity.monitoring.service.get_access_store",
        lambda: _CountingAccessStore(),
    )

    card = assess_fleet(viewer, window="1h", limit=8, user=user)
    sig = assess_fleet(viewer, window="1h", limit=50, user=user)
    assert calls == 1
    assert card.limit == 8
    assert sig.limit == 50
    assert card.visible_total == sig.visible_total == 1
