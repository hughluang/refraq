"""Capture Precheck observations, login selection, and the HTTP seam."""

from __future__ import annotations

import time
from contextlib import contextmanager

import pytest

from backend.metadata.capture.precheck import (
    inspect_capture,
    mssql_edition_result,
    resolve_capture_login,
    run_capture_precheck,
)
from backend.metadata.connectors.base import ConnectorError
from backend.tests.test_sources_jobs import _access, _make_source, client


class Result:
    def __init__(self, records):
        self.records = records

    def scalar(self):
        if not self.records:
            return None
        first = self.records[0]
        if isinstance(first, dict):
            return next(iter(first.values()))
        return first[0] if isinstance(first, tuple) else first

    def scalars(self):
        return self

    def mappings(self):
        return self

    def all(self):
        if not self.records:
            return []
        first = self.records[0]
        if isinstance(first, dict):
            return list(self.records)
        if isinstance(first, tuple) and len(first) == 1:
            return [row[0] for row in self.records]
        return list(self.records)

    def fetchmany(self, count):
        return self.all()[:count]

    def fetchone(self):
        return None if not self.records else self.records[0]

    def fetchall(self):
        return list(self.records)


class Conn:
    def __init__(self, answers, default=None, sleep_on=None):
        self.answers = answers
        self.default = default
        self.sleep_on = sleep_on

    def execute(self, statement, params=None):
        sql = str(statement)
        if self.sleep_on and self.sleep_on in sql:
            time.sleep(1.5)
        for needle, payload in self.answers:
            if needle in sql:
                if callable(payload):
                    payload = payload(params)
                if isinstance(payload, BaseException):
                    raise payload
                return Result(payload)
        if isinstance(self.default, BaseException):
            raise self.default
        if self.default is not None:
            return Result(self.default)
        raise AssertionError(sql)

    class dialect:
        class identifier_preparer:
            @staticmethod
            def quote_identifier(name):
                return f"`{name}`"


def _by_key(stages):
    return {item["key"]: item for stage in stages for item in stage["items"]}


def _assert_no_unknown(stages):
    for stage in stages:
        assert stage["status"] != "unknown"
        for entry in stage["items"]:
            assert entry["result"] != "unknown", entry["key"]
        for row in (stage.get("tables") or {"items": []})["items"]:
            assert row["result"] != "unknown", row["name"]


def _stage(stages, key):
    return next(stage for stage in stages if stage["key"] == key)


def _tables(stages):
    return _stage(stages, "tables")["tables"]


def test_mssql_edition_recognizes_cdc_editions():
    assert mssql_edition_result("Express Edition") == "fail"
    assert mssql_edition_result("Express Edition with Advanced Services") == "fail"
    assert mssql_edition_result("Web Edition") == "fail"
    assert mssql_edition_result("Standard Edition (64-bit)") == "pass"
    assert mssql_edition_result("Developer Edition") == "pass"
    assert mssql_edition_result("Enterprise Evaluation Edition") == "pass"
    assert mssql_edition_result("Business Intelligence Edition") == "pass"
    assert mssql_edition_result(None) == "fail"
    assert mssql_edition_result("Something Else") == "fail"


def test_mssql_precheck_reports_pass_and_fail():
    passing = Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Standard Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("dm_server_services", [("Running",)]),
        ("cdc_jobs", [(4320,)]),
        ("VIEW SERVER STATE", [(1,)]),
        ("INFORMATION_SCHEMA.TABLES", [("orders",)]),
        ("source_object_id", [("dbo_orders",)]),
        ("FROM sys.columns", [("id",), ("body",)]),
        ("captured_columns", [("id",), ("body",)]),
        ("HAS_PERMS_BY_NAME", [(1,)]),
    ])
    stages = inspect_capture("mssql", passing, {"schema": "dbo"}, "stored")
    found = _by_key(stages)
    assert [stage["key"] for stage in stages] == [
        "connectivity", "changelog", "privileges", "tables",
    ]
    assert _stage(stages, "connectivity")["status"] == "pass"
    assert found["catalog_scope"]["observed"] == "dbo"
    assert found["engine_version"]["result"] == "not_applicable"
    assert found["engine_version"]["observed"] == "16.0.1000.6"
    assert found["edition"]["result"] == "pass"
    assert found["cdc_enabled"]["result"] == "pass"
    assert found["agent_running"]["result"] == "pass"
    assert found["retention"]["result"] == "not_applicable"
    assert found["retention"]["observed"] == "4320"
    assert found["view_server_state"]["note"] is None
    assert _tables(stages)["items"] == [{
        "name": "dbo.orders", "result": "pass", "cause": None, "observed": "instances=1",
        "note": None, "blocked_by": None,
    }]

    failing = Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Express Edition",)]),
        ("is_cdc_enabled", [(0,)]),
        ("dm_server_services", [("Stopped",)]),
        ("cdc_jobs", []),
        ("VIEW SERVER STATE", [(0,)]),
        ("INFORMATION_SCHEMA.TABLES", [("orders",)]),
        ("source_object_id", []),
        ("FROM sys.columns", [("id",)]),
        ("HAS_PERMS_BY_NAME", [(0,)]),
    ])
    stages = inspect_capture("mssql", failing, {"schema": "dbo"}, "access")
    found = _by_key(stages)
    assert found["edition"]["result"] == "fail"
    assert found["cdc_enabled"]["result"] == "blocked"
    assert found["cdc_enabled"]["blocked_by"] == "edition"
    assert found["agent_running"]["result"] == "blocked"
    assert found["agent_running"]["blocked_by"] == "edition"
    assert found["cdc_jobs_readable"]["result"] == "blocked"
    assert found["cdc_jobs_readable"]["blocked_by"] == "edition"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "edition"
    assert found["view_server_state"]["note"] == "access_credential"
    assert _stage(stages, "tables")["status"] == "blocked"
    assert _stage(stages, "tables")["blocked_by"] == "edition"
    assert found["table_list"]["result"] == "blocked"
    assert _tables(stages)["items"] == []

    denied = Conn([], default=RuntimeError("denied"))
    stages = inspect_capture("mssql", denied, {"schema": "dbo"}, "stored")
    found = _by_key(stages)
    assert found["endpoint_connection"]["result"] == "pass"
    assert found["catalog_scope"]["result"] == "fail"
    assert found["catalog_scope"]["action"] == "catalog_unreadable"
    assert found["cdc_jobs_readable"]["result"] == "blocked"
    assert found["cdc_jobs_readable"]["blocked_by"] == "edition"
    assert found["edition"]["result"] == "fail"
    assert found["edition"]["action"] == "edition_unsupported"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "edition"
    assert found["table_list"]["result"] == "blocked"
    assert found["table_list"]["blocked_by"] == "catalog_scope"
    assert _tables(stages)["items"] == []
    _assert_no_unknown(stages)


