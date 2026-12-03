"""MySQL capture precheck spec and catalog inspector."""

from __future__ import annotations

from sqlalchemy import text

from backend.metadata.capture.observations import (
    mysql_privilege_set,
    mysql_select_probe,
    mysql_variables,
)
from backend.metadata.capture.precheck.facts import (
    _COMMON_CONNECTIVITY,
    _MYSQL_IDENT,
    EnginePrecheckSpec,
    FactDep,
    FactSpec,
    _bind_tables,
    _conn_dep,
    _limit,
    _mark_unfinished,
    _observed,
    _retention,
    _sort_tables,
    _status,
    _table,
    item,
)

SPEC = EnginePrecheckSpec(
    facts=(
        *_COMMON_CONNECTIVITY,
        FactSpec("engine_version", "changelog", _conn_dep()),
        FactSpec("binlog_enabled", "changelog", _conn_dep()),
        FactSpec(
            "row_format",
            "changelog",
            _conn_dep(FactDep("binlog_enabled", "self_not_pass")),
        ),
        FactSpec(
            "full_row_image",
            "changelog",
            _conn_dep(FactDep("binlog_enabled", "self_not_pass")),
        ),
        FactSpec("lineage_mode", "changelog", _conn_dep()),
        FactSpec(
            "retention",
            "changelog",
            _conn_dep(FactDep("binlog_enabled", "self_fail")),
        ),
        FactSpec("privileges", "privileges", _conn_dep(), is_permission=True),
    ),
    table_stage_deps=(FactDep("endpoint_connection"), FactDep("catalog_scope")),
)

_MYSQL_TABLES_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES WHERE BINARY TABLE_SCHEMA = BINARY :database "
    "AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME"
)


def inspect(connection, access, budget, progress, *, probe_tables):
    database = str(access.get("database") or "")
    if budget.expired():
        return [], None
    variables = mysql_variables(connection)
    unread = "grant_performance_schema_read" if not variables else None
    items = [
        _observed("engine_version", variables.get("version"), unread_action=unread),
        _status("binlog_enabled", variables.get("log_bin"), "ON", "enable_binlog", unread_action=unread),
        _status("row_format", variables.get("binlog_format"), "ROW", "set_row_format", unread_action=unread),
        _status("full_row_image", variables.get("binlog_row_image"), "FULL", "set_full_row_image",
                unread_action=unread),
        _observed("lineage_mode", variables.get("gtid_mode"), unread_action=unread),
        _retention(
            variables.get("binlog_expire_logs_seconds"),
            "binlog_expire_logs_seconds" in variables,
            "retention_missing",
            unread_action=unread or "retention_unreadable",
        ),
        _mysql_privileges(connection),
    ]
    if budget.expired() or not probe_tables:
        return items, None
    return items, _mysql_tables(connection, database, budget, progress)


def _mysql_privileges(connection):
    granted = mysql_privilege_set(connection)
    expected = "REPLICATION SLAVE, REPLICATION CLIENT"
    if granted is None:
        return item("privileges", "fail", action="grant_replication_privileges")
    if {"REPLICATION SLAVE", "REPLICATION CLIENT"} <= granted:
        return item("privileges", "pass", expected=expected)
    return item("privileges", "fail", expected=expected, observed="missing",
                action="grant_replication_privileges")


def _mysql_tables(connection, database, budget, progress):
    if budget.expired():
        return None
    try:
        names = connection.execute(text(_MYSQL_TABLES_SQL), {"database": database}).scalars().all()
    except Exception:
        return None
    chosen, total = _limit(names)
    items = []
    tables = _bind_tables(progress, items, total)
    safe_database = _MYSQL_IDENT.fullmatch(database) is not None
    for name in chosen:
        qualified = f"{database}.{name}"
        if _mark_unfinished(items, qualified, budget):
            continue
        if not safe_database or _MYSQL_IDENT.fullmatch(name) is None:
            items.append(_table(qualified, "fail", "schema", "name_rejected"))
            continue
        try:
            mysql_select_probe(connection, database, name)
        except Exception:
            items.append(_table(qualified, "fail", "permission", "select=0"))
            continue
        items.append(_table(qualified, "pass"))
    _sort_tables(items)
    return tables
