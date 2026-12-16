"""Commit order of Entity changes, including the pre-mapping log format.

Old entries have a unique inline commit sequence. New entries of one entity
and transaction share a commit sequence, with seq ordering its entries.
All queries take the caller's connection or compose into the authorized read.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.entity.ddl import ENTITY_CHANGE_LOG_SCHEMA, qualified_table


@dataclass(frozen=True, order=True, slots=True)
class ChangePosition:
    """Last evaluated entry, ordered by visible commit and then log sequence."""

    commit_seq: int
    seq: int


def _relation(name: str) -> str:
    return qualified_table(ENTITY_CHANGE_LOG_SCHEMA, name)


_ENTRY = _relation("entry")
_MARK = _relation("purge_mark")
_COUNTER = _relation("commit_counter")
_PENDING = _relation("commit_pending")
_ORDER = _relation("commit_order")
_NOTE = _relation("note_commit_pending")
_ASSIGN = _relation("assign_commit_seq")


def _ensure_entry_position(conn: Connection) -> None:
    """Add the transaction id, its index, and the purge-mark table.

    Existing rows receive ``xact`` 0, which sorts before every real transaction.
    Later inserts take ``pg_current_xact_id`` unless the trigger sets it.
    """
    entry = _ENTRY
    conn.exec_driver_sql(
        f"ALTER TABLE {entry} ADD COLUMN IF NOT EXISTS "
        "xact xid8 NOT NULL DEFAULT '0'::xid8"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {entry} ALTER COLUMN xact SET DEFAULT pg_current_xact_id()"
    )
    conn.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS change_log_entry_position "
        f"ON {entry} (entity_id, xact, seq)"
    )
    conn.exec_driver_sql(
        f"CREATE TABLE IF NOT EXISTS {_MARK} ("
        "entity_id text PRIMARY KEY, "
        "xact xid8 NOT NULL, "
        "seq bigint NOT NULL, "
        "commit_seq bigint"
        ")"
    )


def ensure_commit_order(conn: Connection) -> None:
    """Add commit sequences, the per-entity counter, and the assign trigger.

    Existing committed rows are numbered in ``(xact, seq)`` order. The counter
    update is part of the writing transaction, so a rollback returns the numbers.
    Legacy entries and counters are reconciled only when either structure is
    first installed; an ordinary bootstrap keeps the live counter untouched.
    """
    _ensure_entry_position(conn)
    entry = _ENTRY
    counter = _COUNTER
    pending = _PENDING
    note = _NOTE
    assign = _ASSIGN
    commit_seq_exists = bool(
        conn.execute(
            text(
                "SELECT EXISTS ("
                "SELECT 1 FROM pg_attribute "
                "WHERE attrelid = to_regclass(:entry) "
                "AND attname = 'commit_seq' AND NOT attisdropped)"
            ),
            {"entry": entry},
        ).scalar_one()
    )
    counter_exists = bool(
        conn.execute(
            text("SELECT to_regclass(:counter) IS NOT NULL"), {"counter": counter}
        ).scalar_one()
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {entry} ADD COLUMN IF NOT EXISTS commit_seq bigint"
    )
    conn.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS change_log_entry_commit "
        f"ON {entry} (entity_id, commit_seq) WHERE commit_seq IS NOT NULL"
    )
    conn.exec_driver_sql(
        f"CREATE TABLE IF NOT EXISTS {counter} ("
        "entity_id text PRIMARY KEY, "
        "last_seq bigint NOT NULL"
        ")"
    )
    conn.exec_driver_sql(
        f"CREATE TABLE IF NOT EXISTS {pending} ("
        "xact xid8 NOT NULL, "
        "entity_id text NOT NULL, "
        "PRIMARY KEY (xact, entity_id)"
        ")"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {_MARK} ADD COLUMN IF NOT EXISTS commit_seq bigint"
    )
    conn.exec_driver_sql(
        f"CREATE TABLE IF NOT EXISTS {_ORDER} ("
        "entity_id text NOT NULL, xact xid8 NOT NULL, commit_seq bigint NOT NULL, "
        "PRIMARY KEY (entity_id, xact), UNIQUE (entity_id, commit_seq))"
    )
    conn.exec_driver_sql(
        f"REVOKE ALL ON TABLE {_MARK}, {counter}, {pending}, {_ORDER} FROM PUBLIC"
    )
    conn.exec_driver_sql(_note_commit_sql(note, pending))
    conn.exec_driver_sql(_assign_commit_sql(assign, entry, counter, pending))
    conn.exec_driver_sql(
        f"CREATE OR REPLACE TRIGGER change_log_note_commit "
        f"AFTER INSERT ON {entry} "
        f"REFERENCING NEW TABLE AS new_rows "
        f"FOR EACH STATEMENT "
        f"EXECUTE FUNCTION {note}()"
    )
    conn.exec_driver_sql(
        f"DROP TRIGGER IF EXISTS change_log_assign_commit ON {pending}"
    )
    conn.exec_driver_sql(
        f"CREATE CONSTRAINT TRIGGER change_log_assign_commit "
        f"AFTER INSERT ON {pending} "
        f"DEFERRABLE INITIALLY DEFERRED "
        f"FOR EACH ROW "
        f"EXECUTE FUNCTION {assign}()"
    )
    conn.exec_driver_sql(
        f"REVOKE ALL ON FUNCTION {note}(), {assign}() FROM PUBLIC"
    )
    if not commit_seq_exists or not counter_exists:
        conn.exec_driver_sql(f"LOCK TABLE {entry} IN SHARE ROW EXCLUSIVE MODE")
        if not commit_seq_exists:
            conn.exec_driver_sql(
                "WITH numbered AS ("
                "SELECT entity_id, seq, "
                "row_number() OVER (PARTITION BY entity_id ORDER BY xact, seq) AS commit_seq "
                f"FROM {entry}) "
                f"UPDATE {entry} AS e SET commit_seq = numbered.commit_seq "
                "FROM numbered "
                "WHERE e.entity_id = numbered.entity_id AND e.seq = numbered.seq"
            )
        conn.exec_driver_sql(
            f"INSERT INTO {counter} (entity_id, last_seq) "
            f"SELECT entity_id, MAX(commit_seq) FROM ("
            f"SELECT entity_id, commit_seq FROM {entry} WHERE commit_seq IS NOT NULL "
            f"UNION ALL SELECT entity_id, commit_seq FROM {_ORDER} "
            f"UNION ALL SELECT entity_id, commit_seq FROM {_MARK} WHERE commit_seq IS NOT NULL"
            f") AS positions GROUP BY entity_id "
            f"ON CONFLICT (entity_id) DO UPDATE "
            f"SET last_seq = GREATEST({counter}.last_seq, EXCLUDED.last_seq)"
        )
    mark = _MARK
    conn.exec_driver_sql(
        f"UPDATE {mark} AS m SET commit_seq = COALESCE(("
        f"SELECT MAX(e.commit_seq) FROM {entry} AS e "
        f"WHERE e.entity_id = m.entity_id "
        f"AND (e.xact, e.seq) <= (m.xact, m.seq)"
        f"), 0) "
        f"WHERE m.commit_seq IS NULL"
    )


def _note_commit_sql(function: str, pending: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION {function}() RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $body$
BEGIN
  INSERT INTO {pending} (xact, entity_id)
  SELECT DISTINCT pg_current_xact_id(), n.entity_id
  FROM new_rows AS n
  ON CONFLICT DO NOTHING;
  RETURN NULL;
END
$body$
"""