def test_mssql_cdc_off_blocks_shape_but_reports_select():
    def select(params):
        if (params or {}).get("table") == "dbo.secret":
            return [(0,)]
        return [(1,)]

    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Standard Edition",)]),
        ("is_cdc_enabled", [(0,)]),
        ("dm_server_services", [("Running",)]),
        ("cdc_jobs", []),
        ("VIEW SERVER STATE", [(1,)]),
        ("INFORMATION_SCHEMA.TABLES", [("orders",), ("secret",)]),
        ("HAS_PERMS_BY_NAME", select),
    ]), {"schema": "dbo"}, "access")
    found = _by_key(stages)
    assert found["cdc_enabled"]["result"] == "fail"
    assert found["cdc_jobs_readable"]["result"] == "blocked"
    assert found["cdc_jobs_readable"]["blocked_by"] == "cdc_enabled"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "cdc_enabled"
    assert _stage(stages, "tables")["status"] == "fail"
    secret, orders = _tables(stages)["items"]
    assert secret["name"] == "dbo.secret"
    assert secret["result"] == "fail"
    assert secret["cause"] == "permission"
    assert secret["note"] == "access_credential"
    assert orders["name"] == "dbo.orders"
    assert orders["result"] == "blocked"
    assert orders["blocked_by"] == "cdc_enabled"
    assert orders["note"] == "access_credential"


def test_mssql_agent_query_matches_executable_not_english_service_name():
    from backend.metadata.capture.observations import MSSQL_AGENT_SQL

    assert "SQLAGENT" in MSSQL_AGENT_SQL
    assert "SQL Server Agent%" not in MSSQL_AGENT_SQL


def test_mssql_missing_agent_row_asks_to_start_agent():
    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("15.0.2000.5",)]),
        ("Edition", [("Enterprise Edition (64-bit)",)]),
        ("is_cdc_enabled", [(1,)]),
        ("dm_server_services", []),
        ("cdc_jobs", [(4320,)]),
        ("VIEW SERVER STATE", [(1,)]),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]), {"schema": "dbo"}, "stored")
    found = _by_key(stages)
    assert found["view_server_state"]["result"] == "pass"
    assert found["agent_running"]["result"] == "fail"
    assert found["agent_running"]["action"] == "start_sql_agent"
    assert found["agent_running"]["expected"] == "Running"
    assert found["agent_running"]["observed"] == "missing"


def test_mssql_missing_view_server_state_blocks_an_unread_agent():
    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Standard Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("dm_server_services", RuntimeError("denied")),
        ("cdc_jobs", [(4320,)]),
        ("VIEW SERVER STATE", [(0,)]),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]), {"schema": "dbo"}, "stored")
    found = _by_key(stages)
    assert found["view_server_state"]["result"] == "fail"
    assert found["agent_running"]["result"] == "blocked"
    assert found["agent_running"]["blocked_by"] == "view_server_state"
    assert found["retention"]["result"] == "not_applicable"
    assert _stage(stages, "changelog")["status"] == "blocked"
    assert _stage(stages, "changelog")["blocked_by"] == "view_server_state"


def test_postgresql_precheck_reports_pass_and_fail():
    covered = ("orders", "capture_pub", False, ["id", "body"], ["body", "id"], False, True, False, True, True, True, True)
    passing = Conn([
        ("n.nspname", [("public",)]),
        ("current_database", [("app", "logical", 180000, True, False)]),
        ("FROM pg_catalog.pg_publication AS pub", [("capture_pub", False, True, True, True, True)]),
        ("has_table_privilege(relation.oid", [covered]),
    ])
    stages = inspect_capture("postgresql", passing, {"schema": "public"}, "request")
    found = _by_key(stages)
    assert found["wal_level"]["result"] == "pass"
    assert found["replication_role"]["result"] == "pass"
    assert found["engine_version"]["result"] == "not_applicable"
    assert found["engine_version"]["observed"] == "180000"
    assert found["publications"]["result"] == "pass"
    assert _tables(stages)["items"][0]["result"] == "pass"
    assert _tables(stages)["items"][0]["name"] == "public.orders"
    assert _tables(stages)["items"][0]["blocked_by"] is None

    failing = Conn([
        ("n.nspname", [("public",)]),
        ("current_database", [("app", "replica", 180000, True, True)]),
        ("FROM pg_catalog.pg_publication AS pub", []),
        ("has_table_privilege(relation.oid", [("orders", None, None, None, ["id"], False, False, None, None, None, None, None)]),
    ])
    stages = inspect_capture("postgresql", failing, {"schema": "public"}, "stored")
    found = _by_key(stages)
    assert found["wal_level"]["result"] == "fail"
    assert found["replication_role"]["result"] == "fail"
    assert found["replication_role"]["action"] == "reject_superuser"
    assert found["publications"]["result"] == "fail"
    assert found["publications"]["action"] == "create_publication"
    assert _tables(stages)["items"][0]["result"] == "fail"
    assert _tables(stages)["items"][0]["cause"] == "permission"
    assert _tables(stages)["items"][0]["observed"] == "select=0"

    unpublished = Conn([
        ("n.nspname", [("public",)]),
        ("current_database", [("app", "logical", 180000, True, False)]),
        ("FROM pg_catalog.pg_publication AS pub", []),
        ("has_table_privilege(relation.oid", [("orders", None, None, None, ["id"], False, True, None, None, None, None, None)]),
    ])
    stages = inspect_capture("postgresql", unpublished, {"schema": "public"}, "stored")
    assert _tables(stages)["items"][0]["result"] == "blocked"
    assert _tables(stages)["items"][0]["blocked_by"] == "publications"
    assert _tables(stages)["items"][0]["observed"] == "unpublished"

    for_all_tables = Conn([
        ("n.nspname", [("public",)]),
        ("current_database", [("app", "logical", 180000, True, False)]),
        ("FROM pg_catalog.pg_publication AS pub", [("all_pub", True, True, True, True, True)]),
        ("has_table_privilege(relation.oid", [("orders", "all_pub", False, ["id"], ["id"], False, True, True, True, True, True, True)]),
    ])
    stages = inspect_capture("postgresql", for_all_tables, {"schema": "public"}, "stored")
    found = _by_key(stages)
    assert found["publications"]["result"] == "fail"
    assert found["publications"]["action"] == "configure_publication"
    assert found["publications"]["observed"] == "all_pub"
    assert _tables(stages)["items"][0]["result"] == "blocked"
    assert _tables(stages)["items"][0]["blocked_by"] == "publications"
    assert _tables(stages)["items"][0]["observed"] == "unpublished"

    stages = inspect_capture(
        "postgresql", Conn([], default=RuntimeError("denied")), {"schema": "public"}, "stored",
    )
    found = _by_key(stages)
    assert found["endpoint_connection"]["result"] == "pass"
    assert found["wal_level"]["result"] == "fail"
    assert found["wal_level"]["action"] == "catalog_unreadable"
    assert found["table_list"]["result"] == "blocked"
    assert found["table_list"]["blocked_by"] == "catalog_scope"
    assert _tables(stages)["items"] == []
    _assert_no_unknown(stages)


