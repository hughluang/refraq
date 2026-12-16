"""Offline space recovery for the entity Change Log. Read-only by default."""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import SQLAlchemyError

from backend.entity.bootstrap import BootstrapSettings


class _Refused(RuntimeError):
    pass


def _report(conn: Connection) -> dict:
    report = dict(conn.execute(text("""
        SELECT current_database() AS database,
               pg_relation_filenode(c.oid) AS filenode,
               pg_relation_size(c.oid) AS heap_bytes,
               pg_indexes_size(c.oid) AS index_bytes,
               pg_total_relation_size(c.oid) AS total_bytes,
               s.n_live_tup AS estimated_live_rows, s.n_dead_tup AS estimated_dead_rows,
               pg_get_expr(i.indpred, i.indrelid) AS predicate,
               (SELECT bool_and(indisvalid AND indisready)
                  FROM pg_index WHERE indrelid = c.oid) AS indexes_valid,
               (SELECT count(*) FROM pg_locks
                 WHERE database = sdb.oid AND relation = c.oid
                   AND pid IS DISTINCT FROM pg_backend_pid()) AS other_locks,
               (SELECT count(*) FROM pg_stat_activity
                 WHERE datid = sdb.oid AND pid <> pg_backend_pid()
                   AND xact_start < now() - interval '1 minute') AS long_transactions
          FROM pg_class c
          JOIN pg_stat_user_tables s ON s.relid = c.oid
          JOIN pg_database sdb ON sdb.datname = current_database()
          JOIN pg_index i ON i.indrelid = c.oid
         WHERE c.oid = to_regclass('entity_change_log.entry')
           AND c.relowner = 'refraq_entity_owner'::regrole
           AND to_regclass('entity_change_log.commit_order') IS NOT NULL
           AND i.indexrelid = to_regclass('entity_change_log.change_log_entry_commit')
           AND NOT i.indisunique AND i.indnatts = 2
           AND pg_get_indexdef(i.indexrelid, 1, true) = 'entity_id'
           AND pg_get_indexdef(i.indexrelid, 2, true) = 'commit_seq'
    """)).mappings().one_or_none() or {})
    if not report or report["predicate"] not in (None, "(commit_seq IS NOT NULL)"):
        raise _Refused("unexpected Change Log schema or index, check Entity Bootstrap")
    # Allow for a second copy of the table plus index build workspace.
    report["minimum_free_bytes"] = report["total_bytes"] + report["index_bytes"]
    return report


def _snapshot(conn: Connection) -> tuple:
    rows = conn.execute(text("""
        SELECT e.entity_id, count(*), max(coalesce(e.commit_seq, m.commit_seq)),
               count(*) FILTER (WHERE e.commit_seq IS NULL AND m.commit_seq IS NULL)
          FROM entity_change_log.entry e
          LEFT JOIN entity_change_log.commit_order m USING (entity_id, xact)
         GROUP BY e.entity_id ORDER BY e.entity_id
    """)).all()
    if any(missing for _, _, _, missing in rows):
        raise _Refused("incomplete Change Log commit mappings")
    marks = conn.execute(text("""
        SELECT entity_id, xact::text, commit_seq, seq
          FROM entity_change_log.purge_mark ORDER BY entity_id
    """)).all()
    return rows, marks


def _maintain(conn: Connection, args: argparse.Namespace, database: str) -> None:
    with conn.begin():
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        conn.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
        before = _report(conn)
    print(json.dumps({"before": before}), flush=True)
    if before["database"] != database or (args.database and args.database != database):
        raise _Refused("database name mismatch")
    if not args.execute:
        return
    if before["other_locks"] or before["long_transactions"]:
        raise _Refused("drain Change Log locks and long transactions before executing")
    if args.free_bytes < before["minimum_free_bytes"]:
        raise _Refused("insufficient confirmed free space")
    if not before["indexes_valid"]:
        raise _Refused("invalid Change Log indexes")

    with conn.begin():
        conn.exec_driver_sql("SET ROLE refraq_entity_owner")
        conn.exec_driver_sql("SET lock_timeout = '2s'")
        conn.exec_driver_sql("LOCK TABLE entity_change_log.entry IN ACCESS EXCLUSIVE MODE NOWAIT")
        original = _snapshot(conn)
        if before["predicate"] is None:
            conn.exec_driver_sql("DROP INDEX entity_change_log.change_log_entry_commit")
            conn.exec_driver_sql(
                "CREATE INDEX change_log_entry_commit ON entity_change_log.entry "
                "(entity_id, commit_seq) WHERE commit_seq IS NOT NULL"
            )

    # VACUUM requires its own transaction. The site remains offline throughout.
    conn.execution_options(isolation_level="AUTOCOMMIT")
    conn.exec_driver_sql("VACUUM (FULL, ANALYZE) entity_change_log.entry")
    after = _report(conn)
    if (
        before["filenode"] == after["filenode"]
        or after["predicate"] is None
        or not after["indexes_valid"]
        or original != _snapshot(conn)
    ):
        raise _Refused("post-maintenance verification failed, keep writers offline")
    print(json.dumps({
        "after": after,
        "verified_rows": sum(row[1] for row in original[0]),
        "released_bytes": before["total_bytes"] - after["total_bytes"],
    }))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.entity.change_log_maintenance", description=__doc__
    )
    parser.add_argument("--execute", action="store_true", help="rewrite entry while offline")
    parser.add_argument("--database", help="expected entity database name")
    parser.add_argument("--backup-confirmed", action="store_true", help="confirm a verified backup")
    parser.add_argument("--free-bytes", type=int, help="verified free bytes on the database server")
    args = parser.parse_args(argv)
    if args.execute and not (args.database and args.backup_confirmed and args.free_bytes):
        parser.error("--execute requires --database, --backup-confirmed and --free-bytes")
    url = BootstrapSettings().admin_url
    if not url:
        print("ENTITY_ADMIN_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        target = make_url(url)
        if target.get_backend_name() != "postgresql" or not target.database:
            raise _Refused("expected a named PostgreSQL database")
        engine = create_engine(target)
        try:
            with engine.connect() as conn:
                _maintain(conn, args, target.database)
        finally:
            engine.dispose()
    except _Refused as exc:
        print(f"Change Log maintenance refused: {exc}", file=sys.stderr)
        return 1
    except (SQLAlchemyError, ValueError) as exc:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        print(f"Change Log maintenance failed ({state or type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
