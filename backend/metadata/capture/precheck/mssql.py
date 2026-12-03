"""SQL Server capture precheck spec and catalog inspector."""

from __future__ import annotations

import re

from sqlalchemy import text

from backend.metadata.capture.observations import (
    MSSQL_AGENT_SQL,
    MSSQL_CDC_SQL,
    MSSQL_EDITION_SQL,
    MSSQL_RETENTION_SQL,
    MSSQL_SELECT_SQL,
    MSSQL_VERSION_SQL,
    MSSQL_VIEW_SERVER_SQL,
    mssql_instance,
    read_outcome,
)
from backend.metadata.capture.precheck.facts import (
    _COMMON_CONNECTIVITY,
    _MSSQL_IDENT,
    EnginePrecheckSpec,
    FactDep,
    FactSpec,
    _as_bool,
    _bind_tables,
    _bit_item,
    _conn_dep,
    _limit,
    _mark_unfinished,
    _observed,
    _retention,
    _sort_tables,
    _table,
    item,
)

SPEC = EnginePrecheckSpec(
    facts=(
        *_COMMON_CONNECTIVITY,
        FactSpec("engine_version", "changelog", _conn_dep()),
        FactSpec("edition", "changelog", _conn_dep()),
        FactSpec("cdc_enabled", "changelog", _conn_dep(FactDep("edition"))),
        FactSpec(
            "agent_running",
            "changelog",
            _conn_dep(
                FactDep("edition"),
                FactDep("view_server_state", "self_unread"),
            ),
        ),
        FactSpec(
            "retention",
            "changelog",
            _conn_dep(
                FactDep("cdc_enabled"),
                FactDep("cdc_jobs_readable", "self_retention_unreadable"),
            ),
        ),
        FactSpec("view_server_state", "privileges", _conn_dep(), is_permission=True),
        FactSpec(
            "cdc_jobs_readable",
            "privileges",
            _conn_dep(FactDep("cdc_enabled")),
            is_permission=True,
        ),
    ),
    table_stage_deps=(
        FactDep("endpoint_connection"),
        FactDep("catalog_scope"),
        FactDep("edition"),
    ),
)

_MSSQL_TABLES_SQL = (
    "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
    "WHERE TABLE_TYPE = 'BASE TABLE' AND TABLE_SCHEMA = :schema ORDER BY TABLE_NAME"
)


def mssql_edition_result(edition: str | None) -> str:
    """Express and Web cannot host CDC. Recognized editions pass; anything else fails."""
    if not isinstance(edition, str) or not edition.strip():
        return "fail"
    lowered = edition.lower()
    if "express" in lowered or re.search(r"\bweb\b", lowered):
        return "fail"
    if any(token in lowered for token in (
            "standard", "developer", "enterprise", "evaluation", "business intelligence")):
        return "pass"
    return "fail"


def inspect(connection, access, budget, progress, *, probe_tables):
    if budget.expired():
        return [], None
    version, _version_ok = read_outcome(connection, MSSQL_VERSION_SQL)
    edition = read_outcome(connection, MSSQL_EDITION_SQL)[0]
    enabled, _enabled_ok = read_outcome(connection, MSSQL_CDC_SQL)
    agent, agent_ok = read_outcome(connection, MSSQL_AGENT_SQL)
    minutes, retention_ok = read_outcome(connection, MSSQL_RETENTION_SQL)
    view_state, _view_ok = read_outcome(connection, MSSQL_VIEW_SERVER_SQL)
    edition_state = mssql_edition_result(edition)
    items = [
        _observed("engine_version", version),
        item(
            "edition",
            edition_state,
            observed=edition,
            action="edition_unsupported" if edition_state == "fail" else None,
        ),
        _agent_running(agent, agent_ok),
        _bit_item("cdc_enabled", enabled, "enabled", "enable_database_cdc"),
        _retention(minutes, retention_ok, "retention_missing"),
        _bit_item("view_server_state", view_state, "1", "grant_view_server_state"),
        item("cdc_jobs_readable", "pass" if retention_ok else "fail", action="grant_cdc_jobs"),
    ]
    if budget.expired() or not probe_tables or edition_state == "fail":
        return items, None
    blocker = "cdc_enabled" if _as_bool(enabled) is False else None
    return items, _mssql_tables(connection, str(access.get("schema") or ""), budget, progress, blocker)


def _agent_running(agent, readable):
    expected = "Running"
    if not readable:
        return item("agent_running", "fail", action="catalog_unreadable")
    if agent is None:
        return item(
            "agent_running", "fail", expected=expected, observed="missing", action="start_sql_agent",
        )
    if agent == expected:
        return item("agent_running", "pass", expected=expected, observed=agent)
    return item("agent_running", "fail", expected=expected, observed=agent, action="start_sql_agent")


def _mssql_tables(connection, schema, budget, progress, shape_blocker):
    if budget.expired():
        return None
    try:
        names = connection.execute(text(_MSSQL_TABLES_SQL), {"schema": schema}).scalars().all()
    except Exception:
        return None
    chosen, total = _limit(names)
    items = []
    tables = _bind_tables(progress, items, total)
    for name in chosen:
        qualified = f"{schema}.{name}"
        if _mark_unfinished(items, qualified, budget):
            continue
        if _MSSQL_IDENT.fullmatch(schema) is None or _MSSQL_IDENT.fullmatch(name) is None:
            items.append(_table(qualified, "fail", "schema", "name_rejected"))
            continue
        try:
            readable = connection.execute(text(MSSQL_SELECT_SQL), {"table": qualified}).scalar()
        except Exception:
            items.append(_table(qualified, "fail", "permission"))
            continue
        if readable != 1:
            items.append(_table(qualified, "fail", "permission", "select=0"))
            continue
        if shape_blocker:
            items.append(_table(qualified, "blocked", "schema", blocked_by=shape_blocker))
            continue
        try:
            instances, live, captured = mssql_instance(connection, qualified)
        except Exception:
            items.append(_table(qualified, "fail", "permission"))
            continue
        if not live or len(instances) != 1 or captured != live:
            items.append(_table(qualified, "fail", "schema", f"instances={len(instances)}"))
            continue
        items.append(_table(qualified, "pass", observed="instances=1"))
    _sort_tables(items)
    return tables