def test_missing_catalog_scope_blocks_publications_and_tables():
    stages = inspect_capture("postgresql", Conn([
        ("n.nspname", []),
        ("current_database", [("app", "logical", 180000, True, False)]),
        ("FROM pg_catalog.pg_publication AS pub", []),
    ]), {"schema": "missing"}, "stored")
    found = _by_key(stages)
    assert found["catalog_scope"]["result"] == "fail"
    assert found["catalog_scope"]["action"] == "scope_missing"
    assert found["catalog_scope"]["observed"] == "missing"
    assert found["wal_level"]["result"] == "pass"
    assert found["publications"]["result"] == "blocked"
    assert found["publications"]["blocked_by"] == "catalog_scope"
    assert found["table_list"]["result"] == "blocked"
    assert found["table_list"]["blocked_by"] == "catalog_scope"
    assert _stage(stages, "tables")["status"] == "blocked"
    assert _stage(stages, "tables")["blocked_by"] == "catalog_scope"
    assert _tables(stages)["items"] == []


def test_mysql_precheck_reports_pass_and_fail():
    variables = [
        {"VARIABLE_NAME": name, "VARIABLE_VALUE": value}
        for name, value in (
            ("version", "8.0.36"), ("log_bin", "ON"), ("binlog_format", "ROW"),
            ("binlog_row_image", "FULL"), ("gtid_mode", "OFF"),
            ("binlog_expire_logs_seconds", "86400"),
        )
    ]
    passing = Conn([
        ("SCHEMATA", [("sales",)]),
        ("global_variables", variables),
        ("USER_PRIVILEGES", [("REPLICATION SLAVE",), ("REPLICATION CLIENT",)]),
        ("TABLE_NAME FROM information_schema.TABLES", [("orders",)]),
        ("SELECT * FROM", []),
    ])
    stages = inspect_capture("mysql", passing, {"database": "sales"}, "stored")
    found = _by_key(stages)
    assert found["binlog_enabled"]["result"] == "pass"
    assert found["row_format"]["result"] == "pass"
    assert found["full_row_image"]["result"] == "pass"
    assert found["lineage_mode"]["result"] == "not_applicable"
    assert found["lineage_mode"]["observed"] == "OFF"
    assert found["retention"]["result"] == "not_applicable"
    assert found["retention"]["observed"] == "86400"
    assert found["privileges"]["result"] == "pass"
    assert found["engine_version"]["result"] == "not_applicable"
    assert _tables(stages)["items"][0] == {
        "name": "sales.orders", "result": "pass", "cause": None, "observed": None,
        "note": None, "blocked_by": None,
    }

    failing = Conn([
        ("SCHEMATA", [("sales",)]),
        ("global_variables", [
            {"VARIABLE_NAME": "log_bin", "VARIABLE_VALUE": "OFF"},
            {"VARIABLE_NAME": "binlog_format", "VARIABLE_VALUE": "ROW"},
        ]),
        ("USER_PRIVILEGES", [("SELECT",)]),
        ("TABLE_NAME FROM information_schema.TABLES", [("orders",)]),
        ("SELECT * FROM", RuntimeError("denied")),
    ])
    stages = inspect_capture("mysql", failing, {"database": "sales"}, "access")
    found = _by_key(stages)
    assert found["binlog_enabled"]["result"] == "fail"
    assert found["row_format"]["result"] == "pass"
    assert found["full_row_image"]["result"] == "blocked"
    assert found["full_row_image"]["blocked_by"] == "binlog_enabled"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "binlog_enabled"
    assert found["lineage_mode"]["result"] == "fail"
    assert found["lineage_mode"]["action"] == "catalog_unreadable"
    assert found["privileges"]["result"] == "fail"
    assert found["privileges"]["note"] == "access_credential"
    assert _tables(stages)["items"][0]["cause"] == "permission"
    assert _tables(stages)["items"][0]["note"] == "access_credential"

    stages = inspect_capture(
        "mysql", Conn([], default=RuntimeError("denied")), {"database": "sales"}, "stored",
    )
    found = _by_key(stages)
    assert found["binlog_enabled"]["result"] == "fail"
    assert found["binlog_enabled"]["action"] == "grant_performance_schema_read"
    assert found["privileges"]["result"] == "fail"
    assert found["privileges"]["action"] == "grant_replication_privileges"
    assert found["row_format"]["result"] == "blocked"
    assert found["row_format"]["blocked_by"] == "binlog_enabled"
    _assert_no_unknown(stages)


