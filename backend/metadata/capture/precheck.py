"""Advisory Capture Precheck. Reads system catalogs and does not admit capture.

Observations are grouped into four stages shared by every engine: connection
and catalog scope, capture account, server and change log, and table capture.
A fact that was not judged because an earlier fact failed is ``blocked``.
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text

from backend.core.secrets import decrypt_secret
from backend.metadata.capture.observations import (
    MSSQL_AGENT_SQL,
    MSSQL_CDC_SQL,
    MSSQL_EDITION_SQL,
    MSSQL_RETENTION_SQL,
    MSSQL_SELECT_SQL,
    MSSQL_VERSION_SQL,
    MSSQL_VIEW_SERVER_SQL,
    ORACLE_ARCHIVE_SQL,
    ORACLE_LOGGING_SQL,
    ORACLE_MINING_PRIVILEGES,
    ORACLE_RETENTION_SQL,
    ORACLE_SUPPLEMENTAL_SQL,
    ORACLE_VERSION_SQL,
    PG_SERVER_SQL,
    catalog_scope_present,
    mssql_instance,
    mysql_privilege_set,
    mysql_select_probe,
    mysql_variables,
    oracle_privileges,
    oracle_select_probe,
    pg_column_coverage_failed,
    pg_publication_qualifies,
    read_outcome,
)
from backend.metadata.connectors.base import ConnectorError
from backend.metadata.connectors.runtime import prepare, run_bounded
from backend.metadata.errors import SourceEngineUnsupported

PRECHECK_TIMEOUT_SECONDS = 10
TABLE_LIMIT = 200
_STAGES = ("connectivity", "changelog", "privileges", "tables")
_STATUS_RANK = {"fail": 0, "blocked": 1, "pass": 2}
_MSSQL_IDENT = re.compile(r"[A-Za-z0-9_$#@]{1,128}")
_MYSQL_IDENT = re.compile(r"[A-Za-z0-9_$]{1,64}")
_ORACLE_IDENT = re.compile(r"[A-Z][A-Z0-9_$#]{0,127}")

StageKey = Literal["connectivity", "changelog", "privileges"]
DepPredicate = Literal[
    "always",
    "self_not_pass",
    "self_fail",
    "self_unread",
    "self_retention_unreadable",
]


@dataclass(frozen=True)
class FactDep:
    upstream: str
    when: DepPredicate = "always"


@dataclass(frozen=True)
class FactSpec:
    key: str
    stage: StageKey
    deps: tuple[FactDep, ...] = ()
    is_permission: bool = False


@dataclass(frozen=True)
class EnginePrecheckSpec:
    facts: tuple[FactSpec, ...]
    table_stage_deps: tuple[FactDep, ...] = ()

    @property
    def fact_map(self) -> dict[str, FactSpec]:
        return {fact.key: fact for fact in self.facts}

    @property
    def permission_keys(self) -> frozenset[str]:
        return frozenset(fact.key for fact in self.facts if fact.is_permission)

    def stage_keys(self, stage: StageKey) -> tuple[str, ...]:
        return tuple(fact.key for fact in self.facts if fact.stage == stage)


def topological_fact_order(spec: EnginePrecheckSpec) -> tuple[str, ...]:
    """Validate the engine dependency graph is acyclic and return topological order."""
    by_key = spec.fact_map
    if len(by_key) != len(spec.facts):
        raise ValueError("duplicate fact key in EnginePrecheckSpec")
    indegree: dict[str, int] = {fact.key: 0 for fact in spec.facts}
    dependents: dict[str, list[str]] = {fact.key: [] for fact in spec.facts}
    for fact in spec.facts:
        for dep in fact.deps:
            if dep.upstream not in by_key:
                raise ValueError(f"unknown upstream fact {dep.upstream!r} for {fact.key!r}")
            indegree[fact.key] += 1
            dependents[dep.upstream].append(fact.key)
    for dep in spec.table_stage_deps:
        if dep.upstream not in by_key:
            raise ValueError(f"unknown table-stage upstream fact {dep.upstream!r}")
    queue = deque(fact.key for fact in spec.facts if indegree[fact.key] == 0)
    order: list[str] = []
    while queue:
        key = queue.popleft()
        order.append(key)
        for child in dependents[key]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(order) != len(spec.facts):
        raise ValueError("cycle detected in EnginePrecheckSpec")
    return tuple(order)


_COMMON_CONNECTIVITY = (
    FactSpec("endpoint_connection", "connectivity"),
    FactSpec("catalog_scope", "connectivity", (FactDep("endpoint_connection"),)),
)


def _conn_dep(*extra: FactDep) -> tuple[FactDep, ...]:
    return (FactDep("endpoint_connection"), *extra)


ENGINE_PRECHECK_SPECS: dict[str, EnginePrecheckSpec] = {
    "postgresql": EnginePrecheckSpec(
        facts=(
            *_COMMON_CONNECTIVITY,
            FactSpec("engine_version", "changelog", _conn_dep()),
            FactSpec("wal_level", "changelog", _conn_dep()),
            FactSpec("publications", "changelog", _conn_dep(FactDep("catalog_scope"))),
            FactSpec("replication_role", "privileges", _conn_dep(), is_permission=True),
        ),
        table_stage_deps=(FactDep("endpoint_connection"), FactDep("catalog_scope")),
    ),
    "mysql": EnginePrecheckSpec(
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
    ),
    "mssql": EnginePrecheckSpec(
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
    ),
    "oracle": EnginePrecheckSpec(
        facts=(
            *_COMMON_CONNECTIVITY,
            FactSpec("engine_version", "changelog", _conn_dep()),
            FactSpec("archivelog", "changelog", _conn_dep()),
            FactSpec("supplemental_logging", "changelog", _conn_dep()),
            FactSpec(
                "retention",
                "changelog",
                _conn_dep(FactDep("archivelog", "self_fail")),
            ),
            FactSpec("privileges", "privileges", _conn_dep(), is_permission=True),
        ),
        table_stage_deps=(FactDep("endpoint_connection"), FactDep("catalog_scope")),
    ),
}

_TOPO_ORDER: dict[str, tuple[str, ...]] = {
    engine: topological_fact_order(spec)
    for engine, spec in ENGINE_PRECHECK_SPECS.items()
}

_FAILED = "Capture precheck could not read the source"
_MSSQL_TABLES_SQL = (
    "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
    "WHERE TABLE_TYPE = 'BASE TABLE' AND TABLE_SCHEMA = :schema ORDER BY TABLE_NAME"
)
_MYSQL_TABLES_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES WHERE BINARY TABLE_SCHEMA = BINARY :database "
    "AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME"
)
_ORACLE_TABLES_SQL = "SELECT table_name FROM all_tables WHERE owner = :owner ORDER BY table_name"
_PG_PUBLICATIONS_SQL = """
    SELECT DISTINCT pub.pubname,
           pub.puballtables,
           pub.pubinsert,
           pub.pubupdate,
           pub.pubdelete,
           pub.pubtruncate
    FROM pg_catalog.pg_publication AS pub
    JOIN pg_catalog.pg_publication_tables AS published
      ON published.pubname = pub.pubname
    WHERE published.schemaname = :schema
    ORDER BY pub.pubname