def _assign_commit_sql(function: str, entry: str, counter: str, pending: str) -> str:
    """The first deferred event drains this transaction in a stable lock order.

    An immediate constraint can fire repeatedly. Reuse its mapping and skip
    transactions whose changes were all removed before the event fired.
    """
    return f"""
CREATE OR REPLACE FUNCTION {function}() RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $body$
DECLARE
  ent text;
  current_xact xid8 := pg_current_xact_id();
  next_seq bigint;
BEGIN
  FOR ent IN
    SELECT p.entity_id FROM {pending} AS p
    WHERE p.xact = current_xact
      AND NOT EXISTS (
        SELECT FROM {_ORDER} AS m
        WHERE m.entity_id = p.entity_id AND m.xact = current_xact
      )
      AND EXISTS (
        SELECT FROM {entry} AS e
        WHERE e.entity_id = p.entity_id AND e.xact = current_xact
          AND e.commit_seq IS NULL
      )
    ORDER BY p.entity_id
  LOOP
    INSERT INTO {counter} AS c (entity_id, last_seq)
    VALUES (ent, 1)
    ON CONFLICT (entity_id) DO UPDATE SET last_seq = c.last_seq + 1
    RETURNING last_seq INTO next_seq;

    INSERT INTO {_ORDER} (entity_id, xact, commit_seq)
    VALUES (ent, current_xact, next_seq);
  END LOOP;

  DELETE FROM {pending} WHERE xact = current_xact;
  RETURN NULL;
END
$body$
"""


