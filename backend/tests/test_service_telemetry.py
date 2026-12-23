"""Focused tests for ServiceTelemetryMiddleware, MCP call_tool, Service Events, and read API."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.admin.principal import Principal, ResourceSurface, principal_context
from backend.admin.service_health import (
    SLOW_REQUEST_THRESHOLD_MS,
    ServiceEventRecord,
    collect_service_health_signals,
    get_service_event_store,
    observe_service_event,
    purge_expired_service_events,
    read_service_health,
)
from backend.admin.user_store import UserRecord
from backend.core.errors import AppError, problem_response
from backend.core.metrics import (
    HTTP_REQUESTS,
    MCP_TOOL_CALLS,
    SERVICE_EVENT_WRITE_ERRORS,
)
from backend.core.request_id import RequestIdMiddleware
from backend.core.telemetry import (
    CallObservation,
    ServiceTelemetryMiddleware,
    bind_call_observers,
)
from backend.core.time import utc_now
from backend.entity.access.records import AccessLogRecord
from backend.entity.access.store import get_access_store
from backend.entity.mcp.server import mcp as entity_mcp
from backend.main import app as main_app
from backend.metadata.mcp_server import mcp as metadata_mcp


class _StubError(AppError):
    code = "STUB_DOMAIN_ERROR"
    http_status = 422

    def _default_message(self) -> str:
        return "Invalid stub input"


def _make_user(user_id: str = "usr_1", role_id: str = "role_super_admin") -> UserRecord:
    return UserRecord(
        id=user_id,
        account="ops",
        display_name="Ops",
        password_hash="hash",
        role_ids=((role_id,) if role_id else ()),
        status="active",
        locale="en-US",
        display_timezone=None,
    )


def test_http_middleware_route_template_and_problem_code() -> None:
    bind_call_observers([observe_service_event])
    try:
        sub = FastAPI()
        sub.add_middleware(ServiceTelemetryMiddleware, surface="api")
        sub.add_middleware(RequestIdMiddleware)

        @sub.get("/items/{item_id}")
        def get_item(item_id: str) -> dict[str, str]:
            return {"id": item_id}

        @sub.get("/fail")
        def fail_item() -> Any:
            err = _StubError()
            return problem_response(status=err.http_status, code=err.code, detail=err.message)

        @sub.get("/auth-reject")
        def auth_reject() -> Any:
            return problem_response(status=401, code="AUTH_UNAUTHENTICATED", detail="unauth")

        client = TestClient(sub)
        before_ok = HTTP_REQUESTS.labels(
            process="api", route="/items/{item_id}", method="GET", status_class="2xx", code="OK"
        )._value.get()
        assert client.get("/items/123").status_code == 200
        assert client.get("/items/456").status_code == 200
        after_ok = HTTP_REQUESTS.labels(
            process="api", route="/items/{item_id}", method="GET", status_class="2xx", code="OK"
        )._value.get()
        assert after_ok - before_ok == 2

        # Unmatched route collapses to <unmatched>
        before_404 = HTTP_REQUESTS.labels(
            process="api",
            route="<unmatched>",
            method="GET",
            status_class="4xx",
            code="HTTP_404",
        )._value.get()
        assert client.get("/no-such-path-999").status_code == 404
        after_404 = HTTP_REQUESTS.labels(
            process="api",
            route="<unmatched>",
            method="GET",
            status_class="4xx",
            code="HTTP_404",
        )._value.get()
        assert after_404 - before_404 == 1

        # Domain problem code emits ServiceEvent; auth reject does not
        assert client.get("/fail").status_code == 422
        assert client.get("/auth-reject").status_code == 401
        events, total = get_service_event_store().list_events(code="STUB_DOMAIN_ERROR")
        assert total == 1
        assert events[0].route_or_tool == "/fail"
        _, auth_total = get_service_event_store().list_events(code="AUTH_UNAUTHENTICATED")
        assert auth_total == 0
    finally:
        bind_call_observers(())


def test_sink_failure_never_breaks_request() -> None:
    def broken_observer(_obs: CallObservation) -> None:
        raise RuntimeError("db down")

    bind_call_observers([broken_observer])
    try:
        sub = FastAPI()
        sub.add_middleware(ServiceTelemetryMiddleware, surface="api")
        sub.add_middleware(RequestIdMiddleware)

        @sub.get("/boom")
        def boom() -> Any:
            return problem_response(status=500, code="INTERNAL_ERROR", detail="boom")

        before_err = SERVICE_EVENT_WRITE_ERRORS._value.get()
        resp = TestClient(sub).get("/boom")
        assert resp.status_code == 500
        after_err = SERVICE_EVENT_WRITE_ERRORS._value.get()
        assert after_err - before_err == 1
    finally:
        bind_call_observers(())


def test_mcp_call_tool_records_envelope_error_and_ok() -> None:
    bind_call_observers([observe_service_event])
    try:
        principal_denied = Principal(
            user=_make_user(),
            surface=ResourceSurface.ENTITY_MCP,
            credential_kind="pat",
            actor_token_id="pat_1",
            effective_permissions=frozenset(),
        )
        before_err = MCP_TOOL_CALLS.labels(
            surface="entity_mcp", tool="list_domains", outcome="AUTH_FORBIDDEN"
        )._value.get()
        with principal_context(principal_denied):
            asyncio.run(entity_mcp.call_tool("list_domains", {}))
        after_err = MCP_TOOL_CALLS.labels(
            surface="entity_mcp", tool="list_domains", outcome="AUTH_FORBIDDEN"
        )._value.get()
        assert after_err - before_err == 1

        principal_ok = Principal(
            user=_make_user(),
            surface=ResourceSurface.METADATA_MCP,
            credential_kind="pat",
            actor_token_id="pat_2",
            effective_permissions=frozenset({"sources:read"}),
        )
        before_ok = MCP_TOOL_CALLS.labels(
            surface="metadata_mcp", tool="search_sources", outcome="ok"
        )._value.get()
        with principal_context(principal_ok):
            asyncio.run(metadata_mcp.call_tool("search_sources", {}))
        after_ok = MCP_TOOL_CALLS.labels(
            surface="metadata_mcp", tool="search_sources", outcome="ok"
        )._value.get()
        assert after_ok - before_ok == 1

        events, _ = get_service_event_store().list_events(
            surface="entity_mcp", code="AUTH_FORBIDDEN"
        )
        assert len(events) == 1
        assert events[0].route_or_tool == "list_domains"
    finally:
        bind_call_observers(())


def test_service_event_truncation_and_retention_purge() -> None:
    now = utc_now()
    old = now - timedelta(days=8)
    get_service_event_store().append(
        ServiceEventRecord(
            id="sve_old",
            created_at=old,
            request_id="req_old",
            process="api",
            surface="api",
            route_or_tool="/old",
            method="GET",
            status_code=500,
            user_id=None,
            actor_token_id=None,
            code="INTERNAL_ERROR",
            message="old",
            duration_ms=100,
        )
    )
    observe_service_event(
        CallObservation(
            created_at=now,
            request_id="req_new",
            process="entity_mcp",
            surface="entity_mcp",
            target="run_sql",
            kind="mcp_tool",
            method=None,
            status_code=200,
            code="ok",
            message="x" * 1000,
            duration_ms=SLOW_REQUEST_THRESHOLD_MS + 10,
            user_id="usr_1",
            actor_token_id="oat_1",
        )
    )
    deleted = purge_expired_service_events(now)
    assert deleted == 1
    items, total = get_service_event_store().list_events()
    assert total == 1
    assert items[0].request_id == "req_new"


class _FakeProm:
    def __init__(self, *, up_entity: float = 1.0, lag: float = 0.01, err_rate_num: float = 0.0) -> None:
        self.up_entity = up_entity
        self.lag = lag
        self.err_rate_num = err_rate_num

    def query_instant(self, query: str, *, time: int) -> dict:
        if query.startswith("up{"):
            return {
                "status": "success",
                "data": {
                    "result": [
                        {"metric": {"process": "api"}, "value": [time, "1"]},
                        {"metric": {"process": "mcp"}, "value": [time, "1"]},
                        {"metric": {"process": "entity_mcp"}, "value": [time, str(self.up_entity)]},
                    ]
                },
            }
        if "refraq_event_loop_lag_seconds" in query:
            return {
                "status": "success",
                "data": {
                    "result": [
                        {"metric": {"process": "entity_mcp"}, "value": [time, str(self.lag)]},
                    ]
                },
            }
        if "status_class=\"5xx\"" in query:
            return {
                "status": "success",
                "data": {
                    "result": [
                        {"metric": {"process": "api"}, "value": [time, str(self.err_rate_num)]},
                    ]
                },
            }
        if "refraq_http_requests_total" in query:
            return {
                "status": "success",
                "data": {
                    "result": [
                        {"metric": {"process": "api"}, "value": [time, "40"]},
                    ]
                },
            }
        return {"status": "success", "data": {"result": []}}

    def query_range(self, query: str, *, start: int, end: int, step: int) -> dict:
        return {"status": "success", "data": {"result": []}}


def test_read_service_health_and_signals() -> None:
    out = read_service_health("1h", prom=_FakeProm(up_entity=0.0, lag=6.5))  # type: ignore[arg-type]
    assert out.prometheus_available is True
    entity_row = next(p for p in out.processes if p.process == "entity_mcp")
    assert entity_row.up is False
    assert entity_row.loop_lag_seconds == 6.5

    signals = collect_service_health_signals(
        _make_user(),
        frozenset({"host:read"}),
        prom=_FakeProm(up_entity=0.0, lag=6.5, err_rate_num=5.0),  # type: ignore[arg-type]
    )
    codes = {s["code"] for s in signals}
    assert "PROCESS_DOWN" in codes
    assert "EVENT_LOOP_LAG" in codes
    assert "HIGH_ERROR_RATE" in codes


def test_console_service_health_http_and_correlation() -> None:
    from backend.admin.role_store import get_role_store, reset_role_store
    from backend.admin.roles import seed_roles
    from backend.admin.security import hash_password
    from backend.admin.session_store import reset_session_store
    from backend.admin.user_store import get_user_store, reset_user_store

    reset_role_store()
    reset_user_store()
    reset_session_store()
    seed_roles(get_role_store())
    get_user_store().create_user(
        account="ops_admin",
        display_name="Ops Admin",
        password_hash=hash_password("ops-pass"),
        role_ids=("role_super_admin",),
    )

    now = utc_now()
    get_service_event_store().append(
        ServiceEventRecord(
            id="sve_corr",
            created_at=now,
            request_id="req_corr_1",
            process="entity_mcp",
            surface="entity_mcp",
            route_or_tool="describe_entity",
            method=None,
            status_code=200,
            user_id="usr_1",
            actor_token_id="oat_1",
            code="PLATFORM_TIMEOUT",
            message="timed out",
            duration_ms=25000,
        )
    )
    get_access_store().append_log(
        AccessLogRecord(
            id="alog_1",
            created_at=now,
            user_id="usr_1",
            pat_id="oat_1",
            request_id="req_corr_1",
            entity_id="ent_1",
            verb="schema",
            effective_grant_ids=["g1"],
            narrowing=None,
            view_name="v_1",
            policy_revision=1,
            row_count=None,
            outcome_code="ok",
            preview_subject_user_id=None,
            duration_ms=25000,
            sql_sha256=None,
            statement_summary=None,
        )
    )
    with TestClient(main_app) as client:
        assert client.post("/auth/login", json={"account": "ops_admin", "password": "ops-pass"}).status_code == 200
        ev_resp = client.get("/console/service-events?process=entity_mcp")
        assert ev_resp.status_code == 200
        assert ev_resp.json()["total"] == 1

        detail_resp = client.get("/console/service-events/req_corr_1")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert len(detail["events"]) == 1
        assert len(detail["entity_access_logs"]) == 1
        assert detail["entity_access_logs"][0]["entity_id"] == "ent_1"

        client.post("/auth/logout")
        assert client.get("/console/service-health").status_code == 401


def test_structured_log_emits_json_even_when_root_logger_configured(
    capsys: pytest.CaptureFixture[str],
) -> None:
    telemetry_logger = logging.getLogger("refraq.telemetry")
    root_logger = logging.getLogger()

    saved_handlers = list(telemetry_logger.handlers)
    saved_level = telemetry_logger.level
    saved_propagate = telemetry_logger.propagate
    saved_root_handlers = list(root_logger.handlers)
    saved_root_level = root_logger.level

    try:
        telemetry_logger.handlers.clear()
        telemetry_logger.setLevel(logging.NOTSET)
        telemetry_logger.propagate = True

        # Simulate Alembic/host pre-configuring root logger at WARNING to stderr.
        root_logger.handlers.clear()
        root_logger.addHandler(logging.StreamHandler(io.StringIO()))
        root_logger.setLevel(logging.WARNING)

        sub = FastAPI()
        sub.add_middleware(ServiceTelemetryMiddleware, surface="api")
        sub.add_middleware(RequestIdMiddleware)

        @sub.get("/ping")
        def ping() -> dict[str, bool]:
            return {"ok": True}

        client = TestClient(sub)
        resp = client.get("/ping")
        assert resp.status_code == 200

        captured = capsys.readouterr()
        lines = [line for line in captured.out.splitlines() if line.strip()]
        assert len(lines) == 1
        record = json.loads(lines[0])
        for field in (
            "ts",
            "request_id",
            "process",
            "surface",
            "target",
            "method",
            "status",
            "code",
            "duration_ms",
            "user_id",
            "actor_token_id",
        ):
            assert field in record
        assert record["surface"] == "api"
        assert record["target"] == "/ping"
        assert record["method"] == "GET"
        assert record["status"] == 200
        assert record["code"] == "OK"
    finally:
        telemetry_logger.handlers[:] = saved_handlers
        telemetry_logger.setLevel(saved_level)
        telemetry_logger.propagate = saved_propagate
        root_logger.handlers[:] = saved_root_handlers
        root_logger.setLevel(saved_root_level)
