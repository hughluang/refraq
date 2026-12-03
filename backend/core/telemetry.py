"""Unified request and MCP tool telemetry: Prometheus metrics, Service Events, JSON log."""

from __future__ import annotations

import json
import logging
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from starlette.types import ASGIApp, Receive, Scope, Send

from backend.core.config import get_settings
from backend.core.metrics import (
    HTTP_REQUEST_SECONDS,
    HTTP_REQUESTS,
    MCP_TOOL_CALLS,
    MCP_TOOL_SECONDS,
    SERVICE_EVENT_WRITE_ERRORS,
)
from backend.core.request_id import SCOPE_KEY, get_request_id
from backend.core.runtime import current_process_role
from backend.core.time import format_instant, utc_now

SLOW_REQUEST_THRESHOLD_MS = 5_000
_MESSAGE_MAX_CHARS = 500

_AUTH_SKIP_CODES = frozenset(
    {
        "AUTH_UNAUTHENTICATED",
        "AUTH_PAT_INVALID",
        "AUTH_INVALID_CREDENTIALS",
        "AUTH_FORBIDDEN",
        "AUTH_CONSOLE_ACCESS_REQUIRED",
        "AUTH_ACCOUNT_DISABLED",
    }
)

_STATIC_PATHS = frozenset({"/healthz", "/readyz", "/metrics", "/mcp", "/mcp/entity"})

_telemetry_logger = logging.getLogger("refraq.telemetry")


def _ensure_telemetry_handler() -> None:
    if _telemetry_logger.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    _telemetry_logger.addHandler(handler)
    _telemetry_logger.setLevel(logging.INFO)
    _telemetry_logger.propagate = False


@dataclass(frozen=True)
class ServiceEventInput:
    request_id: str
    process: str
    surface: str
    route_or_tool: str
    method: str | None
    status_code: int | None
    user_id: str | None
    actor_token_id: str | None
    code: str
    message: str | None
    duration_ms: int
    created_at: datetime


ServiceEventSink = Callable[[ServiceEventInput], None]


@dataclass
class _TelemetryState:
    problem_code: str | None = None
    problem_detail: str | None = None
    mcp_code: str | None = None
    mcp_message: str | None = None
    user_id: str | None = None
    actor_token_id: str | None = None


_telemetry_state: ContextVar[_TelemetryState | None] = ContextVar(
    "refraq_telemetry_state", default=None
)

_sink: ServiceEventSink | None = None
_sink_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="refraq-svc-event")


def bind_service_event_sink(sink: ServiceEventSink | None) -> None:
    global _sink
    _sink = sink


def _sanitize_message(raw: str | None) -> str | None:
    if not raw:
        return None
    compact = " ".join(str(raw).split())
    if len(compact) > _MESSAGE_MAX_CHARS:
        return compact[: _MESSAGE_MAX_CHARS - 3] + "..."
    return compact


def record_problem_outcome(code: str, detail: str | None = None) -> None:
    state = _telemetry_state.get()
    if state is not None:
        state.problem_code = code
        state.problem_detail = detail


def record_mcp_outcome(code: str, message: str | None = None) -> None:
    state = cast(_TelemetryState, _telemetry_state.get())
    state.mcp_code = code
    state.mcp_message = message


def reset_mcp_outcome() -> None:
    state = _telemetry_state.get()
    if state is None:
        state = _TelemetryState()
        _telemetry_state.set(state)
    state.mcp_code = None
    state.mcp_message = None


def current_mcp_outcome() -> tuple[str | None, str | None]:
    state = cast(_TelemetryState, _telemetry_state.get())
    return state.mcp_code, state.mcp_message


def set_telemetry_actor(user_id: str | None, actor_token_id: str | None) -> None:
    state = _telemetry_state.get()
    if state is not None:
        state.user_id = user_id
        state.actor_token_id = actor_token_id


def current_telemetry_actor() -> tuple[str | None, str | None]:
    state = cast(_TelemetryState, _telemetry_state.get())
    return state.user_id, state.actor_token_id


def _run_sink(sink: ServiceEventSink, event: ServiceEventInput) -> None:
    try:
        sink(event)
    except Exception:  # noqa: BLE001 — telemetry persistence must never break requests
        SERVICE_EVENT_WRITE_ERRORS.inc()


def emit_service_event(event: ServiceEventInput) -> None:
    sink = _sink
    if sink is None:
        return
    if get_settings().store_backend == "memory":
        _run_sink(sink, event)
        return
    try:
        _sink_executor.submit(_run_sink, sink, event)
    except Exception:  # noqa: BLE001
        SERVICE_EVENT_WRITE_ERRORS.inc()


