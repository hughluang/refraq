"""PostgreSQL capture precheck spec and catalog inspector."""

from __future__ import annotations

from sqlalchemy import text

from backend.metadata.capture.observations import (
    PG_SERVER_SQL,
    pg_column_coverage_failed,
    pg_publication_qualifies,
)
from backend.metadata.capture.precheck.facts import (
    _PG_IDENT,
    TABLE_LIMIT,
    EnginePrecheckSpec,
    FactDep,
    FactSpec,
    _COMMON_CONNECTIVITY,
    _bind_tables,
    _conn_dep,
    _mark_unfinished,
    _observed,
    _safe_table_names,
    _sort_tables,
    _status,
    _table,
    item,
    snippet,
)


def _set_wal_level(scope, _hint):
    return [
        snippet(
            "sql",
            "-- Restart PostgreSQL for wal_level to take effect.\n"
            "-- Managed PostgreSQL (e.g. RDS / Aurora): set rds.logical_replication = 1 in the parameter group and reboot.\n"
            "ALTER SYSTEM SET wal_level = 'logical';",
        )
    ]


def _publication_remedy(scope, _hint):
    schema = scope["schema"]
    return [
        snippet(
            "sql",
            "-- Publication must name explicit tables (FOR ALL TABLES is rejected) and publish insert, update, delete, truncate.\n"
            f"CREATE PUBLICATION <PUBLICATION_NAME>\n"
            f"  FOR TABLE {schema}.<TABLE_1>, {schema}.<TABLE_2>\n"
            "  WITH (publish = 'insert, update, delete, truncate');",
        )
    ]


def _grant_replication(scope, _hint):
    schema = scope["schema"]
    return [
        snippet(
            "sql",
            "-- Managed PostgreSQL (e.g. RDS): grant the provider replication role (such as rds_replication) instead.\n"
            "ALTER ROLE <CAPTURE_ROLE> WITH REPLICATION;\n"
            f"GRANT USAGE ON SCHEMA {schema} TO <CAPTURE_ROLE>;\n"
            f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO <CAPTURE_ROLE>;",
        )
    ]


def _reject_superuser(scope, _hint):
    schema = scope["schema"]
    return [
        snippet(
            "sql",
            "-- Capture role must be non-superuser with REPLICATION, schema USAGE, and table SELECT.\n"
            "CREATE ROLE <CAPTURE_ROLE> WITH LOGIN REPLICATION PASSWORD '<STRONG_PASSWORD>';\n"
            f"GRANT USAGE ON SCHEMA {schema} TO <CAPTURE_ROLE>;\n"
            f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO <CAPTURE_ROLE>;",
        )
    ]


def _table_permission(scope, names):
    schema = scope["schema"]
    safe_names, extra = _safe_table_names(names, _PG_IDENT)
    lines = [f"GRANT USAGE ON SCHEMA {schema} TO <CAPTURE_ROLE>;"]
    lines.extend(f"GRANT SELECT ON {schema}.{name} TO <CAPTURE_ROLE>;" for name in safe_names)
    if extra:
        lines.append(f"-- ... and {extra} more tables")
    return [snippet("sql", "\n".join(lines))]


def _table_schema(scope, names):
    schema = scope["schema"]
    safe_names, extra = _safe_table_names(names, _PG_IDENT)
    targets = ", ".join(f"{schema}.{name}" for name in safe_names)
    lines = [
        "-- Add failing tables to an explicit-table publication covering all live columns (no row filter, no generated columns).",
        f"ALTER PUBLICATION <PUBLICATION_NAME> ADD TABLE {targets};",
    ]
    if extra:
        lines.append(f"-- ... and {extra} more tables")
    return [snippet("sql", "\n".join(lines))]


SPEC = EnginePrecheckSpec(
    facts=(
        *_COMMON_CONNECTIVITY,
        FactSpec("engine_version", "changelog", _conn_dep()),
        FactSpec("wal_level", "changelog", _conn_dep(), remedies={"set_wal_level": _set_wal_level}),
        FactSpec(
            "publications",
            "changelog",
            _conn_dep(FactDep("catalog_scope")),
            remedies={
                "create_publication": _publication_remedy,
                "configure_publication": _publication_remedy,
            },
        ),
        FactSpec(
            "replication_role",
            "privileges",
            _conn_dep(),
            is_permission=True,
            remedies={
                "grant_replication": _grant_replication,
                "reject_superuser": _reject_superuser,
            },
        ),
    ),
    table_stage_deps=(FactDep("endpoint_connection"), FactDep("catalog_scope")),
    table_remedies={"permission": _table_permission, "schema": _table_schema},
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
