"""SQL Server capture precheck spec and catalog inspector."""

from __future__ import annotations

import re

from sqlalchemy import text

from backend.metadata.capture.observations import (
    MSSQL_AGENT_SQL,
    MSSQL_CDC_SQL,
    MSSQL_EDITION_SQL,
    MSSQL_INSTANCE_NAME_SQL,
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
    _safe_table_names,
    _sort_tables,
    _table,
    item,
    snippet,
)


def _enable_database_cdc(scope, _hint):
    database = scope["database"]
    return [snippet("sql", f"USE [{database}];\nEXEC sys.sp_cdc_enable_db;")]


def _mssql_windows_service(hint) -> str:
    if isinstance(hint, tuple) and len(hint) == 2:
        instance_name, instance_ok = hint
        if instance_ok:
            if instance_name is None:
                return "SQLSERVERAGENT"
            if isinstance(instance_name, str):
                trimmed = instance_name.strip()
                if trimmed and _MSSQL_IDENT.fullmatch(trimmed) is not None:
                    return f"SQLAgent${trimmed}"
    return "SQLAgent$<INSTANCE>"


def _start_sql_agent(_scope, hint):
    service = _mssql_windows_service(hint)
    return [
        snippet("sql", f"{MSSQL_AGENT_SQL};"),
        snippet(
            "shell",
            f"-- Managed instances: verify the built-in job service is running.\nnet start {service}",
            platform="windows",
        ),
        snippet(
            "shell",
            "sudo systemctl enable --now mssql-server-agent",
            platform="linux",
        ),
    ]


def _agent_unreadable(_scope, _hint):
    return [
        snippet(
            "sql",
            f"USE [master];\nGRANT VIEW SERVER STATE TO [<CAPTURE_LOGIN>];\n\n{MSSQL_AGENT_SQL};",
        )
    ]


def _mssql_retention(scope, _hint):
    database = scope["database"]
    return [
        snippet(
            "sql",
            f"USE [{database}];\nEXEC sys.sp_cdc_change_job @job_type = N'cleanup', @retention = 4320;",
        )
    ]


def _grant_view_server_state(_scope, _hint):
    return [snippet("sql", "USE [master];\nGRANT VIEW SERVER STATE TO [<CAPTURE_LOGIN>];")]


def _grant_cdc_jobs(_scope, _hint):
    return [
        snippet(
            "sql",
            "-- Enable database CDC first so msdb.dbo.cdc_jobs exists.\n"
            "USE [msdb];\n"
            "CREATE USER [<CAPTURE_LOGIN>] FOR LOGIN [<CAPTURE_LOGIN>];\n"
            "GRANT SELECT ON [dbo].[cdc_jobs] TO [<CAPTURE_LOGIN>];",
        )
    ]


def _table_permission(scope, names):
    database = scope["database"]
    schema = scope["schema"]
    safe_names, extra = _safe_table_names(names, _MSSQL_IDENT)
    lines = [f"USE [{database}];"]
    for name in safe_names:
        target = f"[{schema}].{name}" if name == "<TABLE>" else f"[{schema}].[{name}]"
        lines.append(f"GRANT SELECT ON {target} TO [<CAPTURE_LOGIN>];")
    if extra:
        lines.append(f"-- ... and {extra} more tables")
    return [snippet("sql", "\n".join(lines))]


def _table_schema(scope, names):
    database = scope["database"]
    schema = scope["schema"]
    safe_names, extra = _safe_table_names(names, _MSSQL_IDENT)
    lines = [
        "-- Ensure exactly 1 capture instance covers all live columns.",
        f"USE [{database}];",
    ]
    for name in safe_names:
        lines.append(
            f"EXEC sys.sp_cdc_enable_table @source_schema = N'{schema}', @source_name = N'{name}', @role_name = NULL;"
        )
    if extra:
        lines.append(f"-- ... and {extra} more tables")
    return [snippet("sql", "\n".join(lines))]


SPEC = EnginePrecheckSpec(
    facts=(
        *_COMMON_CONNECTIVITY,
        FactSpec("engine_version", "changelog", _conn_dep()),
        FactSpec(
            "edition",
            "changelog",
            _conn_dep(),
            remedies={"edition_unsupported": None},
        ),
        FactSpec(
            "cdc_enabled",
            "changelog",
            _conn_dep(FactDep("edition")),
            remedies={"enable_database_cdc": _enable_database_cdc},
        ),
        FactSpec(
            "agent_running",
            "changelog",
            _conn_dep(
                FactDep("edition"),
                FactDep("view_server_state", "self_unread"),
            ),
            remedies={
                "start_sql_agent": _start_sql_agent,
                "catalog_unreadable": _agent_unreadable,
            },
        ),
        FactSpec(
            "retention",
            "changelog",
            _conn_dep(
                FactDep("cdc_enabled"),
                FactDep("cdc_jobs_readable", "self_retention_unreadable"),
            ),
            remedies={
                "retention_missing": _mssql_retention,
                "retention_unreadable": _mssql_retention,
            },
        ),
        FactSpec(
            "view_server_state",
            "privileges",
            _conn_dep(),
            is_permission=True,
            remedies={"grant_view_server_state": _grant_view_server_state},
        ),
        FactSpec(
            "cdc_jobs_readable",
            "privileges",
            _conn_dep(FactDep("cdc_enabled")),
            is_permission=True,
            remedies={"grant_cdc_jobs": _grant_cdc_jobs},
        ),
    ),
    table_stage_deps=(
        FactDep("endpoint_connection"),
        FactDep("catalog_scope"),
        FactDep("edition"),
    ),
    table_remedies={"permission": _table_permission, "schema": _table_schema},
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
    instance_name, instance_ok = read_outcome(connection, MSSQL_INSTANCE_NAME_SQL)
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
        _agent_running(agent, agent_ok, instance_hint=(instance_name, instance_ok)),
        _bit_item("cdc_enabled", enabled, "enabled", "enable_database_cdc"),
        _retention(minutes, retention_ok, "retention_missing"),
        _bit_item("view_server_state", view_state, "1", "grant_view_server_state"),
        item("cdc_jobs_readable", "pass" if retention_ok else "fail", action="grant_cdc_jobs"),
    ]
    if budget.expired() or not probe_tables or edition_state == "fail":
        return items, None
    blocker = "cdc_enabled" if _as_bool(enabled) is False else None
    return items, _mssql_tables(connection, str(access.get("schema") or ""), budget, progress, blocker)


def _agent_running(agent, readable, *, instance_hint=None):
    expected = "Running"
    if not readable:
        return item("agent_running", "fail", action="catalog_unreadable", hint=instance_hint)
    if agent is None:
        return item(
            "agent_running", "fail", expected=expected, observed="missing",
            action="start_sql_agent", hint=instance_hint,
        )
    if agent == expected:
        return item("agent_running", "pass", expected=expected, observed=agent)
    return item(
        "agent_running", "fail", expected=expected, observed=agent,
        action="start_sql_agent", hint=instance_hint,
    )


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