def _route_label(scope: Scope) -> str:
    route = scope.get("route")
    path_tmpl = getattr(route, "path", None)
    if isinstance(path_tmpl, str) and path_tmpl:
        return path_tmpl
    raw_path = str(scope.get("path") or "")
    if raw_path in _STATIC_PATHS:
        return raw_path
    return "<unmatched>"


def _should_record_http_event(status_code: int, code: str, duration_ms: int) -> bool:
    if duration_ms >= SLOW_REQUEST_THRESHOLD_MS:
        return True
    if status_code >= 500:
        return True
    if code in _AUTH_SKIP_CODES:
        return False
    return status_code >= 400


def _emit_structured_log(
    *,
    request_id: str,
    process: str,
    surface: str,
    route_or_tool: str,
    method: str | None,
    status_code: int | None,
    code: str,
    duration_ms: int,
    user_id: str | None,
    actor_token_id: str | None,
    now: datetime,
) -> None:
    _ensure_telemetry_handler()
    payload = {
        "ts": format_instant(now),
        "request_id": request_id,
        "process": process,
        "surface": surface,
        "target": route_or_tool,
        "method": method,
        "status": status_code,
        "code": code,
        "duration_ms": duration_ms,
        "user_id": user_id,
        "actor_token_id": actor_token_id,
    }
    _telemetry_logger.info(json.dumps(payload, separators=(",", ":")))


def record_mcp_tool_result(
    *,
    surface: str,
    tool: str,
    seconds: float,
    outcome: str,
    message: str | None = None,
) -> None:
    MCP_TOOL_CALLS.labels(surface=surface, tool=tool, outcome=outcome).inc()
    MCP_TOOL_SECONDS.labels(surface=surface, tool=tool).observe(seconds)
    duration_ms = int(seconds * 1000)
    if outcome == "ok" and duration_ms < SLOW_REQUEST_THRESHOLD_MS:
        return
    user_id, actor_token_id = current_telemetry_actor()
    emit_service_event(
        ServiceEventInput(
            request_id=get_request_id() or "",
            process=current_process_role(),
            surface=surface,
            route_or_tool=tool,
            method=None,
            status_code=200,
            user_id=user_id,
            actor_token_id=actor_token_id,
            code=outcome if outcome != "ok" else "SLOW_CALL",
            message=_sanitize_message(message),
            duration_ms=duration_ms,
            created_at=utc_now(),
        )
    )


class ServiceTelemetryMiddleware:
    """Measure every HTTP request once and emit Service Events on failure or slowness."""

    def __init__(self, app: ASGIApp, *, surface: str = "api") -> None:
        self.app = app
        self.surface = surface

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = _TelemetryState()
        token = _telemetry_state.set(state)
        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message: dict[str, object]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = cast(int, message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = max(0.0, time.perf_counter() - started)
            duration_ms = int(elapsed * 1000)
            route = _route_label(scope)
            method = str(scope.get("method") or "UNKNOWN")
            process = current_process_role()
            status_class = f"{status_code // 100}xx"
            code = state.problem_code
            if not code:
                code = "OK" if status_code < 400 else f"HTTP_{status_code}"
            HTTP_REQUESTS.labels(
                process=process,
                route=route,
                method=method,
                status_class=status_class,
                code=code,
            ).inc()
            HTTP_REQUEST_SECONDS.labels(process=process, route=route).observe(elapsed)
            rid = get_request_id()
            if not rid:
                scoped = scope.get(SCOPE_KEY)
                rid = scoped if isinstance(scoped, str) else ""
            now = utc_now()
            _emit_structured_log(
                request_id=rid,
                process=process,
                surface=self.surface,
                route_or_tool=route,
                method=method,
                status_code=status_code,
                code=code,
                duration_ms=duration_ms,
                user_id=state.user_id,
                actor_token_id=state.actor_token_id,
                now=now,
            )
            if _should_record_http_event(status_code, code, duration_ms):
                event_code = (
                    "SLOW_CALL"
                    if status_code < 400 and code == "OK"
                    else code
                )
                emit_service_event(
                    ServiceEventInput(
                        request_id=rid,
                        process=process,
                        surface=self.surface,
                        route_or_tool=route,
                        method=method,
                        status_code=status_code,
                        user_id=state.user_id,
                        actor_token_id=state.actor_token_id,
                        code=event_code,
                        message=_sanitize_message(state.problem_detail),
                        duration_ms=duration_ms,
                        created_at=now,
                    )
                )
            _telemetry_state.reset(token)
