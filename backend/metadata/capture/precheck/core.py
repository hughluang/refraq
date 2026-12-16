"""Advisory Capture Precheck orchestration, blocking, and stage assembly."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from typing import Any

from backend.core.secrets import decrypt_secret
from backend.metadata.capture.precheck import mssql, mysql, oracle, postgresql
from backend.metadata.capture.precheck.facts import (
    _FAILED,
    _STAGES,
    _STATUS_RANK,
    COMMON_REMEDIES,
    PRECHECK_TIMEOUT_SECONDS,
    TABLE_LIST_ACTIONS,
    EnginePrecheckSpec,
    FactDep,
    PrecheckResult,
    _Budget,
    _catalog_scope,
    _empty_tables,
    _safe_scope,
    item,
    topological_fact_order,
)
from backend.metadata.connectors.base import ConnectorError
from backend.metadata.connectors.runtime import prepare, run_bounded
from backend.metadata.errors import SourceEngineUnsupported

ENGINE_PRECHECK_SPECS: dict[str, EnginePrecheckSpec] = {
    "postgresql": postgresql.SPEC,
    "mysql": mysql.SPEC,
    "mssql": mssql.SPEC,
    "oracle": oracle.SPEC,
}

_TOPO_ORDER: dict[str, tuple[str, ...]] = {
    engine: topological_fact_order(spec)
    for engine, spec in ENGINE_PRECHECK_SPECS.items()
}

_INSPECTORS = {
    "mssql": mssql.inspect,
    "postgresql": postgresql.inspect,
    "mysql": mysql.inspect,
    "oracle": oracle.inspect,
}


def _timeout_seconds() -> float:
    pkg = sys.modules.get(__package__)
    if pkg is not None and hasattr(pkg, "PRECHECK_TIMEOUT_SECONDS"):
        return getattr(pkg, "PRECHECK_TIMEOUT_SECONDS")
    return PRECHECK_TIMEOUT_SECONDS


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
    timeout_sec = _timeout_seconds()
    deadline = time.monotonic() + timeout_sec
    progress: dict[str, Any] = {"connected": False, "items": [], "tables": None, "done": False, "stages": None}

    def _run() -> list[dict[str, Any]]:
        with prepared.connector.inspection_connection(endpoint) as connection:
            progress["connected"] = True
            stages = inspect_capture(
                engine, connection, access, credential, deadline=deadline, progress=progress,
                grant_login=username,
            )
            progress["stages"] = stages
            progress["done"] = True
            return stages

    try:
        stages = run_bounded(_run, timeout_sec=timeout_sec)
    except TimeoutError:
        if not progress["connected"]:
            return _closed(engine, credential, code="SOURCE_CAPTURE_CHECK_TIMEOUT", action="connect_timed_out")
        stages = progress["stages"] if progress["done"] else _finalize(
            engine, credential, list(progress["items"]), progress["tables"], timed_out=True, access=access,
            grant_login=username,
        )
    except Exception:
        if progress["done"] and progress["stages"] is not None:
            stages = progress["stages"]
        elif progress["connected"]:
            stages = _finalize(
                engine, credential, list(progress["items"]), progress["tables"], timed_out=False, access=access,
                grant_login=username,
            )
        else:
            return _closed(engine, credential, code="SOURCE_CAPTURE_CHECK_FAILED", action="connect_failed")
    return PrecheckResult(ok=True, credential=credential, engine=engine, stages=stages)


def inspect_capture(engine, connection, access, credential, *, deadline=None, progress=None, grant_login=None):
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
        return _finalize(engine, credential, items, None, timed_out=True, access=access)
    add(_catalog_scope(connection, engine, access))
    if budget.expired():
        return _finalize(engine, credential, items, None, timed_out=True, access=access)
    probe_tables = items[-1]["result"] != "fail"
    raw, tables = _INSPECTORS[engine](
        connection, access, budget, progress, probe_tables=probe_tables,
    )
    for entry in raw:
        add(entry)
    return _finalize(
        engine, credential, items, tables,
        timed_out=budget.timed_out,
        access=access,
        grant_login=grant_login,
    )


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


def _apply_remedies(engine: str, items: list[dict[str, Any]], tables: dict[str, Any], scope: dict[str, str]) -> None:
    spec = ENGINE_PRECHECK_SPECS[engine]
    fact_map = spec.fact_map

    for entry in items:
        hint = entry.pop("_hint", None)
        entry["snippets"] = []
        if entry["result"] != "fail":
            continue
        action = entry.get("action")
        key = entry["key"]
        if key == "table_list":
            if action not in TABLE_LIST_ACTIONS:
                raise ValueError(f"undeclared action {action!r} for {engine}.{key}")
            continue
        fact = fact_map[key]
        if action in fact.remedies:
            builder = fact.remedies[action]
        elif action in COMMON_REMEDIES:
            builder = COMMON_REMEDIES[action]
        else:
            raise ValueError(f"undeclared action {action!r} for {engine}.{key}")
        if builder is not None:
            entry["snippets"] = builder(scope, hint)

    cause_snippets: dict[str, list[dict[str, Any]]] = {"permission": [], "schema": []}
    for cause in ("permission", "schema"):
        failing_names = [
            row["name"]
            for row in tables["items"]
            if row["result"] == "fail" and row.get("cause") == cause
        ]
        if failing_names and cause in spec.table_remedies:
            cause_snippets[cause] = spec.table_remedies[cause](scope, failing_names)
    tables["cause_snippets"] = cause_snippets


def _finalize(engine, credential, items, tables, *, timed_out, access=None, grant_login=None):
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
    scope = _safe_scope(access)
    if engine == "mssql" and credential in {"request", "stored"} and grant_login:
        scope["grant_login"] = grant_login
    _apply_remedies(engine, items, tables, scope)
    return _stages(engine, items, tables)


def _closed(engine, credential, *, code, action):
    message = _FAILED
    if code == "SOURCE_CAPTURE_CHECK_TIMEOUT":
        message = f"Capture precheck timed out after {_timeout_seconds()}s"
    stages = _finalize(
        engine, credential, [item("endpoint_connection", "fail", action=action)], None, timed_out=False,
    )
    return PrecheckResult(
        ok=False, code=code, message=message, credential=credential, engine=engine, stages=stages,
    )