def test_oracle_precheck_reports_pass_and_fail():
    passing = Conn([
        ("all_users", [("APP",)]),
        ("version_full", [("19.21.0.0.0",)]),
        ("log_mode", [("ARCHIVELOG",)]),
        ("supplemental_log_data_min", [("YES",)]),
        ("v$archived_log", [(7200,)]),
        ("session_privs", [("CREATE SESSION",), ("LOGMINING",), ("SELECT ANY TRANSACTION",)]),
        ("all_tables", [("ORDERS",)]),
        ("all_log_groups", [(1,)]),
        ("SELECT 1 FROM", []),
    ])
    stages = inspect_capture("oracle", passing, {"owner": "app"}, "stored")
    found = _by_key(stages)
    assert found["catalog_scope"]["observed"] == "APP"
    assert found["archivelog"]["result"] == "pass"
    assert found["supplemental_logging"]["result"] == "pass"
    assert found["retention"]["result"] == "not_applicable"
    assert found["retention"]["observed"] == "7200"
    assert found["privileges"]["result"] == "pass"
    assert found["engine_version"]["result"] == "not_applicable"
    assert _tables(stages)["items"][0]["name"] == "APP.ORDERS"
    assert _tables(stages)["items"][0]["result"] == "pass"

    failing = Conn([
        ("all_users", [("APP",)]),
        ("version_full", [("19.21.0.0.0",)]),
        ("log_mode", [("NOARCHIVELOG",)]),
        ("supplemental_log_data_min", [("NO",)]),
        ("v$archived_log", []),
        ("session_privs", [("CREATE SESSION",)]),
        ("all_tables", [("ORDERS",)]),
        ("SELECT 1 FROM", []),
        ("all_log_groups", [(0,)]),
    ])
    stages = inspect_capture("oracle", failing, {"owner": "APP"}, "access")
    found = _by_key(stages)
    assert found["archivelog"]["result"] == "fail"
    assert found["supplemental_logging"]["result"] == "fail"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "archivelog"
    assert found["privileges"]["result"] == "fail"
    assert found["privileges"]["note"] == "access_credential"
    assert _tables(stages)["items"][0]["cause"] == "schema"
    assert _tables(stages)["items"][0]["observed"] == "supplemental_logging=0"
    assert _tables(stages)["items"][0]["note"] == "access_credential"

    kept = Conn([
        ("all_users", [("APP",)]),
        ("version_full", [("19.21.0.0.0",)]),
        ("log_mode", [("NOARCHIVELOG",)]),
        ("supplemental_log_data_min", [("YES",)]),
        ("v$archived_log", [(7200,)]),
        ("session_privs", [("CREATE SESSION",), ("LOGMINING",), ("SELECT ANY TRANSACTION",)]),
        ("all_tables", []),
    ])
    kept_items = _by_key(inspect_capture("oracle", kept, {"owner": "APP"}, "stored"))
    assert kept_items["archivelog"]["result"] == "fail"
    assert kept_items["retention"]["result"] == "not_applicable"
    assert kept_items["retention"]["observed"] == "7200"

    denied = Conn([
        ("all_users", [("APP",)]),
        ("version_full", [("19.21.0.0.0",)]),
        ("log_mode", [("ARCHIVELOG",)]),
        ("supplemental_log_data_min", [("YES",)]),
        ("v$archived_log", [(10,)]),
        ("session_privs", [("CREATE SESSION",), ("LOGMINING",), ("SELECT ANY TRANSACTION",)]),
        ("all_tables", [("ORDERS",)]),
        ("SELECT 1 FROM", RuntimeError("denied")),
    ])
    denied_tables = _tables(inspect_capture("oracle", denied, {"owner": "APP"}, "stored"))
    assert denied_tables["items"][0]["result"] == "fail"
    assert denied_tables["items"][0]["cause"] == "permission"

    stages = inspect_capture(
        "oracle", Conn([], default=RuntimeError("denied")), {"owner": "APP"}, "stored",
    )
    found = _by_key(stages)
    assert found["archivelog"]["result"] == "fail"
    assert found["archivelog"]["action"] == "grant_select_catalog_role"
    assert found["privileges"]["result"] == "fail"
    assert found["privileges"]["action"] == "grant_mining"
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "archivelog"
    _assert_no_unknown(stages)


def test_table_results_sort_failures_first_and_cap_at_200():
    names = [(f"t{index:03d}",) for index in range(205)]
    rows = []
    for index in range(205):
        readable = index == 0
        rows.append((f"t{index:03d}", None, None, None, ["id"], False, readable, None, None, None, None, None))
    connection = Conn([
        ("n.nspname", [("public",)]),
        ("current_database", [("app", "logical", 1, True, False)]),
        ("FROM pg_catalog.pg_publication AS pub", [("pub", False, True, True, True, True)]),
        ("has_table_privilege(relation.oid", rows),
    ])
    tables = _tables(inspect_capture("postgresql", connection, {"schema": "public"}, "stored"))
    assert tables["total"] == 205
    assert tables["truncated"] is True
    assert len(tables["items"]) == 200
    assert tables["items"][0]["result"] == "fail"
    assert tables["items"][-1]["result"] == "fail"
    assert [item["name"] for item in tables["items"]] == sorted(
        item["name"] for item in tables["items"]
    )


