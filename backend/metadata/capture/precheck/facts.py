"""Shared precheck data structures, budget, and observation item builders."""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from backend.metadata.capture.observations import catalog_scope_present

PRECHECK_TIMEOUT_SECONDS = 10
TABLE_LIMIT = 200
_STAGES = ("connectivity", "changelog", "privileges", "tables")
_STATUS_RANK = {"fail": 0, "blocked": 1, "pass": 2}
_MSSQL_IDENT = re.compile(r"[A-Za-z0-9_$#@]{1,128}")
_MYSQL_IDENT = re.compile(r"[A-Za-z0-9_$]{1,64}")
_ORACLE_IDENT = re.compile(r"[A-Z][A-Z0-9_$#]{0,127}")
_PG_IDENT = re.compile(r"[A-Za-z0-9_$]{1,63}")
_SAFE_SCOPE_IDENT = re.compile(r"[A-Za-z0-9_$#@-]{1,128}")
_FAILED = "Capture precheck could not read the source"

SnippetKind = Literal["sql", "shell", "config"]
SnippetPlatform = Literal["windows", "linux"]
RemedyBuilder = Callable[[dict[str, str], Any], list[dict[str, Any]]]
TableRemedyBuilder = Callable[[dict[str, str], list[str]], list[dict[str, Any]]]


def snippet(
    kind: SnippetKind,
    text_value: str,
    *,
    platform: SnippetPlatform | None = None,
) -> dict[str, Any]:
    return {"kind": kind, "platform": platform, "text": text_value}


def _safe_ident(raw: Any, fallback: str) -> str:
    if not isinstance(raw, str):
        return fallback
    trimmed = raw.strip()
    if not trimmed or _SAFE_SCOPE_IDENT.fullmatch(trimmed) is None:
        return fallback
    return trimmed


def _safe_scope(access: dict[str, Any] | None) -> dict[str, str]:
    acc = access or {}
    raw_owner = _safe_ident(acc.get("owner"), "<OWNER>")
    return {
        "database": _safe_ident(acc.get("database"), "<DATABASE>"),
        "schema": _safe_ident(acc.get("schema"), "<SCHEMA>"),
        "owner": raw_owner if raw_owner == "<OWNER>" else raw_owner.upper(),
    }


def _safe_table_names(
    names: list[str],
    ident_re: re.Pattern[str],
    *,
    limit: int = 20,
) -> tuple[list[str], int]:
    """Extract safe unqualified table names up to ``limit``; unsafe names fall back to ``<TABLE>``."""
    out: list[str] = []
    for qualified in names[:limit]:
        part = qualified.split(".", 1)[1] if "." in qualified else qualified
        out.append(part if ident_re.fullmatch(part) is not None else "<TABLE>")
    return out, max(0, len(names) - limit)


COMMON_REMEDIES: dict[str, RemedyBuilder | None] = {
    "check_timed_out": None,
    "catalog_unreadable": None,
}
TABLE_LIST_ACTIONS = frozenset({"check_timed_out", "table_list_unreadable"})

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
    remedies: Mapping[str, RemedyBuilder | None] = field(default_factory=dict)


@dataclass(frozen=True)
class EnginePrecheckSpec:
    facts: tuple[FactSpec, ...]
    table_stage_deps: tuple[FactDep, ...] = ()
    table_remedies: Mapping[str, TableRemedyBuilder] = field(default_factory=dict)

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
    FactSpec(
        "endpoint_connection",
        "connectivity",
        remedies={"connect_failed": None, "connect_timed_out": None},
    ),
    FactSpec(
        "catalog_scope",
        "connectivity",
        (FactDep("endpoint_connection"),),
        remedies={"scope_missing": None, "catalog_unreadable": None},
    ),
)


def _conn_dep(*extra: FactDep) -> tuple[FactDep, ...]:
    return (FactDep("endpoint_connection"), *extra)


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


def item(key, result, *, expected=None, observed=None, action=None, blocked_by=None, hint=None):
    if result in {"pass", "not_applicable", "blocked"}:
        action = None
    elif result == "fail" and action is None:
        action = "catalog_unreadable"
    entry: dict[str, Any] = {
        "key": key,
        "result": result,
        "expected": expected,
        "observed": None if observed is None else str(observed),
        "action": action,
        "note": None,
        "blocked_by": blocked_by,
        "snippets": [],
    }
    if hint is not None:
        entry["_hint"] = hint
    return entry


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
    return {
        "total": 0,
        "truncated": False,
        "limit": TABLE_LIMIT,
        "items": [],
        "cause_snippets": {"permission": [], "schema": []},
    }


def _bind_tables(progress, items, total):
    """Publish the live item list so a timeout can keep tables already judged."""
    tables = {
        "total": total,
        "truncated": total > TABLE_LIMIT,
        "limit": TABLE_LIMIT,
        "items": items,
        "cause_snippets": {"permission": [], "schema": []},
    }
    if progress is not None:
        progress["tables"] = tables
    return tables


def _sort_tables(items):
    items.sort(key=lambda entry: (_STATUS_RANK[entry["result"]], entry["name"]))


def _limit(names):
    ordered = sorted(name for name in names if isinstance(name, str))
    return ordered[:TABLE_LIMIT], len(ordered)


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


def _mark_unfinished(items, qualified, budget):
    """Append the tables still waiting once the time budget is spent."""
    if not budget.expired():
        return False
    items.append(_table(qualified, "fail", observed="check_timed_out"))
    return True
