"""PostgreSQL capture precheck spec and catalog inspector."""

from __future__ import annotations

from sqlalchemy import text

from backend.metadata.capture.observations import (
    PG_SERVER_SQL,
    pg_column_coverage_failed,
    pg_publication_qualifies,
)
from backend.metadata.capture.precheck.facts import (
    TABLE_LIMIT,
    EnginePrecheckSpec,
    FactDep,
    FactSpec,
    _COMMON_CONNECTIVITY,
    _bind_tables,
    _conn_dep,
    _mark_unfinished,
    _observed,
    _sort_tables,
    _status,
    _table,
    item,
)

SPEC = EnginePrecheckSpec(
    facts=(
        *_COMMON_CONNECTIVITY,
        FactSpec("engine_version", "changelog", _conn_dep()),
        FactSpec("wal_level", "changelog", _conn_dep()),
        FactSpec("publications", "changelog", _conn_dep(FactDep("catalog_scope"))),
        FactSpec("replication_role", "privileges", _conn_dep(), is_permission=True),
    ),
    table_stage_deps=(FactDep("endpoint_connection"), FactDep("catalog_scope")),
)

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


def inspect(connection, access, budget, progress, *, probe_tables):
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
