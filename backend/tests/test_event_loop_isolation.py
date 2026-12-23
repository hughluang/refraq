"""Blocking I/O stays off the asyncio thread, and a disconnect cancels run_sql."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.responses import JSONResponse

from backend.admin.errors import AuthUnauthenticated
from backend.admin.mcp_gate import McpResourceGate
from backend.admin.principal import ResourceSurface
from backend.core.admission import (
    _current_bridge,
    await_admitted,
    bind_admission_cancel,
)
from backend.core.bulkhead import reset_peek_bulkhead
from backend.core.health import readyz_bounded
from backend.core.pagination import PageParams
from backend.entity.mcp.server import _BINDINGS, _execute
from backend.entity.routers.data import http_query
from backend.metadata.routers.catalog import search_objects


def test_auth_gate_resolves_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, threading.Thread] = {}

    def _resolve(*_args: object, **_kwargs: object) -> None:
        seen["thread"] = threading.current_thread()
        time.sleep(0.2)
        raise AuthUnauthenticated()

    monkeypatch.setattr(
        "backend.admin.mcp_gate.resolve_bearer_principal", _resolve
    )

    async def _app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    messages: list[dict[str, Any]] = []

    async def _send(message: dict[str, Any]) -> None:
        messages.append(message)

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp/entity",
        "raw_path": b"/mcp/entity",
        "query_string": b"",
        "headers": [(b"authorization", b"Bearer nope")],
        "client": ("127.0.0.1", 9),
        "server": ("test", 80),
    }
    gate = McpResourceGate(_app, surface=ResourceSurface.ENTITY_MCP)

    async def _run() -> None:
        task = asyncio.create_task(gate(scope, _receive, _send))
        await asyncio.sleep(0.05)
        assert seen["thread"] is not threading.current_thread()
        await task

    asyncio.run(_run())
    assert messages[0]["status"] == 401


def test_readyz_returns_503_without_blocking_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = threading.Event()

    def _stall() -> JSONResponse:
        try:
            time.sleep(0.6)
            return JSONResponse(status_code=200, content={"status": "ready"})
        finally:
            done.set()

    monkeypatch.setattr("backend.core.health.READYZ_DEADLINE_SEC", 0.15)
    monkeypatch.setattr("backend.core.health.probe_ready", _stall)

    async def _run() -> JSONResponse:
        tick = asyncio.create_task(asyncio.sleep(0.02))
        started = time.perf_counter()
        response = await readyz_bounded()
        elapsed = time.perf_counter() - started
        await tick
        assert elapsed < 0.45
        return response

    response = asyncio.run(_run())
    assert response.status_code == 503
    assert json.loads(response.body) == {
        "status": "not_ready",
        "detail": "readiness probe timed out",
    }
    assert done.wait(timeout=2)


def test_non_admitted_tool_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    release = threading.Event()
    seen: dict[str, threading.Thread] = {}

    def _handler(_principal: object, _args: object) -> dict[str, bool]:
        seen["thread"] = threading.current_thread()
        started.set()
        if not release.wait(timeout=2):
            raise TimeoutError("handler stayed on the event loop")
        return {"ok": True}

    binding = replace(_BINDINGS["list_entities"], handler=_handler, admits=False)

    def _open(name: str, arguments: dict[str, Any]) -> tuple[object, object, dict[str, Any]]:
        assert name == "list_entities"
        assert arguments == {}
        return binding, object(), {}

    monkeypatch.setattr("backend.entity.mcp.server._open", _open)

    async def _run() -> str:
        task = asyncio.create_task(_execute("list_entities", {}))
        assert await asyncio.to_thread(started.wait, 2)
        assert seen["thread"] is not threading.current_thread()
        release.set()
        return await task

    assert json.loads(asyncio.run(_run())) == {"ok": True}


def test_entity_data_query_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, threading.Thread] = {}

    def _query(*_args: object, **_kwargs: object) -> dict[str, list[object]]:
        seen["thread"] = threading.current_thread()
        time.sleep(0.2)
        return {"rows": []}

    monkeypatch.setattr(
        "backend.entity.routers.data.data_service.query_rows", _query
    )

    class _Request:
        async def json(self) -> dict[str, Any]:
            return {}

    async def _run() -> dict[str, Any]:
        task = asyncio.create_task(
            http_query("orders", _Request(), SimpleNamespace(id="user_1"))  # type: ignore[arg-type]
        )
        await asyncio.sleep(0.05)
        assert seen["thread"] is not threading.current_thread()
        return await task

    assert asyncio.run(_run()) == {"rows": []}


def test_lexical_catalog_search_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, threading.Thread] = {}

    def _search(*_args: object, **_kwargs: object) -> SimpleNamespace:
        seen["thread"] = threading.current_thread()
        time.sleep(0.2)
        return SimpleNamespace(items=[], rank_mode="lexical", truncated=False)

    monkeypatch.setattr(
        "backend.metadata.routers.catalog.embedding_configured", lambda: False
    )
    monkeypatch.setattr(
        "backend.metadata.routers.catalog.catalog_reads.search_visible_source_ids",
        lambda _user_id: [],
    )
    monkeypatch.setattr(
        "backend.metadata.routers.catalog.catalog_reads.search_objects", _search
    )

    async def _run() -> None:
        task = asyncio.create_task(
            search_objects(
                q="orders",
                page=PageParams(limit=10, offset=0),
                user=SimpleNamespace(id="user_1"),  # type: ignore[arg-type]
            )
        )
        await asyncio.sleep(0.05)
        assert seen["thread"] is not threading.current_thread()
        found = await task
        assert found.rank_mode == "lexical"
        assert found.items == []

    asyncio.run(_run())


def test_await_admitted_still_returns_the_worker_result() -> None:
    reset_peek_bulkhead()

    async def _run() -> str:
        return await await_admitted("user-ok", lambda: "ok")

    assert asyncio.run(_run()) == "ok"


def test_disconnect_fires_the_admission_cancel_hook() -> None:
    reset_peek_bulkhead()
    started = threading.Event()
    cancelled = threading.Event()
    finished = threading.Event()

    def _work() -> str:
        assert bind_admission_cancel(cancelled.set)
        started.set()
        if not cancelled.wait(timeout=2):
            raise TimeoutError("cancel hook was not fired")
        finished.set()
        return "done"

    async def _run() -> None:
        task = asyncio.create_task(await_admitted("user-cancel", _work))
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())
    assert cancelled.is_set()
    assert finished.wait(timeout=2)


def test_client_cancel_maps_statement_cancel_to_entity_sql_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_canceled_statement(monkeypatch, fire=True) == "ENTITY_SQL_CANCELLED"


def test_statement_cancel_without_disconnect_stays_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_canceled_statement(monkeypatch, fire=False) == "ENTITY_SQL_TIMEOUT"


def _run_canceled_statement(monkeypatch: pytest.MonkeyPatch, *, fire: bool) -> str:
    from datetime import datetime, timezone

    from backend.admin.user_store import UserRecord
    from backend.entity.errors import EntitySqlCancelled, EntitySqlTimeout
    from backend.entity.mcp.sql import run_entity_sql
    from backend.worker.parameters import assemble_system_parameters

    reset_peek_bulkhead()
    assemble_system_parameters()
    monkeypatch.setattr(
        "backend.entity.mcp.sql.sign_read_contexts",
        lambda *args, **kwargs: "tok",
    )

    class _Canceled(Exception):
        sqlstate = "57014"

    calls: list[str] = []

    class _Cursor:
        def __enter__(self) -> _Cursor:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def execute(self, _sql: str, _params: object = None, **_kwargs: object) -> None:
            if fire:
                bridge = _current_bridge()
                assert bridge is not None
                bridge.fire()
            raise _Canceled()

        def fetchall(self) -> list[object]:
            return []

    class _Raw:
        def cursor(self) -> _Cursor:
            return _Cursor()

        def cancel(self) -> None:
            calls.append("cancel")

    class _Conn:
        def __init__(self) -> None:
            self.connection = SimpleNamespace(driver_connection=_Raw())

        def begin(self) -> SimpleNamespace:
            return SimpleNamespace(rollback=lambda: None)

        def exec_driver_sql(self, _sql: str, _params: object = None) -> None:
            return None

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        "backend.entity.mcp.sql.get_entity_reader_engine",
        lambda: SimpleNamespace(connect=_Conn),
    )
    user = UserRecord(
        id="user_1",
        account="reader",
        display_name="Reader",
        password_hash=None,
        role_ids=("role_1",),
        status="active",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    def _work() -> str:
        try:
            run_entity_sql(
                "SELECT 1",
                user,
                pat_id=None,
                request_id=None,
                max_rows=1,
            )
        except (EntitySqlCancelled, EntitySqlTimeout) as exc:
            return exc.code
        raise AssertionError("expected a statement cancel")

    async def _run() -> str:
        return await await_admitted("user-sql", _work)

    code = asyncio.run(_run())
    if fire:
        assert calls == ["cancel"]
    return code