def test_login_cascade_prefers_request_then_stored_then_access():
    access = {"username": "ordinary", "password": "ordinary-secret"}
    request = resolve_capture_login(
        request_username="typed", request_password="typed-secret",
        stored_ciphertext="ignored", access=access,
    )
    assert request == ("typed", "typed-secret", "request")
    assert resolve_capture_login(
        request_username=None, request_password=None, stored_ciphertext=None, access=access,
    ) == ("ordinary", "ordinary-secret", "access")
    assert resolve_capture_login(
        request_username=None, request_password=None, stored_ciphertext="not-a-secret", access=access,
    )[2] == "access"


def _canned(**kwargs):
    from backend.metadata.capture.precheck import PrecheckResult

    return PrecheckResult(
        ok=True, credential=kwargs["credential"], engine=kwargs["engine"],
        stages=[
            {
                "key": "connectivity", "status": "pass", "blocked_by": None,
                "items": [{
                    "key": "endpoint_connection", "result": "pass", "expected": None,
                    "observed": None, "action": None, "note": None, "blocked_by": None,
                }],
            },
            {
                "key": "privileges", "status": "blocked", "blocked_by": "catalog_scope",
                "items": [{
                    "key": "replication_role", "result": "blocked", "expected": None,
                    "observed": None, "action": None, "note": None, "blocked_by": "catalog_scope",
                }],
            },
            {
                "key": "changelog", "status": "fail", "blocked_by": None,
                "items": [{
                    "key": "wal_level", "result": "fail", "expected": None, "observed": None,
                    "action": "catalog_unreadable", "note": None, "blocked_by": None,
                }],
            },
            {
                "key": "tables", "status": "fail", "blocked_by": None, "items": [],
                "tables": {
                    "total": 1, "truncated": False, "limit": 200,
                    "items": [{
                        "name": "public.orders", "result": "fail", "cause": "permission",
                        "observed": "select=0", "note": None, "blocked_by": None,
                    }],
                },
            },
        ],
    )


def test_http_hides_secrets_and_uses_the_selected_login(client, monkeypatch):
    from backend.admin.audit_store import get_audit_store, reset_audit_store

    reset_audit_store()
    seen = {}

    def fake(**kwargs):
        seen["override"] = kwargs["credential_override"]
        seen["credential"] = kwargs["credential"]
        return _canned(**kwargs)

    monkeypatch.setattr("backend.metadata.routers.sources.run_capture_precheck", fake)
    access = _access(password="access-secret-value", username="ordinary-user")
    response = client.post("/sources/capture-check", json={
        "engine": "postgresql",
        "access": access,
        "capture_credential": {"username": "capture-user", "password": "capture-secret-value"},
    })
    assert response.status_code == 200, response.text
    assert seen["override"] == ("capture-user", "capture-secret-value")
    assert seen["credential"] == "request"
    assert response.json()["credential"] == "request"
    assert response.json()["advisory"] is True
    for secret in ("capture-secret-value", "access-secret-value", "capture-user", "ordinary-user"):
        assert secret not in response.text
    events, _total = get_audit_store().list_events(action="source.capture_check")
    assert len(events) == 1
    assert events[0].resource_id == "draft"
    detail = str(events[0].detail)
    assert events[0].detail["credential"] == "request"
    assert events[0].detail["stages"]["privileges"] == "blocked"
    assert events[0].detail["items"]["blocked"] == 1
    assert events[0].detail["items"]["fail"] == 1
    assert "unknown" not in events[0].detail["items"]
    assert events[0].detail["tables"]["fail"] == 1
    assert "capture-secret-value" not in detail
    assert "capture-user" not in detail
    assert "ordinary-user" not in detail

    source = client.post("/sources", json={
        "key": "checked", "name": "Checked", "engine": "postgresql", "access": access,
        "capture_credential": {"username": "saved-user", "password": "saved-secret-value"},
    })
    assert source.status_code == 201, source.text
    source_id = source.json()["source"]["id"]
    stored = client.post(f"/sources/{source_id}/capture-check", json={})
    assert stored.status_code == 200, stored.text
    assert seen["override"] == ("saved-user", "saved-secret-value")
    assert seen["credential"] == "stored"
    assert "saved-secret-value" not in stored.text
    assert "saved-user" not in stored.text

    requested = client.post(f"/sources/{source_id}/capture-check", json={
        "capture_credential": {"username": "typed-user", "password": "typed-secret-value"},
    })
    assert requested.status_code == 200, requested.text
    assert seen["override"] == ("typed-user", "typed-secret-value")
    assert "typed-secret-value" not in requested.text

    plain = _make_source(client, key="plain-source")
    fallback = client.post(f"/sources/{plain['id']}/capture-check", json={})
    assert fallback.status_code == 200, fallback.text
    assert seen["credential"] == "access"
    assert seen["override"] is None
    assert fallback.json()["credential"] == "access"


def test_capture_check_permission_and_missing_source(client):
    from backend.admin.role_store import get_role_store
    from backend.admin.roles import create_role
    from backend.admin.security import hash_password
    from backend.admin.user_store import get_user_store

    operator = get_role_store().get_by_key("operator")
    assert operator is not None
    get_user_store().create_user(
        account="ops-check", display_name="Ops", password_hash=hash_password("secret"),
        role_ids=(operator.id,), status="active",
    )
    denied = client.post("/auth/login", json={"account": "ops-check", "password": "secret"})
    assert denied.status_code == 200
    draft = client.post("/sources/capture-check", json={"engine": "postgresql", "access": _access()})
    assert draft.status_code == 403

    admin = client.post("/auth/login", json={"account": "admin", "password": "secret"})
    assert admin.status_code == 200
    source = _make_source(client, key="hidden-check")
    role = create_role(
        get_role_store(), key="check_writer", name="Check writer",
        permissions=["console:access", "sources:read", "sources:write"],
    )
    get_user_store().create_user(
        account="checker", display_name="Checker", password_hash=hash_password("secret"),
        role_ids=(role.id,), status="active",
    )
    writer = client.post("/auth/login", json={"account": "checker", "password": "secret"})
    assert writer.status_code == 200
    hidden = client.post(f"/sources/{source['id']}/capture-check", json={})
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "SOURCE_NOT_FOUND"