def read_purge_mark(conn: Connection, entity_id: str) -> tuple[int, int] | None:
    """Greatest deleted ``(commit_seq, seq)`` for this entity, or none."""
    row = (
        conn.execute(
            text(
                "SELECT commit_seq, seq "
                f"FROM {_MARK} WHERE entity_id = :entity_id"
            ),
            {"entity_id": entity_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["commit_seq"] is None:
        return None
    return int(row["commit_seq"]), int(row["seq"])


def candidate_page(
    params: dict[str, Any],
    *,
    entity_id: str,
    after: ChangePosition | None,
    bound_commit: int,
    page_limit: int,
) -> str:
    """Candidate CTEs for all projections, including one lookahead key.

    Seek inside the resume transaction only. A later commit can have smaller
    entry sequences. Limit before loading images or applying visibility.
    """
    if page_limit < 1:
        raise ValueError("page_limit must be at least 1")
    params.update(
        entity_id=entity_id,
        bound_commit=bound_commit,
        after_commit=after.commit_seq if after else 0,
        after_seq=after.seq if after else 0,
        page_limit=page_limit,
        fetch_limit=page_limit + 1,
    )
    return f"""
    WITH legacy AS MATERIALIZED (
        SELECT commit_seq, seq FROM {_ENTRY}
        WHERE entity_id = :entity_id AND commit_seq IS NOT NULL
          AND commit_seq > :after_commit AND commit_seq <= :bound_commit
        ORDER BY commit_seq LIMIT :fetch_limit
    ), mapped AS (
        SELECT m.commit_seq, next_entry.seq
        FROM (
            SELECT entity_id, xact, commit_seq FROM {_ORDER}
            WHERE entity_id = :entity_id
              AND commit_seq BETWEEN :after_commit AND :bound_commit
            ORDER BY commit_seq
            LIMIT (:fetch_limit + 1)
        ) m
        CROSS JOIN LATERAL (
            SELECT e.seq FROM {_ENTRY} e
            WHERE e.entity_id = m.entity_id AND e.xact = m.xact
              AND e.seq > CASE WHEN m.commit_seq = :after_commit THEN :after_seq ELSE 0 END
            ORDER BY e.seq LIMIT :fetch_limit
        ) next_entry
        ORDER BY m.commit_seq, next_entry.seq
        LIMIT (:fetch_limit - (SELECT count(*) FROM legacy))
    ), page_keys AS (
        SELECT * FROM legacy UNION ALL SELECT * FROM mapped
    ), numbered AS (
        SELECT row_number() OVER (ORDER BY commit_seq, seq) AS rn, commit_seq, seq
        FROM page_keys
    ), fetched AS (
        SELECT k.rn, e.entity_id, e.physical_table, e.operation, k.seq, e.occurred_at,
               e.source, e.subject, e.image, k.commit_seq
        FROM numbered k
        LEFT JOIN LATERAL (
            SELECT * FROM {_ENTRY} e
            WHERE k.rn <= :page_limit AND e.entity_id = :entity_id AND e.seq = k.seq
            LIMIT 1
        ) e ON true
    ),
    """


def capture_bounds(conn: Connection, entity_ids: Sequence[str]) -> dict[str, int]:
    """Seek both index tails. A purged stream has bound zero despite its counter."""
    rows = conn.execute(
        text(f"""
            SELECT ids.entity_id, COALESCE(GREATEST(
              (SELECT commit_seq FROM {_ENTRY}
               WHERE entity_id = ids.entity_id AND commit_seq IS NOT NULL
               ORDER BY commit_seq DESC LIMIT 1),
              (SELECT commit_seq FROM {_ORDER}
               WHERE entity_id = ids.entity_id ORDER BY commit_seq DESC LIMIT 1)
            ), 0)
            FROM unnest(CAST(:ids AS text[])) AS ids(entity_id)
        """),
        {"ids": list(entity_ids)},
    )
    return {str(entity_id): int(bound) for entity_id, bound in rows}


def partial_positions(
    conn: Connection, cursors: Collection[tuple[str, ChangePosition]]
) -> set[tuple[str, ChangePosition]]:
    """Find cursors with an unread suffix in the same mapped commit."""
    if not cursors:
        return set()
    rows = conn.execute(
        text(f"""
            SELECT p.entity_id, p.commit_seq, p.seq
            FROM unnest(CAST(:entities AS text[]), CAST(:commits AS bigint[]),
                        CAST(:seqs AS bigint[])) AS p(entity_id, commit_seq, seq)
            JOIN {_ORDER} m USING (entity_id, commit_seq)
            WHERE EXISTS (
                SELECT FROM {_ENTRY} e WHERE e.entity_id = m.entity_id
                AND e.xact = m.xact AND e.seq > p.seq
            )
        """),
        {
            "entities": [key for key, _ in cursors],
            "commits": [pos.commit_seq for _, pos in cursors],
            "seqs": [pos.seq for _, pos in cursors],
        },
    )
    return {(key, ChangePosition(commit, seq)) for key, commit, seq in rows}


def purge_entries(conn: Connection, entity_id: str, cutoff: datetime | None = None) -> None:
    """Raise the watermark atomically and retire only fully deleted mappings.

    Sibling CTEs see the pre-delete snapshot. A survivor must be outside the
    deletion window. Entity writes share a transaction timestamp, but some
    historical cohorts can be only partially expired.
    """
    expired = "AND occurred_at < :cutoff" if cutoff is not None else ""
    survivor = (
        f"""AND NOT EXISTS (
            SELECT FROM {_ENTRY} e WHERE e.entity_id = m.entity_id
            AND e.xact = m.xact AND e.occurred_at >= :cutoff
        )""" if cutoff is not None else ""
    )
    conn.execute(
        text(f"""
            WITH deleted AS (
                DELETE FROM {_ENTRY} WHERE entity_id = :entity_id {expired}
                RETURNING xact, seq, commit_seq
            ), affected AS (
                SELECT xact, max(seq) AS seq FROM deleted
                WHERE commit_seq IS NULL GROUP BY xact
            ), retired AS (
                DELETE FROM {_ORDER} m USING affected a
                WHERE m.entity_id = :entity_id AND m.xact = a.xact {survivor}
            ), top AS (
                SELECT xact, seq, commit_seq FROM deleted WHERE commit_seq IS NOT NULL
                UNION ALL
                SELECT a.xact, a.seq, m.commit_seq FROM affected a
                JOIN {_ORDER} m ON m.entity_id = :entity_id AND m.xact = a.xact
                ORDER BY commit_seq DESC, seq DESC LIMIT 1
            )
            INSERT INTO {_MARK} AS mark (entity_id, xact, seq, commit_seq)
            SELECT :entity_id, xact, seq, commit_seq FROM top
            ON CONFLICT (entity_id) DO UPDATE SET
                xact = EXCLUDED.xact, seq = EXCLUDED.seq, commit_seq = EXCLUDED.commit_seq
            WHERE mark.commit_seq IS NULL
               OR (EXCLUDED.commit_seq, EXCLUDED.seq) > (mark.commit_seq, mark.seq)
        """),
        {"entity_id": entity_id, "cutoff": cutoff},
    )


def map_legacy_cursor(
    conn: Connection, entity_id: str, xact: int, seq: int
) -> tuple[int, int]:
    """Map one stored ``(xact, seq)`` cursor onto ``(commit_seq, seq)``.

    A row that is still present keeps its own commit sequence. A cursor strictly
    behind the purge mark stays strictly behind that mark's commit sequence. A
    cursor on the mark lands on the mark. Anything else lands on the latest
    surviving commit sequence at or before the old position, or ``(0, 0)``.
    """
    params = {"entity_id": entity_id, "xact": int(xact), "seq": int(seq)}
    found = (
        conn.execute(
            text(
                "SELECT COALESCE(e.commit_seq, m.commit_seq) AS commit_seq, e.seq "
                f"FROM {_ENTRY} e LEFT JOIN {_ORDER} m USING (entity_id, xact) "
                "WHERE e.entity_id = :entity_id "
                "AND e.xact = CAST(:xact AS text)::xid8 AND e.seq = :seq"
            ),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if found is not None and found["commit_seq"] is not None:
        return int(found["commit_seq"]), int(found["seq"])
    mark = (
        conn.execute(
            text(
                "SELECT commit_seq, seq, "
                "(xact, seq) > (CAST(:xact AS text)::xid8, CAST(:seq AS bigint)) "
                "AS behind, "
                "(xact, seq) = (CAST(:xact AS text)::xid8, CAST(:seq AS bigint)) "
                "AS same "
                f"FROM {_MARK} WHERE entity_id = :entity_id"
            ),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if mark is not None and mark["commit_seq"] is not None:
        if mark["behind"]:
            return int(mark["commit_seq"]), int(mark["seq"]) - 1
        if mark["same"]:
            return int(mark["commit_seq"]), int(mark["seq"])
    survivor = (
        conn.execute(
            text(
                "SELECT COALESCE(e.commit_seq, m.commit_seq) AS commit_seq, e.seq "
                f"FROM {_ENTRY} e LEFT JOIN {_ORDER} m USING (entity_id, xact) "
                "WHERE e.entity_id = :entity_id AND (e.xact, e.seq) <= "
                "(CAST(:xact AS text)::xid8, CAST(:seq AS bigint)) "
                "AND COALESCE(e.commit_seq, m.commit_seq) IS NOT NULL "
                "ORDER BY commit_seq DESC, e.seq DESC LIMIT 1"
            ),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if survivor is None:
        return (0, 0)
    return int(survivor["commit_seq"]), int(survivor["seq"])
