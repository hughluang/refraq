"""run_sql refusals, and execution against a fake reader connection."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.pop("ENTITY_DATABASE_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.role_store import get_role_store, reset_role_store  # noqa: E402
from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store, reset_user_store  # noqa: E402
from backend.core.bulkhead import reset_peek_bulkhead  # noqa: E402
from backend.core.config import reset_settings_cache  # noqa: E402
from backend.core.runtime import reset_runtime_capacity  # noqa: E402
from backend.core.time import format_instant, utc_now  # noqa: E402
from backend.entity.access.compiler import compile_policy  # noqa: E402
from backend.entity.access.plan import load_head, load_policy  # noqa: E402
from backend.entity.access.records import GrantRecord, ProfileRecord  # noqa: E402
from backend.entity.access.store import (  # noqa: E402
    get_access_store,
    reset_access_store,
)
from backend.entity.access.views import persist_ready  # noqa: E402
from backend.entity.ids import new_access_grant_id, new_access_profile_id  # noqa: E402
from backend.admin.principal import mcp_authorization  # noqa: E402
from backend.entity.mcp.server import mcp  # noqa: E402
from backend.entity.store import reset_entity_store  # noqa: E402
from backend.main import app  # noqa: E402
from backend.worker.app import celery_app  # noqa: E402

celery_app.conf.task_always_eager = True
celery_app.conf.task_eager_propagates = True

PASSWORD = "secret"
SKU = {
    "name": "sku",
    "type": "string",
    "required": True,
    "unique": True,
    "indexed": False,
    "description": "SKU code",
    "config": {"max_length": 32},
}


def _call(secret: str, **arguments: Any) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        with mcp_authorization(f"Bearer {secret}"):
            result = await mcp.call_tool("run_sql", arguments)
        return json.loads(result.content[0].text)

    return asyncio.run(_run())


def _not_found(table_name: str) -> dict[str, Any]:
    return {
        "error": {
            "code": "ENTITY_NOT_FOUND",
            "message": (
                f"Business Entity with table_name '{table_name}' was not found"
            ),
        }
    }


def _assert_no_logs(*entity_ids: str) -> None:
    store = get_access_store()
    for entity_id in entity_ids:
        assert store.logs_for_entity(entity_id) == []


@pytest.fixture()
def world() -> dict[str, Any]:
    reset_settings_cache()
    reset_user_store()
    reset_role_store()
    reset_entity_store()
    reset_access_store()
    roles = get_role_store()
    seed_roles(roles)
    admin_role = roles.get_by_key("super_admin")
    assert admin_role is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password(PASSWORD),
        role_ids=(admin_role.id,),
        status="active",
    )
    reader_role = create_role(
        roles,
        key="sql_reader",
        name="SQL reader",
        permissions=["console:access", "tokens:write", "entity:data_read"],
    )
    noread_role = create_role(
        roles,
        key="sql_noread",
        name="No data read",
        permissions=["console:access", "tokens:write", "entity:write"],
    )
    reader = get_user_store().create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password(PASSWORD),
        role_ids=(reader_role.id,),
        status="active",
    )
    get_user_store().create_user(
        account="noread",
        display_name="No read",
        password_hash=hash_password(PASSWORD),
        role_ids=(noread_role.id,),
        status="active",
    )
    with TestClient(app) as client:
        login = client.post(
            "/auth/login", json={"account": "admin", "password": PASSWORD}
        )
        assert login.status_code == 200, login.text
        ids: dict[str, str] = {}
        attributes: dict[str, str] = {}
        for table_name in ("sql_alpha", "sql_hidden"):
            created = client.post(
                "/entities",
                json={
                    "table_name": table_name,
                    "name": table_name,
                    "description": table_name,
                    "attributes": [SKU],
                },
            )
            assert created.status_code == 201, created.text
            entity = created.json()["entity"]
            version_id = entity["current_version"]["id"]
            published = client.post(
                f"/entities/{entity['id']}/versions/{version_id}/publish"
            )
            assert published.status_code == 201, published.text
            detail = client.get(f"/entities/{entity['id']}/versions/{version_id}")
            assert detail.status_code == 200, detail.text
            attributes[table_name] = detail.json()["version"]["attributes"][0][
                "attribute_id"
            ]
            ids[table_name] = entity["id"]
        now = utc_now()
        profile_id = new_access_profile_id()
        get_access_store().insert_profile(
            ProfileRecord(
                id=profile_id,
                entity_id=ids["sql_alpha"],
                key="clear",
                name="clear",
                description=None,
                columns=[{"attribute_id": attributes["sql_alpha"], "level": "clear"}],
                created_at=now,
                updated_at=now,
            )
        )
        get_access_store().insert_grant(
            GrantRecord(
                id=new_access_grant_id(),
                entity_id=ids["sql_alpha"],
                subject_type="user",
                subject_id=reader.id,
                profile_id=profile_id,
                row_rule=None,
                actions=["read"],
                status="active",
                valid_until=None,
                created_at=now,
                updated_at=now,
            )
        )
        head = load_head(ids["sql_alpha"])
        revision = get_access_store().revision(ids["sql_alpha"])
        persist_ready(head, compile_policy(load_policy(head, revision)), revision)

        def _pat(account: str) -> str:
            signed = client.post(
                "/auth/login", json={"account": account, "password": PASSWORD}
            )
            assert signed.status_code == 200, signed.text
            expires = format_instant(utc_now() + timedelta(days=7))
            created_token = client.post(
                "/tokens",
                json={"name": f"{account}-pat", "expires_at": expires},
            )
            assert created_token.status_code == 201, created_token.text
            return created_token.json()["secret"]

        secrets = {"reader": _pat("reader"), "noread": _pat("noread")}
    return {"ids": ids, "secrets": secrets}


def test_gate_rejection_writes_no_access_log(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _opened() -> None:
        raise AssertionError("entity pool opened")

    monkeypatch.setattr("backend.entity.mcp.sql.get_entity_reader_engine", _opened)
    monkeypatch.setattr("backend.entity.access.enforce._signing_ring", _opened)
    monkeypatch.setattr("backend.entity.entity_db.get_entity_engine", _opened)
    secret = world["secrets"]["reader"]
    alpha = world["ids"]["sql_alpha"]
    hidden = world["ids"]["sql_hidden"]
    cases = {
        "DELETE FROM sql_alpha": {
            "code": "ENTITY_SQL_INVALID",
            "message": "DELETE is not allowed",
        },
        "SELECT pg_get_viewdef('v')": {
            "code": "ENTITY_SQL_INVALID",
            "message": "Function pg_get_viewdef is not allowed",
        },
        "SELECT * FROM pg_catalog.pg_class": {
            "code": "ENTITY_SQL_INVALID",
            "message": "Schema-qualified relation pg_catalog.pg_class is not allowed",
        },
        "SELECT * FROM entity_data.sql_alpha": {
            "code": "ENTITY_SQL_INVALID",
            "message": "Schema-qualified relation entity_data.sql_alpha is not allowed",
        },
    }
    for sql, error in cases.items():
        assert _call(secret, sql=sql) == {"error": error}
    assert _call(secret, sql="SELECT sku FROM no_such_entity") == _not_found(
        "no_such_entity"
    )
    assert _call(secret, sql="SELECT sku FROM sql_hidden") == _not_found("sql_hidden")
    _assert_no_logs(alpha, hidden)


def test_zero_admission_slots_return_the_tool_error(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REFRAQ_ADMISSION_SLOTS", "0")
    reset_runtime_capacity()
    reset_peek_bulkhead()
    try:
        refused = _call(world["secrets"]["reader"], sql="SELECT 1")
        assert refused == {
            "error": {
                "code": "ADMISSION_CAPACITY_EXCEEDED",
                "message": "Platform admission is at capacity",
            }
        }
        _assert_no_logs(world["ids"]["sql_alpha"], world["ids"]["sql_hidden"])
    finally:
        monkeypatch.delenv("REFRAQ_ADMISSION_SLOTS", raising=False)
        reset_runtime_capacity()
        reset_peek_bulkhead()


class _Column:
    def __init__(
        self, name: str, type_code: int, typname: str | None = None
    ) -> None:
        self.name = name
        self.type_code = type_code
        self.typname = typname


class _Reader:
    """Fake reader connection. ``query_error`` is an exception class or ``fn(sql)``."""

    def __init__(
        self,
        *,
        columns: list[_Column] | None = None,
        rows: list[tuple[object, ...]] | None = None,
        type_rows: Any = None,
        query_error: Any = None,
        rollback_error: BaseException | None = None,
    ) -> None:
        self.columns = columns if columns is not None else [_Column("sku", 25, "text")]
        self.rows = [("A-1",)] if rows is None else rows
        self.type_rows = [] if type_rows is None else type_rows
        self.query_error = query_error
        self.rollback_error = rollback_error
        self.statements: list[tuple[str, object, dict[str, Any]]] = []
        self.calls: list[tuple[str, object]] = []
        self.rollbacks = 0
        self.connection = SimpleNamespace(driver_connection=self)

    def begin(self) -> _Reader:
        return self

    def rollback(self) -> None:
        self.rollbacks += 1
        if self.rollback_error is not None:
            raise self.rollback_error

    def exec_driver_sql(self, sql: str, params: object = None) -> None:
        self.calls.append((sql, params))

    def close(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def cursor(self) -> _ReaderCursor:
        return _ReaderCursor(self)


class _ReaderCursor:
    def __init__(self, reader: _Reader) -> None:
        self.reader = reader
        self.description = reader.columns

    def __enter__(self) -> _ReaderCursor:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def execute(self, sql: str, params: object = None, **kwargs: object) -> None:
        self.reader.statements.append((sql, params, kwargs))
        if "pg_catalog.pg_type" in sql:
            return
        error = self.reader.query_error
        if error is None:
            return
        if isinstance(error, type):
            raise error()
        error(sql)

    def fetchall(self) -> list[tuple[object, ...]]:
        last = self.reader.statements[-1][0] if self.reader.statements else ""
        if "pg_catalog.pg_type" in last:
            rows = self.reader.type_rows
            if callable(rows):
                return rows(self.reader)
            return rows
        return self.reader.rows


def _stub_reader(
    monkeypatch: pytest.MonkeyPatch, reader: _Reader, *, token: str = "signed-token"
) -> None:
    monkeypatch.setattr(
        "backend.entity.mcp.sql.sign_read_contexts",
        lambda *args, **kwargs: token,
    )
    monkeypatch.setattr(
        "backend.entity.mcp.sql.get_entity_reader_engine",
        lambda: SimpleNamespace(connect=lambda: reader),
    )


def _reader_user() -> Any:
    user = get_user_store().get_by_account("reader")
    assert user is not None
    return user


def _run(
    world: dict[str, Any],
    *,
    sql: str = "SELECT sku FROM sql_alpha",
    max_rows: int | None = 10,
    pat_id: str | None = "pat_1",
    request_id: str | None = "req_1",
) -> dict[str, Any]:
    from backend.entity.mcp.sql import run_entity_sql

    return run_entity_sql(
        sql,
        _reader_user(),
        pat_id=pat_id,
        request_id=request_id,
        max_rows=max_rows,
    )


def _physical_name(world: dict[str, Any]) -> str:
    from backend.entity.store import get_entity_store
    from backend.entity.table_name import physical_table_name

    version = get_entity_store().current_version(world["ids"]["sql_alpha"])
    assert version is not None
    name = physical_table_name(version, "sql_alpha")
    assert isinstance(name, str) and name and name != "sql_alpha"
    return name


def _view_names(world: dict[str, Any]) -> list[str]:
    names = [
        item.view_name
        for item in get_access_store().bindings(world["ids"]["sql_alpha"])
        if item.view_name
    ]
    assert names
    return names


def test_statement_timeout_stays_entity_sql_timeout(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.entity.errors import EntitySqlTimeout

    seen: list[str] = []
    monkeypatch.setattr(
        "backend.core.db.record_reject", lambda code: seen.append(code)
    )

    class _Cancel(Exception):
        sqlstate = "57014"

    class _Wrapped(Exception):
        def __init__(self) -> None:
            self.orig = _Cancel()

    for error in (_Cancel, _Wrapped):
        reader = _Reader(query_error=error)
        _stub_reader(monkeypatch, reader)
        with pytest.raises(EntitySqlTimeout):
            _run(world)
    assert seen == []


def test_database_error_hides_bound_sql_and_relation_names(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from backend.entity.errors import EntitySqlFailed

    submitted = "SELECT sku FROM sql_alpha"
    physical = _physical_name(world)

    class _Bad(Exception):
        sqlstate = "22P02"

        def __init__(self, executed: str) -> None:
            super().__init__(executed)
            self.diag = SimpleNamespace(
                message_primary=f"{executed}; see {physical}"
            )

    def _fail(sql: str) -> None:
        raise _Bad(sql)

    reader = _Reader(query_error=_fail)
    _stub_reader(monkeypatch, reader, token="tok")
    with pytest.raises(EntitySqlFailed) as raised:
        _run(world, sql=submitted, max_rows=None)
    message = raised.value.message
    executed = reader.statements[0][0]
    logs = get_access_store().logs_for_entity(world["ids"]["sql_alpha"])
    assert len(logs) == 1
    view_name = logs[0].view_name
    assert isinstance(view_name, str) and view_name in _view_names(world)
    assert view_name in executed
    assert physical not in executed
    assert "entity_data" not in executed
    assert physical not in message
    assert view_name not in message
    assert executed not in message
    assert "entity_access" not in message
    assert "entity_exposure" not in message
    assert "entity_data" not in message
    assert message.endswith("(SQLSTATE 22P02)")
    assert "sql_alpha" in message
    assert logs[0].outcome_code == "ENTITY_SQL_FAILED"
    assert logs[0].row_count is None
    assert logs[0].sql_sha256 == hashlib.sha256(submitted.encode()).hexdigest()
    assert logs[0].statement_summary == submitted
    assert logs[0].pat_id == "pat_1"
    assert logs[0].request_id == "req_1"


def test_pool_timeout_writes_no_sql_log(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    from backend.core.errors import PlatformCapacityExceeded

    monkeypatch.setattr(
        "backend.entity.mcp.sql.sign_read_contexts",
        lambda *args, **kwargs: "tok",
    )

    class _Engine:
        def connect(self) -> None:
            raise PoolTimeoutError("pool")

    monkeypatch.setattr(
        "backend.entity.mcp.sql.get_entity_reader_engine", lambda: _Engine()
    )
    with pytest.raises(PlatformCapacityExceeded):
        _run(world, max_rows=None)
    assert get_access_store().logs_for_entity(world["ids"]["sql_alpha"]) == []


def test_read_only_execution_rolls_back_and_hides_bound_sql(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    class _SqlFailure(Exception):
        pass

    class _RollbackFailure(Exception):
        pass

    views = _view_names(world)
    physical = _physical_name(world)

    def _type_rows(reader: _Reader) -> list[tuple[object, ...]]:
        bounded = reader.statements[0][0]
        view = next(name for name in views if name in bounded)
        return [(12345, f"_{view}")]

    reader = _Reader(
        columns=[_Column("sku", 12345)],
        rows=[("east",)],
        type_rows=_type_rows,
    )
    _stub_reader(monkeypatch, reader)
    result = _run(world)
    rendered = json.dumps(result)
    bounded_sql, bounded_params, bounded_kwargs = reader.statements[0]
    assert reader.rollbacks == 1
    assert ("SET TRANSACTION READ ONLY", None) in reader.calls
    assert ("SELECT set_config('app.ctx', %s, true)", ("signed-token",)) in reader.calls
    assert ("SET LOCAL statement_timeout = 30000", None) in reader.calls
    assert bounded_params is None
    assert bounded_kwargs == {"binary": True}
    assert bounded_sql.startswith("SELECT * FROM (")
    assert bounded_sql.endswith(" AS _q LIMIT 11")
    assert reader.statements[1][0].startswith(
        "SELECT oid, typname FROM pg_catalog.pg_type"
    )
    view_name = next(name for name in views if name in bounded_sql)
    assert physical not in bounded_sql
    assert "entity_data" not in bounded_sql
    assert "sql" not in result
    assert result["entities"] == ["sql_alpha"]
    assert "partial_columns" not in result
    assert result["columns"] == [{"name": "sku", "type": "_sql_alpha"}]
    assert bounded_sql not in rendered
    assert view_name not in rendered
    assert physical not in rendered
    assert "signed-token" not in rendered

    failed = _Reader(query_error=_SqlFailure)
    _stub_reader(monkeypatch, failed)
    with pytest.raises(_SqlFailure):
        _run(world)
    assert failed.rollbacks == 1

    swallowed = _Reader(query_error=_SqlFailure, rollback_error=_RollbackFailure())
    _stub_reader(monkeypatch, swallowed)
    with pytest.raises(_SqlFailure):
        _run(world)
    assert swallowed.rollbacks == 1


def test_run_entity_sql_wraps_the_bound_statement(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = _Reader(columns=[_Column("sku", 25, "text")], rows=[("row",)])
    _stub_reader(monkeypatch, reader)
    result = _run(world)
    sql, params, kwargs = reader.statements[0]
    assert len(reader.statements) == 1
    assert params is None
    assert kwargs == {"binary": True}
    assert sql.startswith("SELECT * FROM (")
    assert sql.endswith(" AS _q LIMIT 11")
    view_name = next(name for name in _view_names(world) if name in sql)
    assert _physical_name(world) not in sql
    assert "entity_data" not in sql
    assert "open_entity_sql" not in sql
    assert view_name not in json.dumps(result)
    assert result["columns"] == [{"name": "sku", "type": "text"}]
    assert result["rows"] == [["row"]]


def test_run_entity_sql_reads_column_types(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = _Reader(
        columns=[_Column("row_id", 20), _Column("?column?", 23)],
        rows=[(1, 1), (2, 1)],
        type_rows=[(20, "int8"), (23, "int4")],
    )
    _stub_reader(monkeypatch, reader)
    result = _run(world, sql="SELECT sku, 1 FROM sql_alpha")
    pg_type_queries = [
        sql for sql, _params, _kwargs in reader.statements if "pg_catalog.pg_type" in sql
    ]
    assert len(pg_type_queries) == 1
    bounded = [item for item in reader.statements if " AS _q " in item[0]]
    assert len(bounded) == 1
    bounded_sql, bounded_params, bounded_kwargs = bounded[0]
    assert bounded_sql.startswith("SELECT * FROM (")
    assert bounded_sql.endswith(" AS _q LIMIT 11")
    assert bounded_params is None
    assert bounded_kwargs == {"binary": True}
    assert "open_entity_sql" not in bounded_sql
    view_name = next(name for name in _view_names(world) if name in bounded_sql)
    assert _physical_name(world) not in bounded_sql
    assert "entity_data" not in bounded_sql
    assert view_name not in json.dumps(result)
    assert result["columns"] == [
        {"name": "row_id", "type": "int8"},
        {"name": "?column?", "type": "int4"},
    ]
    assert result["rows"] == [[1, 1], [2, 1]]
    assert result["row_count"] == 2
    assert result["truncated"] is False


def test_missing_data_read_is_forbidden(world: dict[str, Any]) -> None:
    refused = _call(world["secrets"]["noread"], sql="SELECT sku FROM sql_alpha")
    assert refused == {
        "error": {
            "code": "AUTH_FORBIDDEN",
            "message": "Missing permission entity:data_read",
        }
    }
    _assert_no_logs(world["ids"]["sql_alpha"])


def test_bool_max_rows_is_rejected_before_execution(world: dict[str, Any]) -> None:
    refused = _call(
        world["secrets"]["reader"],
        sql="SELECT sku FROM sql_alpha",
        max_rows=True,
    )
    assert refused == {
        "error": {
            "code": "REQUEST_INVALID",
            "message": "max_rows must be an integer >= 1",
        }
    }
    _assert_no_logs(world["ids"]["sql_alpha"])