def test_connection_failure_and_timeout_hide_the_driver_error(monkeypatch):
    from backend.metadata.capture import precheck as precheck_mod
    from backend.metadata.schemas.sources import CaptureCheckResponse

    class Boom:
        engine = "postgresql"

        @contextmanager
        def inspection_connection(self, endpoint):
            raise ConnectorError("JOB_ENDPOINT_FAILED", f"password={endpoint.password}")
            yield None

    monkeypatch.setattr(
        "backend.metadata.connectors.runtime.get_connector", lambda engine: Boom(),
    )
    failed = run_capture_precheck(
        engine="postgresql", access=_access(password="super-secret-token"),
    )
    assert failed.ok is False
    assert failed.code == "SOURCE_CAPTURE_CHECK_FAILED"
    assert "super-secret-token" not in failed.message
    body = failed.public()
    assert "super-secret-token" not in str(body)
    assert body["advisory"] is True
    assert body["stages"][0]["status"] == "fail"
    assert body["stages"][0]["items"][0]["key"] == "endpoint_connection"
    assert body["stages"][0]["items"][0]["action"] == "connect_failed"
    assert body["stages"][1]["status"] == "blocked"
    assert body["stages"][1]["blocked_by"] == "endpoint_connection"
    assert body["stages"][3]["status"] == "blocked"
    CaptureCheckResponse.model_validate(body)

    class Hang:
        engine = "postgresql"

        @contextmanager
        def inspection_connection(self, endpoint):
            time.sleep(1.5)
            yield None

    monkeypatch.setattr(precheck_mod, "PRECHECK_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(
        "backend.metadata.connectors.runtime.get_connector", lambda engine: Hang(),
    )
    started = time.monotonic()
    timed_out = run_capture_precheck(engine="postgresql", access=_access())
    assert timed_out.ok is False
    assert timed_out.code == "SOURCE_CAPTURE_CHECK_TIMEOUT"
    assert time.monotonic() - started < 1
    assert timed_out.public()["stages"][0]["items"][0]["action"] == "connect_timed_out"
    CaptureCheckResponse.model_validate(timed_out.public())


def test_inspection_timeout_keeps_the_open_connection(monkeypatch):
    from backend.metadata.capture import precheck as precheck_mod

    class Slow:
        engine = "postgresql"

        @contextmanager
        def inspection_connection(self, endpoint):
            yield Conn([("n.nspname", [("public",)])], sleep_on="n.nspname")

    monkeypatch.setattr(precheck_mod, "PRECHECK_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(
        "backend.metadata.connectors.runtime.get_connector", lambda engine: Slow(),
    )
    started = time.monotonic()
    partial = run_capture_precheck(engine="postgresql", access=_access())
    assert time.monotonic() - started < 1
    assert partial.ok is True
    assert partial.code is None
    found = _by_key(partial.stages)
    assert found["endpoint_connection"]["result"] == "pass"
    assert found["catalog_scope"]["result"] == "fail"
    assert found["catalog_scope"]["action"] == "check_timed_out"
    assert found["wal_level"]["result"] == "fail"
    assert found["wal_level"]["action"] == "check_timed_out"
    assert found["table_list"]["result"] == "blocked"
    assert found["table_list"]["blocked_by"] == "catalog_scope"
    _assert_no_unknown(partial.stages)


def test_mssql_cdc_jobs_readable_fails_only_when_cdc_is_enabled():
    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Enterprise Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("dm_server_services", [("Running",)]),
        ("cdc_jobs", RuntimeError("denied")),
        ("VIEW SERVER STATE", [(0,)]),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]), {"schema": "dbo"}, "request")
    found = _by_key(stages)
    assert found["view_server_state"]["result"] == "fail"
    assert found["view_server_state"]["action"] == "grant_view_server_state"
    assert found["cdc_jobs_readable"]["result"] == "fail"
    assert found["cdc_jobs_readable"]["action"] == "grant_cdc_jobs"
    assert "enable CDC on at least one table" in found["cdc_jobs_readable"]["snippets"][0]["text"]
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "cdc_jobs_readable"


@pytest.mark.parametrize("error", [
    RuntimeError("42S02", "[42S02] [SQL Server]Invalid object name 'msdb.dbo.cdc_jobs'. (208)"),
    RuntimeError(208, b"Invalid object name 'msdb.dbo.cdc_jobs'."),
    RuntimeError("Invalid object name 'msdb.dbo.cdc_jobs'."),
])
def test_mssql_missing_cdc_jobs_table_reports_cdc_jobs_missing_without_grant_snippet(error):
    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("16.0.1000.6",)]),
        ("Edition", [("Enterprise Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("dm_server_services", [("Running",)]),
        ("cdc_jobs", error),
        ("VIEW SERVER STATE", [(1,)]),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]), {"schema": "dbo"}, "request", grant_login="aps")
    found = _by_key(stages)
    assert found["cdc_jobs_readable"]["result"] == "fail"
    assert found["cdc_jobs_readable"]["observed"] == "missing"
    assert found["cdc_jobs_readable"]["action"] == "cdc_jobs_missing"
    assert len(found["cdc_jobs_readable"]["snippets"]) == 1
    guide_sql = found["cdc_jobs_readable"]["snippets"][0]["text"]
    assert "sp_cdc_enable_table" in guide_sql
    assert "GRANT SELECT" not in guide_sql
    assert found["retention"]["result"] == "blocked"
    assert found["retention"]["blocked_by"] == "cdc_jobs_readable"


