"""Runtime capacity: load shed, admission share, /metrics."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.core.bulkhead import (
    ActorShareExceeded,
    CapacityExceeded,
    PeekBulkhead,
    get_peek_bulkhead,
    reset_peek_bulkhead,
)
from backend.core.admission import await_admitted
from backend.core.errors import (
    AdmissionActorLimitExceeded,
    AdmissionCapacityExceeded,
    PlatformCapacityExceeded,
    PlatformTimeout,
)
from backend.core.load_shed import LoadSheddingMiddleware
from backend.core.db import map_platform_db_error, reset_db_singletons, session_scope
from backend.core.runtime import (
    get_runtime_capacity,
    log_capacity_warnings,
    reset_runtime_capacity,
    set_process_role,
)
from backend.core.worker_runtime import init_parent_worker_runtime
from backend.entity.entity_db import open_entity_pool_when_persistent
from backend.main import app
from backend.worker.app import ensure_persistent_entity_pool_or_abort


def test_healthz_and_metrics_bypass_and_render() -> None:
    with TestClient(app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        body = metrics.text
        assert "refraq_http_inflight" in body
        assert "refraq_admission_slots_limit" in body
        assert "refraq_admission_actor_share_limit" in body
        assert "refraq_db_pool_size" in body


def test_peek_bulkhead_share_and_total() -> None:
    cabin = PeekBulkhead(slots=2, share=1)
    hold = threading.Event()

    def _block() -> str:
        hold.wait(timeout=2)
        return "ok"

    first = cabin.submit_nowait("u1", _block)
    with pytest.raises(ActorShareExceeded) as share:
        cabin.submit_nowait("u1", _block)
    assert share.value.limit == 1
    second = cabin.submit_nowait("u2", _block)
    with pytest.raises(CapacityExceeded) as full:
        cabin.submit_nowait("u3", _block)
    assert full.value.limit == 2
    hold.set()
    assert first.result(timeout=2) == "ok"
    assert second.result(timeout=2) == "ok"
    cabin.shutdown()


def test_await_admitted_maps_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRAQ_ADMISSION_SLOTS", "2")
    monkeypatch.setenv("REFRAQ_ADMISSION_ACTOR_SHARE", "1")
    reset_runtime_capacity()
    reset_peek_bulkhead()
    hold = threading.Event()

    def _block() -> str:
        hold.wait(timeout=2)
        return "ok"

    async def _run() -> None:
        t1 = asyncio.create_task(await_admitted("user-a", _block))
        await asyncio.sleep(0.05)
        with pytest.raises(AdmissionActorLimitExceeded) as share:
            await await_admitted("user-a", lambda: "no")
        assert share.value.http_status == 429
        assert share.value.extra_headers()["Retry-After"] == "1"
        t2 = asyncio.create_task(await_admitted("user-b", _block))
        await asyncio.sleep(0.05)
        with pytest.raises(AdmissionCapacityExceeded) as cabin:
            await await_admitted("user-c", lambda: "no")
        assert cabin.value.http_status == 503
        hold.set()
        assert await t1 == "ok"
        assert await t2 == "ok"

    asyncio.run(_run())
    reset_peek_bulkhead()
    reset_runtime_capacity()


def test_load_shed_returns_problem_details(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRAQ_HTTP_MAX_INFLIGHT", "1")
    reset_runtime_capacity()
    started = threading.Event()
    release = threading.Event()

    async def inner(scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            return
        path = scope.get("path") or ""
        if path == "/metrics":
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"metrics"})
            return
        started.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    async def _call(app, path: str) -> tuple[int, bytes, dict[str, str]]:
        status_box: list[int] = []
        body = bytearray()
        headers: dict[str, str] = {}

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, object]) -> None:
            if message["type"] == "http.response.start":
                status_box.append(int(message["status"]))  # type: ignore[arg-type]
                raw = message.get("headers") or []
                for key, value in raw:  # type: ignore[misc]
                    headers[key.decode("latin-1").lower()] = value.decode("latin-1")
            elif message["type"] == "http.response.body":
                body.extend(message.get("body") or b"")  # type: ignore[arg-type]

        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 123),
                "server": ("127.0.0.1", 80),
            },
            receive,
            send,
        )
        return status_box[0], bytes(body), headers

    async def _run() -> None:
        wrapped = LoadSheddingMiddleware(inner)
        first = asyncio.create_task(_call(wrapped, "/sources"))
        for _ in range(50):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        status, body, headers = await _call(wrapped, "/sources")
        assert status == 503
        assert b"PLATFORM_CAPACITY_EXCEEDED" in body
        assert headers.get("retry-after") == "1"
        metrics_status, _metrics_body, _ = await _call(wrapped, "/metrics")
        assert metrics_status == 200
        release.set()
        first_status, first_body, _ = await first
        assert first_status == 200
        assert first_body == b"ok"

    asyncio.run(_run())
    reset_runtime_capacity()


def test_role_defaults_and_actor_share() -> None:
    set_process_role("api")
    reset_runtime_capacity()
    api = get_runtime_capacity()
    assert api.role == "api"
    assert api.pool_size == 8
    assert api.max_overflow == 4
    assert api.thread_tokens == 8
    assert api.admission_slots == 32
    assert api.admission_actor_share == 8
    assert api.statement_timeout_ms == 30_000
    assert api.connect_timeout_sec == 5.0
    assert api.redis_connect_timeout_sec == 2.0
    assert api.redis_socket_timeout_sec == 3.0
    assert api.uvicorn_limit_concurrency == api.http_max_inflight + 32
    assert api.entity_pool_size == 4
    assert api.entity_max_overflow == 0
    assert api.entity_pool_count == 2
    assert api.process_pool_budget == (
        api.pool_max_connections + 2 * api.entity_pool_max_connections
    )

    set_process_role("mcp")
    reset_runtime_capacity()
    mcp = get_runtime_capacity()
    assert mcp.pool_size == 5
    assert mcp.max_overflow == 3
    assert mcp.thread_tokens == 4
    assert mcp.admission_slots == 16
    assert mcp.admission_actor_share == 8
    assert mcp.uvicorn_limit_concurrency is None
    assert mcp.entity_pool_size == 1
    assert mcp.entity_max_overflow == 0
    assert mcp.entity_pool_count == 0
    assert mcp.process_pool_budget == mcp.pool_max_connections

    set_process_role("worker")
    reset_runtime_capacity()
    worker = get_runtime_capacity()
    assert worker.thread_tokens == 0
    assert worker.admission_slots == 0
    assert worker.admission_actor_share == 0
    assert worker.statement_timeout_ms is None
    assert worker.http_max_inflight == 0
    assert worker.entity_pool_size == 5
    assert worker.entity_max_overflow == 5
    assert worker.entity_pool_count == 1
    assert worker.process_pool_budget == (
        worker.pool_max_connections + worker.entity_pool_max_connections
    )

    set_process_role("job_child")
    reset_runtime_capacity()
    job_child = get_runtime_capacity()
    assert job_child.role == "job_child"
    assert job_child.pool_size == 2
    assert job_child.max_overflow == 1
    assert job_child.entity_pool_size == 2
    assert job_child.entity_max_overflow == 1
    assert job_child.entity_pool_count == 1
    assert job_child.statement_timeout_ms is None
    assert job_child.process_pool_budget == 6

    set_process_role("entity_mcp")
    reset_runtime_capacity()
    entity_mcp = get_runtime_capacity()
    assert entity_mcp.role == "entity_mcp"
    assert entity_mcp.pool_size == 5
    assert entity_mcp.max_overflow == 3
    assert entity_mcp.thread_tokens == 4
    assert entity_mcp.admission_slots == 16
    assert entity_mcp.admission_actor_share == 8
    assert entity_mcp.http_max_inflight == 16
    assert entity_mcp.statement_timeout_ms == 30_000
    assert entity_mcp.uvicorn_limit_concurrency is None
    assert entity_mcp.entity_pool_size == 4
    assert entity_mcp.entity_max_overflow == 0
    assert entity_mcp.entity_pool_count == 1
    assert entity_mcp.process_pool_budget == (
        entity_mcp.pool_max_connections + entity_mcp.entity_pool_max_connections
    )

    set_process_role("api")
    reset_runtime_capacity()


def test_entity_mcp_env_role_labels_reader_pool(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("REFRAQ_PROCESS_ROLE", "entity_mcp")
    reset_runtime_capacity()
    cap = get_runtime_capacity()
    assert cap.role == "entity_mcp"
    assert cap.entity_pool_count == 1
    with caplog.at_level(logging.INFO, logger="backend.core.runtime"):
        log_capacity_warnings(cap)
    assert "which=reader" in caplog.text
    assert "which=owner" not in caplog.text
    reset_runtime_capacity()


def test_api_honors_explicit_zero_admission_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_ADMISSION_SLOTS", "0")
    set_process_role("api")
    reset_runtime_capacity()
    cap = get_runtime_capacity()
    assert cap.admission_slots == 0
    assert cap.admission_actor_share == 0
    reset_runtime_capacity()


def test_init_parent_worker_runtime_logs_banner(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("REFRAQ_PROCESS_ROLE", "worker")
    reset_runtime_capacity()
    with caplog.at_level(logging.INFO, logger="backend.core.runtime"):
        init_parent_worker_runtime()
    assert "runtime capacity role=worker" in caplog.text
    assert "admission_slots=0" in caplog.text
    assert "runtime capacity entity pool=" in caplog.text
    reset_runtime_capacity()


def test_init_parent_worker_runtime_marks_role_before_banner(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("REFRAQ_PROCESS_ROLE", raising=False)
    set_process_role("api")
    reset_runtime_capacity()
    with caplog.at_level(logging.INFO, logger="backend.core.runtime"):
        init_parent_worker_runtime()
    assert get_runtime_capacity().role == "worker"
    assert "runtime capacity role=worker" in caplog.text
    set_process_role("api")
    reset_runtime_capacity()


def test_open_entity_pool_is_noop_in_memory() -> None:
    open_entity_pool_when_persistent()


class _PersistentNoEntityUrl:
    store_backend = "persistent"
    entity_database_url = None


def test_entity_engine_connect_args_include_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_PROCESS_ROLE", "api")
    monkeypatch.setenv(
        "ENTITY_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/refraq_entity"
    )
    reset_runtime_capacity()
    from backend.core.config import reset_settings_cache
    from backend.entity import entity_db as entity_db_mod

    reset_settings_cache()
    entity_db_mod.reset_entity_engine()
    captured: dict[str, object] = {}
    real_create_engine = entity_db_mod.create_engine

    def _capture(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return real_create_engine("sqlite://")

    monkeypatch.setattr(entity_db_mod, "create_engine", _capture)
    entity_db_mod.get_entity_engine()
    connect_args = captured.get("connect_args")
    assert isinstance(connect_args, dict)
    options = str(connect_args.get("options") or "")
    assert "lock_timeout=5000" in options
    assert "idle_in_transaction_session_timeout=60000" in options
    assert "statement_timeout=30000" in options
    assert connect_args.get("connect_timeout") == int(
        get_runtime_capacity().connect_timeout_sec
    )
    assert captured.get("poolclass") is not None
    from backend.core.db import ObservedQueuePool

    assert captured.get("poolclass") is ObservedQueuePool
    assert captured.get("pool_size") == 4
    assert captured.get("max_overflow") == 0
    entity_db_mod.reset_entity_engine()
    reset_settings_cache()
    reset_runtime_capacity()


def test_api_persistent_open_entity_pool_requires_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.entity.entity_db.get_settings", lambda: _PersistentNoEntityUrl()
    )
    with pytest.raises(ValueError, match="ENTITY_DATABASE_URL"):
        open_entity_pool_when_persistent()


def test_entity_pool_gate_aborts_when_url_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "backend.entity.entity_db.get_settings", lambda: _PersistentNoEntityUrl()
    )
    with pytest.raises(SystemExit) as aborted:
        ensure_persistent_entity_pool_or_abort()
    assert aborted.value.code == 1
    err = capsys.readouterr().err
    assert "entity pool open failed" in err
    assert "ENTITY_DATABASE_URL" in err


def test_entity_pool_gate_aborts_when_connect_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _refuse() -> None:
        raise OSError("connection refused")

    monkeypatch.setattr("backend.worker.app.init_worker_entity_pool", _refuse)
    with pytest.raises(SystemExit) as aborted:
        ensure_persistent_entity_pool_or_abort()
    assert aborted.value.code == 1
    assert "connection refused" in capsys.readouterr().err


def test_celeryd_after_setup_propagates_entity_pool_systemexit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from celery.signals import celeryd_after_setup

    monkeypatch.setattr(
        "backend.entity.entity_db.get_settings", lambda: _PersistentNoEntityUrl()
    )
    with pytest.raises(SystemExit) as aborted:
        celeryd_after_setup.send(sender="test@host")
    assert aborted.value.code == 1


def test_celery_signal_send_swallows_exception_not_systemexit() -> None:
    from celery.utils.dispatch import Signal

    swallowed = Signal(name="entity-pool-exception", providing_args=set())

    def _raise_exception(**_kwargs: object) -> None:
        raise ValueError("ENTITY_DATABASE_URL")

    swallowed.connect(_raise_exception, weak=False)
    responses = swallowed.send(sender="test@host")
    assert len(responses) == 1
    assert isinstance(responses[0][1], ValueError)

    aborting = Signal(name="entity-pool-systemexit", providing_args=set())

    def _raise_systemexit(**_kwargs: object) -> None:
        raise SystemExit(1)

    aborting.connect(_raise_systemexit, weak=False)
    with pytest.raises(SystemExit) as aborted:
        aborting.send(sender="test@host")
    assert aborted.value.code == 1


def test_worker_process_role_engine_omits_statement_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_PROCESS_ROLE", "worker")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/refraq"
    )
    reset_runtime_capacity()
    reset_db_singletons()
    captured: dict[str, object] = {}
    from backend.core import db as db_mod

    real_create_engine = db_mod.create_engine

    def _capture(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return real_create_engine("sqlite://")

    monkeypatch.setattr(db_mod, "create_engine", _capture)
    db_mod.get_engine()
    connect_args = captured.get("connect_args")
    assert isinstance(connect_args, dict)
    options = str(connect_args.get("options") or "")
    assert "statement_timeout" not in options
    assert "idle_in_transaction_session_timeout" not in options
    assert "TimeZone=UTC" in options
    assert connect_args.get("connect_timeout") == int(
        get_runtime_capacity().connect_timeout_sec
    )
    reset_db_singletons()
    reset_runtime_capacity()


def test_http_role_engine_sets_idle_timeout_and_connect_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_PROCESS_ROLE", "api")
    monkeypatch.setenv("REFRAQ_DB_CONNECT_TIMEOUT_SEC", "7")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/refraq"
    )
    reset_runtime_capacity()
    reset_db_singletons()
    from backend.core.config import reset_settings_cache
    from backend.core import db as db_mod

    reset_settings_cache()
    captured: dict[str, object] = {}
    real_create_engine = db_mod.create_engine

    def _capture(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return real_create_engine("sqlite://")

    monkeypatch.setattr(db_mod, "create_engine", _capture)
    db_mod.get_engine()
    connect_args = captured.get("connect_args")
    assert isinstance(connect_args, dict)
    options = str(connect_args.get("options") or "")
    assert "statement_timeout=30000" in options
    assert "idle_in_transaction_session_timeout=60000" in options
    assert connect_args.get("connect_timeout") == 7
    probe = db_mod._probe_connect_args("postgresql://u:p@127.0.0.1/refraq")
    assert probe["connect_timeout"] == 2
    assert "statement_timeout=2000" in str(probe["options"])
    assert "idle_in_transaction_session_timeout" not in str(probe["options"])
    assert db_mod._probe_connect_args("sqlite://") == {}
    reset_db_singletons()
    reset_settings_cache()
    reset_runtime_capacity()


def test_probe_engine_is_created_once_under_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/refraq"
    )
    reset_runtime_capacity()
    reset_db_singletons()
    from backend.core.config import reset_settings_cache
    from backend.core import db as db_mod

    reset_settings_cache()
    created: list[object] = []
    create_lock = threading.Lock()
    started = threading.Barrier(8)
    real_create_engine = db_mod.create_engine

    def _slow_create(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        time.sleep(0.05)
        engine = real_create_engine("sqlite://")
        with create_lock:
            created.append(engine)
        return engine

    monkeypatch.setattr(db_mod, "create_engine", _slow_create)
    results: list[object] = []
    errors: list[BaseException] = []
    results_lock = threading.Lock()

    def _call() -> None:
        try:
            started.wait(timeout=2)
            engine = db_mod._probe_engine_for_ping()
        except BaseException as exc:
            with results_lock:
                errors.append(exc)
            return
        with results_lock:
            results.append(engine)

    threads = [threading.Thread(target=_call) for _ in range(8)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        assert not any(thread.is_alive() for thread in threads)
        assert errors == []
        assert len(created) == 1
        assert len(results) == 8
        assert all(engine is created[0] for engine in results)
    finally:
        reset_db_singletons()
        reset_settings_cache()
        reset_runtime_capacity()


def test_io_timeout_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRAQ_DB_CONNECT_TIMEOUT_SEC", "0")
    monkeypatch.setenv("REFRAQ_REDIS_SOCKET_CONNECT_TIMEOUT_SEC", "4")
    monkeypatch.setenv("REFRAQ_REDIS_SOCKET_TIMEOUT_SEC", "9")
    reset_runtime_capacity()
    cap = get_runtime_capacity()
    assert cap.connect_timeout_sec == 1.0
    assert cap.redis_connect_timeout_sec == 4.0
    assert cap.redis_socket_timeout_sec == 9.0
    reset_runtime_capacity()


def test_redis_client_sets_socket_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import reset_settings_cache
    from backend.core.redis_client import get_redis, reset_redis_singleton

    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/15")
    reset_settings_cache()
    reset_runtime_capacity()
    captured: dict[str, object] = {}

    def _from_url(url: str, **kwargs: object) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr("backend.core.redis_client.Redis.from_url", _from_url)
    reset_redis_singleton()
    get_redis()
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["socket_connect_timeout"] == 2.0
    assert kwargs["socket_timeout"] == 3.0
    assert kwargs["decode_responses"] is True
    reset_redis_singleton()
    reset_settings_cache()
    reset_runtime_capacity()


def test_platform_capacity_error_headers() -> None:
    exc = PlatformCapacityExceeded()
    assert exc.http_status == 503
    assert exc.extra_headers() == {"Retry-After": "1"}


def test_platform_timeout_has_no_retry_after() -> None:
    exc = PlatformTimeout()
    assert exc.http_status == 504
    assert exc.extra_headers() == {}


def test_map_platform_db_error_pool_timeout() -> None:
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    mapped = map_platform_db_error(PoolTimeoutError())
    assert isinstance(mapped, PlatformCapacityExceeded)


def test_map_platform_db_error_query_canceled() -> None:
    from sqlalchemy.exc import OperationalError

    class QueryCanceled(Exception):
        sqlstate = "57014"

    wrapped = OperationalError("SELECT 1", {}, QueryCanceled())
    mapped = map_platform_db_error(wrapped)
    assert isinstance(mapped, PlatformTimeout)
    assert mapped.extra_headers() == {}


def test_map_platform_db_error_too_many_connections() -> None:
    class TooMany(Exception):
        sqlstate = "53300"

    mapped = map_platform_db_error(TooMany())
    assert isinstance(mapped, PlatformCapacityExceeded)


def test_map_platform_db_error_connection_timeout_type() -> None:
    class ConnectionTimeout(Exception):
        pass

    mapped = map_platform_db_error(ConnectionTimeout())
    assert isinstance(mapped, PlatformCapacityExceeded)


def test_map_platform_db_error_ignores_other() -> None:
    assert map_platform_db_error(RuntimeError("driver")) is None


def test_session_scope_maps_query_canceled(monkeypatch: pytest.MonkeyPatch) -> None:
    class QueryCanceled(Exception):
        sqlstate = "57014"

    class _Session:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise QueryCanceled()

        def rollback(self) -> None:
            return None

        def close(self) -> None:
            return None

        def commit(self) -> None:
            return None

    monkeypatch.setattr(
        "backend.core.db.get_session_factory", lambda: (lambda: _Session())
    )
    with pytest.raises(PlatformTimeout):
        with session_scope() as session:
            session.execute("SELECT 1")  # type: ignore[arg-type]


def test_hybrid_does_not_swallow_platform_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.metadata.catalog import search_hybrid

    monkeypatch.setattr(
        search_hybrid, "embed_texts", lambda _texts, **_kw: [[0.1, 0.2]]
    )
    monkeypatch.setattr(search_hybrid, "current_generation", lambda: 1)

    class _Store:
        def nearest_embeddings(self, **_kw: object) -> list[str]:
            raise PlatformTimeout()

    monkeypatch.setattr(search_hybrid, "get_catalog_store", lambda: _Store())
    with pytest.raises(PlatformTimeout):
        search_hybrid.vector_page(
            query="orders",
            kind="object",
            id_of=lambda item: item,
            limit=10,
            offset=0,
        )


def _fallback_count(reason: str) -> float:
    from prometheus_client import generate_latest

    from backend.core.metrics import REGISTRY

    prefix = f'refraq_catalog_search_vector_errors_total{{reason="{reason}"}}'
    total = 0.0
    for line in generate_latest(REGISTRY).decode().splitlines():
        if line.startswith(prefix + " "):
            total += float(line.rsplit(" ", 1)[-1])
    return total


def _hybrid_count(outcome: str) -> float:
    from prometheus_client import generate_latest

    from backend.core.metrics import REGISTRY

    prefix = f'refraq_catalog_search_hybrid_total{{outcome="{outcome}"}}'
    total = 0.0
    for line in generate_latest(REGISTRY).decode().splitlines():
        if line.startswith(prefix + " "):
            total += float(line.rsplit(" ", 1)[-1])
    return total


def test_vector_embed_timeout_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.admin.model_services.errors import ModelServiceUnavailable
    from backend.metadata.catalog import search_hybrid
    from backend.metadata.errors import CatalogSearchEmbedFailed

    def _boom(*_args: object, **_kwargs: object) -> list[list[float]]:
        raise ModelServiceUnavailable("Cannot reach embeddings URL")

    monkeypatch.setattr(search_hybrid, "embed_texts", _boom)
    before = _fallback_count("embed_failed")
    with pytest.raises(CatalogSearchEmbedFailed):
        search_hybrid.vector_page(
            query="orders",
            kind="object",
            id_of=lambda item: item,
            limit=10,
            offset=0,
        )
    assert _fallback_count("embed_failed") == before + 1


def test_vector_no_vectors_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.metadata.catalog import search_hybrid
    from backend.metadata.errors import CatalogSearchEmbedFailed

    monkeypatch.setattr(search_hybrid, "embed_texts", lambda *_a, **_k: [])
    before = _fallback_count("no_vectors")
    with pytest.raises(CatalogSearchEmbedFailed):
        search_hybrid.vector_page(
            query="orders",
            kind="object",
            id_of=lambda item: item,
            limit=10,
            offset=0,
        )
    assert _fallback_count("no_vectors") == before + 1


def test_vector_empty_neighbors_is_empty_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.metadata.catalog import search_hybrid

    monkeypatch.setattr(search_hybrid, "embed_texts", lambda *_a, **_k: [[0.1, 0.2]])
    monkeypatch.setattr(search_hybrid, "current_generation", lambda: 1)

    class _Store:
        def nearest_embeddings(self, **_kw: object) -> list[str]:
            return []

    monkeypatch.setattr(search_hybrid, "get_catalog_store", lambda: _Store())
    before = _fallback_count("no_neighbors")
    before_vec = _hybrid_count("vector")
    page, truncated = search_hybrid.vector_page(
        query="orders",
        kind="object",
        id_of=lambda item: item,
        limit=10,
        offset=0,
    )
    assert page == []
    assert truncated is False
    assert _fallback_count("no_neighbors") == before
    assert _hybrid_count("vector") == before_vec + 1


def test_vector_page_records_vector_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.metadata.catalog import search_hybrid

    monkeypatch.setattr(search_hybrid, "embed_texts", lambda *_a, **_k: [[0.1, 0.2]])
    monkeypatch.setattr(search_hybrid, "current_generation", lambda: 1)

    class _Store:
        def nearest_embeddings(self, **_kw: object) -> list[str]:
            return ["a"]

        def get_objects_by_ids(self, ids: list[str]) -> list[str]:
            return ids

    monkeypatch.setattr(search_hybrid, "get_catalog_store", lambda: _Store())
    before = _hybrid_count("vector")
    page, truncated = search_hybrid.vector_page(
        query="orders",
        kind="object",
        id_of=lambda item: item,
        limit=10,
        offset=0,
    )
    assert page == ["a"]
    assert truncated is False
    assert _hybrid_count("vector") == before + 1


def test_project_embedding_truncates_and_passes_short() -> None:
    from backend.admin.model_services.embeddings import project_embedding

    short = [0.3, 0.4]
    assert project_embedding(short, dim=4) == short
    long = [3.0, 4.0] + [0.0] * 10
    out = project_embedding(long, dim=2)
    assert out == [0.6, 0.8]


def test_embed_texts_projects_long_native_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.admin.model_services import openai_compat
    from backend.admin.model_services.records import ModelServiceRecord, PurposeState
    from backend.admin.model_services.store import get_model_service_store
    from backend.core.time import utc_now
    from backend.metadata.catalog import embedding as embedding_mod

    now = utc_now()
    store = get_model_service_store()
    store.save(
        ModelServiceRecord(
            id="msvc_catalog",
            purpose="embedding",
            protocol="openai_compat",
            display_name="test",
            url="http://embed.test/v1/embeddings",
            model="m",
            timeout_sec=45,
            secret="sk-test-credential",
            created_at=now,
            updated_at=now,
        )
    )
    store.save_purpose(
        PurposeState(
            purpose="embedding",
            in_use_id="msvc_catalog",
            closed=False,
            ready=False,
            generation=1,
        )
    )
    captured: dict[str, object] = {}

    class _Resp:
        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def read(self) -> bytes:
            native = [3.0, 4.0] + [0.0] * 1022 + [9.0]
            return json.dumps({"data": [{"index": 0, "embedding": native}]}).encode(
                "utf-8"
            )

    def _urlopen(req: object, timeout: int = 0) -> _Resp:
        captured["timeout"] = timeout
        captured["payload"] = json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
        captured["authorization"] = req.get_header("Authorization")  # type: ignore[attr-defined]
        return _Resp()

    def _catalog_post(**_kw: object) -> list[list[float]]:
        raise AssertionError("catalog called post_openai_embeddings")

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _urlopen)
    monkeypatch.setattr(
        embedding_mod, "post_openai_embeddings", _catalog_post, raising=False
    )
    embedding_mod.set_embed_fn_for_tests(None)
    assert embedding_mod.embed_texts(["q"]) == [[0.6, 0.8] + [0.0] * 1022]
    assert captured["timeout"] == 45
    assert captured["payload"] == {"model": "m", "input": ["q"]}
    assert captured["authorization"] == "Bearer sk-test-credential"
    assert "sk-test-credential" not in repr(embedding_mod.embed_texts(["q"]))

    def _refuse(_req: object, timeout: int = 0) -> _Resp:
        raise AssertionError("override opened a connection")

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _refuse)
    embedding_mod.set_embed_fn_for_tests(lambda _texts: [[0.1, 0.2]])
    try:
        assert embedding_mod.embed_texts(["q"]) == [[0.1, 0.2]]
    finally:
        embedding_mod.set_embed_fn_for_tests(None)


def test_post_openai_embeddings_posts_model_and_input_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.admin.model_services import openai_compat

    captured: dict[str, object] = {}

    class _Resp:
        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"data":[{"index":0,"embedding":[0.1,0.2]}]}'

    def _urlopen(req: object, timeout: int = 0) -> _Resp:
        captured["payload"] = json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
        return _Resp()

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _urlopen)
    vectors = openai_compat.post_openai_embeddings(
        url="http://embed.test/v1/embeddings",
        model="m",
        api_key=None,
        texts=["q"],
    )
    assert vectors == [[0.1, 0.2]]
    assert captured["payload"] == {"model": "m", "input": ["q"]}


def test_post_openai_embeddings_timeout_is_not_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error

    from backend.admin.model_services import openai_compat
    from backend.admin.model_services.errors import (
        ModelServiceTestFailed,
        ModelServiceTimeout,
        ModelServiceUnavailable,
    )

    def _urlopen(_req: object, timeout: int = 0) -> object:
        raise TimeoutError("timed out")

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _urlopen)
    with pytest.raises(ModelServiceTimeout) as exc_info:
        openai_compat.post_openai_embeddings(
            url="http://embed.test/v1/embeddings",
            model="m",
            api_key=None,
            texts=["q"],
        )
    message = str(exc_info.value)
    assert "Cannot reach" not in message
    assert "30s" in message
    assert "http://embed.test/v1/embeddings" in message
    assert exc_info.value.code == "MODEL_SERVICE_UNAVAILABLE"
    assert exc_info.value.http_status == 503

    def _refuse(_req: object, timeout: int = 0) -> object:
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _refuse)
    with pytest.raises(ModelServiceUnavailable) as refused:
        openai_compat.post_openai_embeddings(
            url="http://embed.test/v1/embeddings",
            model="m",
            api_key=None,
            texts=["q"],
        )
    assert not isinstance(refused.value, ModelServiceTimeout)
    assert str(refused.value) == (
        "Cannot reach embeddings URL http://embed.test/v1/embeddings"
    )

    def _connect_timeout(_req: object, timeout: int = 0) -> object:
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _connect_timeout)
    with pytest.raises(ModelServiceTimeout) as connect_timeout:
        openai_compat.post_openai_embeddings(
            url="http://embed.test/v1/embeddings",
            model="m",
            api_key=None,
            texts=["q"],
        )
    connect_message = str(connect_timeout.value)
    assert "Cannot reach" not in connect_message
    assert "30s" in connect_message
    assert "http://embed.test/v1/embeddings" in connect_message

    class _Body:
        def __enter__(self) -> "_Body":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b"not-json"

    monkeypatch.setattr(
        openai_compat.urllib.request, "urlopen", lambda *_a, **_k: _Body()
    )
    with pytest.raises(ModelServiceTestFailed) as bad_body:
        openai_compat.post_openai_embeddings(
            url="http://embed.test/v1/embeddings",
            model="m",
            api_key=None,
            texts=["q"],
        )
    assert "Cannot reach" not in str(bad_body.value)


def _seed_admin() -> None:
    from backend.admin.roles import seed_roles
    from backend.admin.role_store import get_role_store
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store

    roles = get_role_store()
    seed_roles(roles)
    super_admin = roles.get_by_key("super_admin")
    assert super_admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(super_admin.id,),
        status="active",
    )


def _login_admin(client: TestClient) -> None:
    login = client.post("/auth/login", json={"account": "admin", "password": "secret"})
    assert login.status_code == 200


def test_vector_search_uses_admission_and_leaves_short_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.metadata.catalog.embedding import set_embed_fn_for_tests

    monkeypatch.setenv("REFRAQ_ADMISSION_SLOTS", "1")
    monkeypatch.setenv("REFRAQ_ADMISSION_ACTOR_SHARE", "1")
    reset_runtime_capacity()
    reset_peek_bulkhead()
    set_embed_fn_for_tests(lambda _texts: [[0.1, 0.2]])
    _seed_admin()
    hold = threading.Event()

    def _block() -> str:
        hold.wait(timeout=2)
        return "held"

    with TestClient(app) as client:
        _login_admin(client)
        future = get_peek_bulkhead().submit_nowait("other-user", _block)
        search = client.get("/catalog/objects/search", params={"q": "orders"})
        assert search.status_code == 503, search.text
        assert search.json()["code"] == "ADMISSION_CAPACITY_EXCEEDED"
        me = client.get("/auth/me")
        assert me.status_code == 200
        hold.set()
        assert future.result(timeout=2) == "held"
    set_embed_fn_for_tests(None)
    reset_peek_bulkhead()
    reset_runtime_capacity()


def test_lexical_search_and_guest_share_do_not_block_each_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.admission import GUEST_ACTOR
    from backend.metadata.catalog.embedding import set_embed_fn_for_tests

    monkeypatch.setenv("REFRAQ_ADMISSION_SLOTS", "1")
    monkeypatch.setenv("REFRAQ_ADMISSION_ACTOR_SHARE", "1")
    reset_runtime_capacity()
    reset_peek_bulkhead()
    set_embed_fn_for_tests(None)
    _seed_admin()
    hold = threading.Event()

    def _block() -> str:
        hold.wait(timeout=2)
        return "held"

    with TestClient(app) as client:
        _login_admin(client)
        future = get_peek_bulkhead().submit_nowait(GUEST_ACTOR, _block)
        search = client.get("/catalog/objects/search", params={"q": "orders"})
        assert search.status_code == 200, search.text
        me = client.get("/auth/me")
        assert me.status_code == 200
        hold.set()
        assert future.result(timeout=2) == "held"
    reset_peek_bulkhead()
    reset_runtime_capacity()