"""
_PG_SCHEMA_TABLES_SQL = """
    SELECT relation.relname,
           published.pubname,
           published.rowfilter IS NOT NULL,
           published.attnames,
           attributes.names,
           attributes.has_generated,
           has_table_privilege(relation.oid, 'SELECT'),
           pub.puballtables,
           pub.pubinsert,
           pub.pubupdate,
           pub.pubdelete,
           pub.pubtruncate
    FROM pg_catalog.pg_class AS relation
    JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
    LEFT JOIN pg_catalog.pg_publication_tables AS published
      ON published.schemaname = namespace.nspname AND published.tablename = relation.relname
    LEFT JOIN pg_catalog.pg_publication AS pub
      ON pub.pubname = published.pubname
    CROSS JOIN LATERAL (
        SELECT array_agg(attname) AS names, bool_or(attgenerated <> '') AS has_generated
        FROM pg_catalog.pg_attribute
        WHERE attrelid = relation.oid AND attnum > 0 AND NOT attisdropped
    ) AS attributes
    WHERE namespace.nspname = :schema
      AND relation.relkind = 'r' AND relation.relpersistence = 'p'
    ORDER BY relation.relname, published.pubname
"""


class _Budget:
    def __init__(self, deadline):
        self.deadline = deadline
        self.timed_out = False

    def expired(self):
        if self.timed_out:
            return True
        if self.deadline is not None and time.monotonic() >= self.deadline:
            self.timed_out = True
            return True
        return False


@dataclass
class PrecheckResult:
    ok: bool
    code: str | None = None
    message: str | None = None
    credential: str | None = None
    engine: str | None = None
    stages: list[dict[str, Any]] | None = None

    def public(self) -> dict[str, Any]:
        body: dict[str, Any] = {"ok": self.ok}
        if self.code is not None:
            body["code"] = self.code
        if self.message is not None:
            body["message"] = self.message
        if self.stages is not None:
            body["advisory"] = True
        if self.credential is not None:
            body["credential"] = self.credential
        if self.engine is not None:
            body["engine"] = self.engine
        if self.stages is not None:
            body["stages"] = self.stages
        return body


def resolve_capture_login(
    *,
    request_username: str | None,
    request_password: str | None,
    stored_ciphertext: str | None,
    access: dict[str, Any],
) -> tuple[str, str, str]:
    """First available login: request capture, stored capture, then ordinary access."""
    if request_username is not None:
        return request_username, request_password or "", "request"
    stored = _stored_login(stored_ciphertext)
    if stored is not None:
        return stored[0], stored[1], "stored"
    return str(access["username"]), str(access["password"]), "access"


def run_capture_precheck(
    *,
    engine: str,
    access: dict[str, Any],
    credential_override: tuple[str, str] | None = None,
    credential: str = "access",
) -> PrecheckResult:
    """Inspect one endpoint. ``credential_override`` replaces the access login for this call only."""
    if credential_override is None:
        username, password, credential = str(access["username"]), str(access["password"]), "access"
    else:
        username, password = credential_override
    try:
        prepared = prepare(engine=engine, access=access)
    except ConnectorError as exc:
        raise SourceEngineUnsupported() from exc
    endpoint = replace(prepared.endpoint, username=username, password=password)
    deadline = time.monotonic() + PRECHECK_TIMEOUT_SECONDS
    progress: dict[str, Any] = {"connected": False, "items": [], "tables": None, "done": False, "stages": None}

    def _run() -> list[dict[str, Any]]:
        with prepared.connector.inspection_connection(endpoint) as connection:
            progress["connected"] = True
            stages = inspect_capture(
                engine, connection, access, credential, deadline=deadline, progress=progress,
            )
            progress["stages"] = stages
            progress["done"] = True
            return stages

    try:
        stages = run_bounded(_run, timeout_sec=PRECHECK_TIMEOUT_SECONDS)
    except TimeoutError:
        if not progress["connected"]:
            return _closed(engine, credential, code="SOURCE_CAPTURE_CHECK_TIMEOUT", action="connect_timed_out")
        stages = progress["stages"] if progress["done"] else _finalize(
            engine, credential, list(progress["items"]), progress["tables"], timed_out=True,
        )
    except Exception:
        if progress["done"] and progress["stages"] is not None:
            stages = progress["stages"]
        elif progress["connected"]:
            stages = _finalize(
                engine, credential, list(progress["items"]), progress["tables"], timed_out=False,
            )
        else:
            return _closed(engine, credential, code="SOURCE_CAPTURE_CHECK_FAILED", action="connect_failed")
    return PrecheckResult(ok=True, credential=credential, engine=engine, stages=stages)


def inspect_capture(engine, connection, access, credential, *, deadline=None, progress=None):
    """Stage report from an open connection. Does not open or close it."""
    if progress is None:
        progress = {}
    budget = _Budget(deadline)
    items: list[dict[str, Any]] = []

    def add(entry):
        items.append(entry)
        progress["items"] = items
        return entry

    add(item("endpoint_connection", "pass"))
    if budget.expired():
        return _finalize(engine, credential, items, None, timed_out=True)
    add(_catalog_scope(connection, engine, access))
    if budget.expired():
        return _finalize(engine, credential, items, None, timed_out=True)
    probe_tables = items[-1]["result"] != "fail"
    raw, tables = _INSPECTORS[engine](
        connection, access, budget, progress, probe_tables=probe_tables,
    )
    for entry in raw:
        add(entry)
    return _finalize(
        engine, credential, items, tables,
        timed_out=budget.timed_out,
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


def item(key, result, *, expected=None, observed=None, action=None, blocked_by=None):
    if result in {"pass", "not_applicable", "blocked"}:
        action = None
    elif result == "fail" and action is None:
        action = "catalog_unreadable"
    return {
        "key": key,
        "result": result,
        "expected": expected,
        "observed": None if observed is None else str(observed),
        "action": action,
        "note": None,
        "blocked_by": blocked_by,
    }


def _table(name, result, cause=None, observed=None, blocked_by=None):
    return {
        "name": name,
        "result": result,
        "cause": cause,
        "observed": None if observed is None else str(observed),
        "note": None,
        "blocked_by": blocked_by,
    }


def _empty_tables():
    return {"total": 0, "truncated": False, "limit": TABLE_LIMIT, "items": []}


def _bind_tables(progress, items, total):
    """Publish the live item list so a timeout can keep tables already judged."""
    tables = {
        "total": total,
        "truncated": total > TABLE_LIMIT,
        "limit": TABLE_LIMIT,
        "items": items,
    }
    if progress is not None:
        progress["tables"] = tables
    return tables


def _sort_tables(items):
    items.sort(key=lambda entry: (_STATUS_RANK[entry["result"]], entry["name"]))


def _limit(names):
    ordered = sorted(name for name in names if isinstance(name, str))
    return ordered[:TABLE_LIMIT], len(ordered)


def _stored_login(ciphertext: str | None):
    if not ciphertext:
        return None
    try:
        data = json.loads(decrypt_secret(ciphertext))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    username, password = data.get("username"), data.get("password")
    if (not isinstance(username, str) or not username
            or not isinstance(password, str) or not password):
        return None
    return username, password


def _number_text(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return None
        return value
    return None


def _as_bool(value):
    if value in (True, 1, "1"):
        return True
    if value in (False, 0, "0"):
        return False
    return None


def _observed(key, value, *, unread_action=None):
    if value is None:
        return item(key, "fail", action=unread_action)
    return item(key, "not_applicable", observed=value)


def _status(key, value, expected, action, *, unread_action=None):
    if value is None:
        return item(key, "fail", action=unread_action)
    if value == expected:
        return item(key, "pass", expected=expected, observed=value)
    return item(key, "fail", expected=expected, observed=value, action=action)


def _bit_item(key, value, expected, action):
    parsed = _as_bool(value)
    if parsed is None:
        return item(key, "fail")
    if parsed:
        return item(key, "pass", expected=expected, observed="1")
    return item(key, "fail", expected=expected, observed="0", action=action)


def _retention(value, readable, missing_action, *, unread_action="retention_unreadable"):
    if not readable:
        return item("retention", "fail", action=unread_action)
    if value is None:
        return item("retention", "fail", action=missing_action)
    number = _number_text(value)
    if number is None:
        return item("retention", "fail", observed=value)
    return item("retention", "not_applicable", observed=number)


def _catalog_scope(connection, engine, access):
    observed, present = catalog_scope_present(connection, engine, access)
    shown = observed or None
    if present is None:
        return item("catalog_scope", "fail", observed=shown, action="catalog_unreadable")
    if present:
        return item("catalog_scope", "pass", observed=shown)
    return item("catalog_scope", "fail", observed=shown, action="scope_missing")


def _fill_missing(engine, items, action):
    present = {entry["key"] for entry in items}
    for fact in ENGINE_PRECHECK_SPECS[engine].facts:
        if fact.key not in present:
            items.append(item(fact.key, "fail", action=action))


def _block(entry, blocked_by):
    if entry["result"] == "blocked":
        return
    entry["result"] = "blocked"
    entry["action"] = None
    entry["blocked_by"] = blocked_by


def _dep_matches(dep: FactDep, entry: dict[str, Any], upstream_entry: dict[str, Any]) -> bool:
    if upstream_entry["result"] not in {"fail", "blocked"}:
        return False
    if dep.when == "always":
        return True
    if dep.when == "self_not_pass":
        return entry["result"] != "pass"
    if dep.when == "self_fail":
        return entry["result"] == "fail"
    if dep.when == "self_unread":
        return entry["observed"] is None
    if dep.when == "self_retention_unreadable":
        return entry["action"] == "retention_unreadable"
    return False


def _root_blocker(by_key: dict[str, dict[str, Any]], key: str) -> str:
    seen: set[str] = set()
    current = key
    while current not in seen:
        seen.add(current)
        entry = by_key[current]
        if entry["result"] == "blocked" and entry.get("blocked_by"):
            current = entry["blocked_by"]
        else:
            return current
    return key


def _apply_blocks(engine, items):
    spec = ENGINE_PRECHECK_SPECS[engine]
    fact_map = spec.fact_map
    by_key = {entry["key"]: entry for entry in items}
    for key in _TOPO_ORDER[engine]:
        entry = by_key[key]
        for dep in fact_map[key].deps:
            upstream_entry = by_key[dep.upstream]
            if _dep_matches(dep, entry, upstream_entry):
                _block(entry, _root_blocker(by_key, dep.upstream))
                break


def _stage_blocker(engine, items):
    by_key = {entry["key"]: entry for entry in items}
    for dep in ENGINE_PRECHECK_SPECS[engine].table_stage_deps:
        if by_key[dep.upstream]["result"] in {"fail", "blocked"}:
            return _root_blocker(by_key, dep.upstream)
    return None


def _annotate(engine, items, tables):
    permission_keys = ENGINE_PRECHECK_SPECS[engine].permission_keys
    for entry in items:
        if entry["key"] in permission_keys:
            entry["note"] = "access_credential"
    for entry in tables["items"]:
        entry["note"] = "access_credential"


def _summarize(items, tables):
    results = []
    blockers = []
    for entry in items:
        if entry["result"] == "not_applicable":
            continue
        results.append(entry["result"])
        if entry["result"] == "blocked" and entry.get("blocked_by"):
            blockers.append(entry["blocked_by"])
    for row in (tables or {"items": []})["items"]:
        results.append(row["result"])
        if row["result"] == "blocked" and row.get("blocked_by"):
            blockers.append(row["blocked_by"])
    if not results:
        return "pass", None
    status = min(results, key=_STATUS_RANK.__getitem__)
    blocked_by = blockers[0] if status == "blocked" and blockers and all(
        name == blockers[0] for name in blockers
    ) else None
    return status, blocked_by


def _stages(engine, items, tables):
    spec = ENGINE_PRECHECK_SPECS[engine]
    by_key = {entry["key"]: entry for entry in items}
    stages = []
    for key in _STAGES:
        if key == "tables":
            stage_items = [by_key["table_list"]] if "table_list" in by_key else []
            stage_tables = tables
        else:
            stage_items = [by_key[name] for name in spec.stage_keys(key) if name in by_key]
            stage_tables = None
        status, blocked_by = _summarize(stage_items, stage_tables)
        stage = {"key": key, "status": status, "blocked_by": blocked_by, "items": stage_items}
        if key == "tables":
            stage["tables"] = tables
        stages.append(stage)
    return stages


def _finalize(engine, credential, items, tables, *, timed_out):
    items = [dict(entry) for entry in items]
    if tables is not None:
        tables = {**tables, "items": [dict(row) for row in tables["items"]]}
    _fill_missing(engine, items, "check_timed_out" if timed_out else None)
    _apply_blocks(engine, items)
    blocker = _stage_blocker(engine, items)
    if blocker:
        tables = _empty_tables()
        items.append(item("table_list", "blocked", blocked_by=blocker))
    elif tables is None:
        tables = _empty_tables()
        items.append(item(
            "table_list", "fail",
            action="check_timed_out" if timed_out else "table_list_unreadable",
        ))
    if credential == "access":
        _annotate(engine, items, tables)
    return _stages(engine, items, tables)


def _closed(engine, credential, *, code, action):
    message = _FAILED
    if code == "SOURCE_CAPTURE_CHECK_TIMEOUT":
        message = f"Capture precheck timed out after {PRECHECK_TIMEOUT_SECONDS}s"
    stages = _finalize(
        engine, credential, [item("endpoint_connection", "fail", action=action)], None, timed_out=False,
    )
    return PrecheckResult(
        ok=False, code=code, message=message, credential=credential, engine=engine, stages=stages,
    )


def _mark_unfinished(items, qualified, budget):
    """Append the tables still waiting once the time budget is spent."""
    if not budget.expired():
        return False
    items.append(_table(qualified, "fail", observed="check_timed_out"))
    return True


def _inspect_mssql(connection, access, budget, progress, *, probe_tables):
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


def _inspect_postgresql(connection, access, budget, progress, *, probe_tables):
    schema = str(access.get("schema") or "")
    if budget.expired():
        return [], None
    try:
        row = connection.execute(text(PG_SERVER_SQL)).fetchone()
    except Exception:
        row = None
    if not row or len(tuple(row)) != 5:
        wal = version = replication = superuser = None
    else:
        _database, wal, version, replication, superuser = tuple(row)
    publication = _publications(connection, schema)
    items = [
        _status("wal_level", wal, "logical", "set_wal_level"),
        _replication(replication, superuser),
        _observed("engine_version", version),
        publication,
    ]
    if budget.expired() or not probe_tables:
        return items, None
    return items, _postgresql_tables(
        connection, schema, budget, progress, publication["result"] == "fail",
    )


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


def _replication(replication, superuser):
    if replication is None or superuser is None:
        return item("replication_role", "fail", action="catalog_unreadable")
    if superuser:
        return item("replication_role", "fail", expected="replication", observed="superuser",
                    action="reject_superuser")
    if not replication:
        return item("replication_role", "fail", expected="replication", observed="missing",
                    action="grant_replication")
    return item("replication_role", "pass", expected="replication", observed="replication")


def _publications(connection, schema):
    expected = "explicit tables; insert, update, delete, truncate"
    try:
        rows = connection.execute(
            text(_PG_PUBLICATIONS_SQL), {"schema": schema},
        ).all()
    except Exception:
        return item("publications", "fail", action="catalog_unreadable")
    if not rows:
        return item("publications", "fail", expected=expected, action="create_publication")
    qualified = [
        str(row[0])
        for row in rows
        if row[0] and pg_publication_qualifies(row[1], row[2], row[3], row[4], row[5])
    ]
    if not qualified:
        all_names = [str(row[0]) for row in rows if row[0]]
        observed = ", ".join(all_names[:20])
        if len(all_names) > 20:
            observed += ", ..."
        return item(
            "publications",
            "fail",
            expected=expected,
            observed=observed,
            action="configure_publication",
        )
    observed = ", ".join(qualified[:20])
    if len(qualified) > 20:
        observed += ", ..."
    return item("publications", "pass", expected=expected, observed=observed)


def _postgresql_tables(connection, schema, budget, progress, publications_failed):
    if budget.expired():
        return None
    try:
        rows = connection.execute(text(_PG_SCHEMA_TABLES_SQL), {"schema": schema}).all()
    except Exception:
        return None
    grouped: dict[str, list] = {}
    for row in rows:
        grouped.setdefault(str(row[0]), []).append(row)
    names = sorted(grouped)
    items = []
    tables = _bind_tables(progress, items, len(names))
    for name in names[:TABLE_LIMIT]:
        qualified = f"{schema}.{name}"
        if _mark_unfinished(items, qualified, budget):
            continue
        entries = grouped[name]
        readable = entries[0][6]
        if readable is False:
            items.append(_table(qualified, "fail", "permission", "select=0"))
            continue
        if readable is not True:
            items.append(_table(qualified, "fail", "permission"))
            continue
        published = [
            entry for entry in entries
            if entry[1] is not None and pg_publication_qualifies(
                entry[7], entry[8], entry[9], entry[10], entry[11],
            )
        ]
        if not published:
            if publications_failed:
                items.append(_table(
                    qualified, "blocked", "schema", "unpublished", blocked_by="publications",
                ))
            else:
                items.append(_table(qualified, "fail", "schema", "unpublished"))
            continue
        covered = any(
            not pg_column_coverage_failed(entry[2], entry[3], entry[4], entry[5])
            for entry in published
        )
        if not covered:
            items.append(_table(qualified, "fail", "schema", "columns_differ"))
            continue
        items.append(_table(qualified, "pass"))
    _sort_tables(items)
    return tables


def _inspect_mysql(connection, access, budget, progress, *, probe_tables):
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


def _inspect_oracle(connection, access, budget, progress, *, probe_tables):
    owner = str(access.get("owner") or "").upper()
    if budget.expired():
        return [], None
    version, _version_ok = read_outcome(connection, ORACLE_VERSION_SQL)
    mode, archive_ok = read_outcome(connection, ORACLE_ARCHIVE_SQL)
    minimal, supplemental_ok = read_outcome(connection, ORACLE_SUPPLEMENTAL_SQL)
    seconds, retention_ok = read_outcome(connection, ORACLE_RETENTION_SQL)
    catalog = "grant_select_catalog_role"
    items = [
        _observed("engine_version", version),
        _status(
            "archivelog", mode, "ARCHIVELOG", "enable_archivelog",
            unread_action=None if archive_ok else catalog,
        ),
        _supplemental(minimal, unread_action=None if supplemental_ok else catalog),
        _retention(
            seconds, retention_ok, "retention_missing",
            unread_action=catalog,
        ),
        _oracle_privileges(connection),
    ]
    if budget.expired() or not probe_tables:
        return items, None
    return items, _oracle_tables(connection, owner, budget, progress)


def _supplemental(minimal, *, unread_action=None):
    if minimal is None:
        return item("supplemental_logging", "fail", action=unread_action)
    if minimal in {"YES", "IMPLICIT"}:
        return item("supplemental_logging", "pass", expected="YES", observed=minimal)
    return item("supplemental_logging", "fail", expected="YES", observed=minimal,
                action="enable_supplemental_logging")


def _oracle_privileges(connection):
    granted = oracle_privileges(connection)
    expected = "CREATE SESSION, LOGMINING, SELECT ANY TRANSACTION"
    if granted is None:
        return item("privileges", "fail", action="grant_mining")
    if ORACLE_MINING_PRIVILEGES <= granted:
        return item("privileges", "pass", expected=expected)
    missing = ", ".join(sorted(ORACLE_MINING_PRIVILEGES - granted))
    return item("privileges", "fail", expected=expected, observed=missing, action="grant_mining")


def _oracle_tables(connection, owner, budget, progress):
    if budget.expired():
        return None
    try:
        names = connection.execute(text(_ORACLE_TABLES_SQL), {"owner": owner}).scalars().all()
    except Exception:
        return None
    chosen, total = _limit(names)
    safe_owner = _ORACLE_IDENT.fullmatch(owner) is not None
    items = []
    tables = _bind_tables(progress, items, total)
    for name in chosen:
        qualified = f"{owner}.{name}"
        if _mark_unfinished(items, qualified, budget):
            continue
        if not safe_owner or _ORACLE_IDENT.fullmatch(name) is None:
            items.append(_table(qualified, "fail", "schema", "name_rejected"))
            continue
        try:
            oracle_select_probe(connection, owner, name)
        except Exception:
            items.append(_table(qualified, "fail", "permission", "select=0"))
            continue
        try:
            logging = connection.execute(
                text(ORACLE_LOGGING_SQL), {"owner": owner, "name": name}).scalar()
        except Exception:
            items.append(_table(qualified, "fail", "permission"))
            continue
        if not logging:
            items.append(_table(qualified, "fail", "schema", "supplemental_logging=0"))
            continue
        items.append(_table(qualified, "pass"))
    _sort_tables(items)
    return tables


_INSPECTORS = {
    "mssql": _inspect_mssql,
    "postgresql": _inspect_postgresql,
    "mysql": _inspect_mysql,
    "oracle": _inspect_oracle,
}