def test_mssql_grants_name_the_checked_capture_login_without_exposing_passwords(monkeypatch, client):
    from backend.admin.audit_store import get_audit_store

    class RestrictedServer:
        @contextmanager
        def inspection_connection(self, endpoint):
            yield Conn([
                ("sys.schemas", [("dbo",)]),
                ("ProductVersion", [("16.0",)]),
                ("Edition", [("Enterprise Edition",)]),
                ("is_cdc_enabled", [(1,)]),
                ("dm_server_services", [("Running",)]),
                ("cdc_jobs", RuntimeError("denied")),
                ("VIEW SERVER STATE", [(0,)]),
                ("INFORMATION_SCHEMA.TABLES", [("orders",)]),
                ("HAS_PERMS_BY_NAME", [(0,)]),
            ])

    source = client.post("/sources", json={
        "key": "ledger", "name": "Ledger", "engine": "mssql",
        "access": _access(port=1433, ssl_mode="disable", schema="dbo", username="ordinary_user"),
        "capture_credential": {"username": "saved_reader", "password": "saved-secret"},
    })
    assert source.status_code == 201
    path = f"/sources/{source.json()['source']['id']}/capture-check"
    monkeypatch.setattr("backend.metadata.connectors.runtime.get_connector", lambda engine: RestrictedServer())

    stored = client.post(path, json={})
    assert stored.status_code == 200
    stages = stored.json()["stages"]
    facts = _by_key(stages)
    jobs = facts["cdc_jobs_readable"]["snippets"][0]["text"]
    assert "DECLARE @login sysname = N'saved_reader';" in jobs
    assert "SUSER_SID(@login)" in jobs
    assert "IF @sid IS NULL" in jobs
    sql = " ".join(jobs.split())
    assert (
        "IF NOT EXISTS ( SELECT 1 FROM sys.database_principals WHERE name = @login OR sid = @sid ) "
        "CREATE USER [saved_reader] FOR LOGIN [saved_reader];"
    ) in sql
    assert (
        "IF EXISTS ( SELECT 1 FROM sys.database_principals "
        "WHERE name = @login AND sid = @sid AND type IN ('S', 'U', 'G') ) "
        "GRANT SELECT ON [dbo].[cdc_jobs] TO [saved_reader]; ELSE THROW"
    ) in sql
    assert "GRANT VIEW SERVER STATE TO [saved_reader];" in facts["view_server_state"]["snippets"][0]["text"]
    assert _tables(stages)["cause_snippets"]["permission"][0]["text"] == (
        "USE [MES];\nGRANT SELECT ON [dbo].[orders] TO [saved_reader];"
    )
    assert "<CAPTURE_LOGIN>" not in stored.text
    assert "saved-secret" not in stored.text
    assert "ordinary_user" not in stored.text

    draft = client.post(path, json={
        "capture_credential": {"username": r"CORP\cdc-reader", "password": "draft-secret"},
    })
    assert draft.status_code == 200
    grant = _by_key(draft.json()["stages"])["cdc_jobs_readable"]["snippets"][0]["text"]
    assert r"DECLARE @login sysname = N'CORP\cdc-reader';" in grant
    assert r"CREATE USER [CORP\cdc-reader] FOR LOGIN [CORP\cdc-reader];" in grant
    assert "saved_reader" not in draft.text
    assert "draft-secret" not in draft.text
    events, _ = get_audit_store().list_events(action="source.capture_check")
    assert len(events) == 2
    for event in events:
        assert all(value not in str(event.detail) for value in (
            "saved_reader", "cdc-reader", "saved-secret", "draft-secret", "snippets",
        ))


