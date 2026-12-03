"""Oracle capture precheck spec and catalog inspector."""

from __future__ import annotations

from sqlalchemy import text

from backend.metadata.capture.observations import (
    ORACLE_ARCHIVE_SQL,
    ORACLE_LOGGING_SQL,
    ORACLE_MINING_PRIVILEGES,
    ORACLE_RETENTION_SQL,
    ORACLE_SUPPLEMENTAL_SQL,
    ORACLE_VERSION_SQL,
    oracle_privileges,
    oracle_select_probe,
    read_outcome,
)
from backend.metadata.capture.precheck.facts import (
    _COMMON_CONNECTIVITY,
    _ORACLE_IDENT,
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
)

_ORACLE_TABLES_SQL = "SELECT table_name FROM all_tables WHERE owner = :owner ORDER BY table_name"


def inspect(connection, access, budget, progress, *, probe_tables):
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