@pytest.mark.parametrize(("credential", "login", "issue"), [
    ("access", "ordinary_user", "missing"),
    ("request", "reader'alias", "unsupported"),
    ("request", "reader]; DROP TABLE x;--", "unsupported"),
    ("stored", " reader ", "unsupported"),
    ("request", "a" * 129, "unsupported"),
])
def test_mssql_grant_examples_reject_ordinary_or_unsupported_logins(credential, login, issue):
    stages = inspect_capture("mssql", Conn([
        ("sys.schemas", [("dbo",)]),
        ("Edition", [("Enterprise Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("VIEW SERVER STATE", [(1,)]),
        ("dm_server_services", RuntimeError("denied")),
        ("cdc_jobs", RuntimeError("denied")),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]), {"schema": "dbo", "username": "ordinary_user"}, credential, grant_login=login)
    facts = _by_key(stages)
    assert facts["cdc_jobs_readable"]["snippets"][0]["grant_login_issue"] == issue
    assert facts["agent_running"]["snippets"][0]["grant_login_issue"] == issue
    assert "sys.dm_server_services" in facts["agent_running"]["snippets"][1]["text"]
    assert login not in str(stages)


def test_precheck_never_echoes_principals_or_snippets_in_audit(monkeypatch, client):
    from backend.admin.audit_store import get_audit_store
    from backend.metadata.schemas.sources import CaptureCheckResponse

    source = _make_source(client)

    class StageFail:
        engine = "postgresql"

        @contextmanager
        def inspection_connection(self, endpoint):
            yield Conn([
                ("pg_catalog.pg_class", []),
                ("pg_catalog.pg_namespace", [("public",)]),
                ("pg_roles", [("orders", "logical", 160004, False, False)]),
                ("FROM pg_catalog.pg_publication AS pub", [("pub_a", False, True, True, True, True)]),
            ])

    monkeypatch.setattr(
        "backend.metadata.connectors.runtime.get_connector", lambda engine: StageFail(),
    )
    response = client.post(
        f"/sources/{source['id']}/capture-check",
        json={"capture_credential": {"username": "cdc_reader", "password": "secret"}},
    )
    assert response.status_code == 200
    body = response.json()
    CaptureCheckResponse.model_validate(body)
    assert [stage["key"] for stage in body["stages"]] == [
        "connectivity", "changelog", "privileges", "tables",
    ]
    assert "cdc_reader" not in response.text
    assert "secret" not in response.text
    events, _total = get_audit_store().list_events(action="source.capture_check")
    matched = [event for event in events if event.resource_id == source["id"]]
    assert len(matched) == 1
    assert "cdc_reader" not in str(matched[0].detail)
    assert "snippets" not in str(matched[0].detail)
    assert "cause_snippets" not in str(matched[0].detail)


def test_mssql_agent_snippets_include_sql_and_instance_name():
    from backend.metadata.capture.observations import MSSQL_AGENT_SQL

    base_rows = [
        ("sys.schemas", [("dbo",)]),
        ("ProductVersion", [("15.0.2000.5",)]),
        ("Edition", [("Enterprise Edition",)]),
        ("is_cdc_enabled", [(1,)]),
        ("UPPER(filename) LIKE '%SQLAGENT%'", [("Stopped",)]),
        ("cdc_jobs", [(4320,)]),
        ("VIEW SERVER STATE", [(1,)]),
        ("INFORMATION_SCHEMA.TABLES", []),
    ]

    named = inspect_capture(
        "mssql",
        Conn([*base_rows, ("InstanceName", [("APSALL",)])]),
        {"database": "APP", "schema": "dbo"},
        "stored",
    )
    agent_named = _by_key(named)["agent_running"]
    assert "_hint" not in agent_named
    assert [s["kind"] for s in agent_named["snippets"]] == ["sql", "shell", "shell"]
    assert MSSQL_AGENT_SQL in agent_named["snippets"][0]["text"]
    assert agent_named["snippets"][1]["platform"] == "windows"
    assert "net start SQLAgent$APSALL" in agent_named["snippets"][1]["text"]
    assert agent_named["snippets"][2]["platform"] == "linux"
    assert "systemctl" in agent_named["snippets"][2]["text"]

    default_inst = inspect_capture(
        "mssql",
        Conn([*base_rows, ("InstanceName", [(None,)])]),
        {"database": "APP", "schema": "dbo"},
        "stored",
    )
    assert "net start SQLSERVERAGENT" in _by_key(default_inst)["agent_running"]["snippets"][1]["text"]

    unread_inst = inspect_capture(
        "mssql",
        Conn([*base_rows, ("InstanceName", RuntimeError("cannot read instance"))]),
        {"database": "APP", "schema": "dbo"},
        "stored",
    )
    assert "net start SQLAgent$<INSTANCE>" in _by_key(unread_inst)["agent_running"]["snippets"][1]["text"]


def test_precheck_snippets_sanitize_unsafe_identifiers_and_table_names():
    stages = inspect_capture(
        "mssql",
        Conn([
            ("sys.schemas", [("dbo; DROP TABLE x;",)]),
            ("ProductVersion", [("15.0.2000.5",)]),
            ("Edition", [("Enterprise Edition",)]),
            ("is_cdc_enabled", [(0,)]),
            ("UPPER(filename) LIKE '%SQLAGENT%'", [("Running",)]),
            ("cdc_jobs", [(4320,)]),
            ("VIEW SERVER STATE", [(1,)]),
            ("INFORMATION_SCHEMA.TABLES", [("good_tbl",), ("bad;tbl",)]),
            ("HAS_PERMS_BY_NAME", [(0,)]),
        ]),
        {"database": "APP;DROP", "schema": "dbo; DROP TABLE x;", "username": "secret_user", "password": "pw"},
        "access",
    )
    found = _by_key(stages)
    cdc_snippets = found["cdc_enabled"]["snippets"]
    assert len(cdc_snippets) == 1
    assert "USE [<DATABASE>];" in cdc_snippets[0]["text"]
    assert "secret_user" not in str(stages)

    tables_stage = next(s for s in stages if s["key"] == "tables")
    schema_snippets = tables_stage["tables"]["cause_snippets"]["schema"]
    assert len(schema_snippets) == 1
    assert "USE [<DATABASE>];" in schema_snippets[0]["text"]
    assert "@source_schema = N'<SCHEMA>', @source_name = N'<TABLE>'" in schema_snippets[0]["text"]
    assert "bad;tbl" not in schema_snippets[0]["text"]

    pg_stages = inspect_capture(
        "postgresql",
        Conn([
            ("n.nspname", [("public",)]),
            ("pg_roles", [("orders", "logical", 160004, True, False)]),
            ("FROM pg_catalog.pg_publication AS pub", [("pub_a", False, True, True, True, True)]),
            ("FROM pg_catalog.pg_class AS relation", [
                ("good_tbl", None, False, None, ["id"], False, False, None, None, None, None, None),
                ("bad;tbl", None, False, None, ["id"], False, False, None, None, None, None, None),
            ]),
        ]),
        {"schema": "public", "username": "secret_user", "password": "pw"},
        "access",
    )
    pg_tables = next(s for s in pg_stages if s["key"] == "tables")
    perm_snippets = pg_tables["tables"]["cause_snippets"]["permission"]
    assert len(perm_snippets) == 1
    assert "GRANT SELECT ON public.good_tbl TO <CAPTURE_ROLE>;" in perm_snippets[0]["text"]
    assert "GRANT SELECT ON public.<TABLE> TO <CAPTURE_ROLE>;" in perm_snippets[0]["text"]
    assert "bad;tbl" not in perm_snippets[0]["text"]


def test_precheck_actions_and_snippet_labels_exist_in_both_locales():
    import json
    from pathlib import Path
    from backend.metadata.capture.precheck import ENGINE_PRECHECK_SPECS
    from backend.metadata.capture.precheck.facts import COMMON_REMEDIES, TABLE_LIST_ACTIONS

    actions = set(COMMON_REMEDIES) | set(TABLE_LIST_ACTIONS)
    for spec in ENGINE_PRECHECK_SPECS.values():
        for fact in spec.facts:
            actions.update(fact.remedies)

    required_keys = {f"sources.precheck.action.{action}" for action in actions}
    required_keys.update({
        "sources.precheck.snippet.kind.sql",
        "sources.precheck.snippet.kind.shell",
        "sources.precheck.snippet.kind.config",
        "sources.precheck.snippet.platform.windows",
        "sources.precheck.snippet.platform.linux",
    })
    locales_dir = Path(__file__).resolve().parents[2] / "frontend/src/locales"
    for locale in ("zh-CN", "en-US"):
        data = json.loads((locales_dir / locale / "common.json").read_text(encoding="utf-8"))
        missing = sorted(required_keys - set(data))
        assert not missing, f"missing precheck keys in {locale}: {missing}"


