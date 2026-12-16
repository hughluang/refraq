"""Entity Table port: Recording for memory and test binds; Postgres when persistent."""

from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol

from sqlalchemy import Connection, text

from backend.core.config import get_settings, require_entity_database_url
from backend.entity.ddl import (
    ENTITY_ACCESS_SCHEMA,
    ENTITY_EXPOSURE_SCHEMA,
    comment_table_sql,
    create_table_statements,
    create_view_sql,
    ident,
    drop_view_sql,
    qualified_table,
    view_security_statements,
)
from backend.entity.entity_db import get_entity_engine
from backend.entity.records import AttributeRecord

logger = logging.getLogger(__name__)

_PG_CONN: ContextVar[object | None] = ContextVar("entity_pg_ddl_conn", default=None)

__all__ = [
    "EntityTableHasRows",
    "EntityTableNameConflict",
    "EntityTablePort",
    "PostgresEntityTablePort",
    "RecordingEntityTablePort",
    "bind_entity_table_port",
    "get_entity_table_port",
    "reset_entity_table_port",
]


class EntityTablePort(Protocol):
    def table_exists(self, schema: str, table: str) -> bool: ...

    def drop_table(self, schema: str, table: str) -> None: ...

    def drop_head(self, schema: str, table: str, view: str) -> None: ...

    def create_physical_table(
        self,
        schema: str,
        table: str,
        attributes: list[AttributeRecord],
        *,
        comment: str | None = None,
    ) -> None: ...

    def swap_stem_view(
        self,
        schema: str,
        stem: str,
        *,
        physical: str,
        expected_target: str | None,
    ) -> None: ...

    def drop_stem_view(self, schema: str, stem: str) -> None: ...

    def revert_physical_table(self, schema: str, table: str) -> None: ...

    def execute_ddl(self, statements: list[str]) -> None: ...

    def analyze_table(self, schema: str, table: str) -> None: ...

    def drop_retired_table(self, schema: str, table: str) -> None: ...

    def ddl_transaction(self) -> Iterator[Connection | None]: ...

    def copy_rows(self, schema: str, source: str, target: str, columns: list[str]) -> None: ...

    def probe_ready(self) -> bool: ...

    def estimate_table_rows(self, schema: str, tables: Sequence[str]) -> dict[str, int]: ...


class RecordingEntityTablePort:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self._tables: dict[tuple[str, str], dict[str, AttributeRecord]] = {}
        self._views: dict[tuple[str, str], str] = {}
        self._row_counts: dict[tuple[str, str], int] = {}
        self._analyzed: dict[tuple[str, str], bool] = {}
        self._lock = threading.RLock()

    def table_exists(self, schema: str, table: str) -> bool:
        with self._lock:
            return (schema, table) in self._tables

    def copy_rows(self, schema: str, source: str, target: str, columns: list[str]) -> None:
        with self._lock:
            self._row_counts[schema, target] = self._row_counts[schema, source]
            self.statements.append(_copy_sql(schema, source, target, columns))

    def drop_table(self, schema: str, table: str) -> None:
        sql = f"DROP TABLE {qualified_table(schema, table)}"
        with self._lock:
            self._refuse_occupied(schema, table)
            self.statements.append(sql)
            self._forget_table(schema, table)

    def drop_head(self, schema: str, table: str, view: str) -> None:
        with self._lock:
            self._refuse_occupied(schema, table)
            self.statements.append(drop_view_sql(schema, view))
            self._views.pop((schema, view), None)
            self.statements.append(f"DROP TABLE {qualified_table(schema, table)}")
            self._forget_table(schema, table)

    def _refuse_occupied(self, schema: str, table: str) -> None:
        if self._row_counts.get((schema, table), 0) > 0:
            raise EntityTableHasRows(qualified_table(schema, table))

    def _forget_table(self, schema: str, table: str) -> None:
        key = (schema, table)
        self._tables.pop(key, None)
        self._row_counts.pop(key, None)
        self._analyzed.pop(key, None)

    def create_physical_table(
        self,
        schema: str,
        table: str,
        attributes: list[AttributeRecord],
        *,
        comment: str | None = None,
    ) -> None:
        with self._lock:
            if (schema, table) in self._tables or (schema, table) in self._views:
                raise EntityTableNameConflict(table)
            statements = create_table_statements(schema, table, attributes)
            if comment is not None:
                statements.append(comment_table_sql(schema, table, comment))
            self.statements.extend(statements)
            key = (schema, table)
            self._tables[key] = {attr.name: attr for attr in attributes}
            self._row_counts[key] = 0
            self._analyzed[key] = False

    def swap_stem_view(
        self,
        schema: str,
        stem: str,
        *,
        physical: str,
        expected_target: str | None,
    ) -> None:
        with self._lock:
            if (schema, stem) in self._tables:
                raise EntityTableNameConflict(stem)
            current = self._views.get((schema, stem))
            if current != expected_target:
                raise EntityTableNameConflict(stem)
            if current is not None:
                self.statements.append(drop_view_sql(schema, stem))
            self.statements.append(create_view_sql(schema, stem, physical))
            self.statements.extend(view_security_statements(schema, stem))
            self._views[(schema, stem)] = physical

    def drop_stem_view(self, schema: str, stem: str) -> None:
        with self._lock:
            self.statements.append(drop_view_sql(schema, stem))
            self._views.pop((schema, stem), None)

    def revert_physical_table(self, schema: str, table: str) -> None:
        with self._lock:
            if (schema, table) not in self._tables:
                return
            self.statements.append(f"DROP TABLE {qualified_table(schema, table)}")
            self._forget_table(schema, table)

    def seed_table_rows(
        self, schema: str, table: str, count: int, *, analyzed: bool = False
    ) -> None:
        """Test mutator. The relation must already exist as a physical table."""
        key = (schema, table)
        with self._lock:
            if key not in self._tables:
                raise KeyError(table)
            self._row_counts[key] = count
            self._analyzed[key] = analyzed

    def probe_ready(self) -> bool:
        return True

    def estimate_table_rows(self, schema: str, tables: Sequence[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        with self._lock:
            for table in tables:
                key = (schema, table)
                if key not in self._tables or not self._analyzed.get(key, False):
                    continue
                out[table] = self._row_counts.get(key, 0)
        return out

    def execute_ddl(self, statements: list[str]) -> None:
        with self._lock:
            self.statements.extend(statements)

    def analyze_table(self, schema: str, table: str) -> None:
        key = (schema, table)
        with self._lock:
            if key not in self._tables:
                raise EntityTableNameConflict(table)
            self._analyzed[key] = True
            self.statements.append(f"ANALYZE {qualified_table(schema, table)}")

    def drop_retired_table(self, schema: str, table: str) -> None:
        key = (schema, table)
        with self._lock:
            if any(target == table for (_schema, _stem), target in self._views.items()):
                raise EntityTableNameConflict(table)
            self._tables.pop(key, None)
            self._row_counts.pop(key, None)
            self._analyzed.pop(key, None)
            self.statements.append(f"DROP TABLE {qualified_table(schema, table)}")

    @contextmanager
    def ddl_transaction(self) -> Iterator[None]:
        """One critical section. A failure restores tables, views, and statements."""
        with self._lock:
            tables = copy.deepcopy(self._tables)
            views = copy.deepcopy(self._views)
            statements = list(self.statements)
            counts = dict(self._row_counts)
            analyzed = dict(self._analyzed)
            try:
                yield
            except Exception:
                self._tables.clear()
                self._tables.update(tables)
                self._views.clear()
                self._views.update(views)
                self.statements[:] = statements
                self._row_counts.clear()
                self._row_counts.update(counts)
                self._analyzed.clear()
                self._analyzed.update(analyzed)
                raise


class PostgresEntityTablePort:
    def copy_rows(self, schema: str, source: str, target: str, columns: list[str]) -> None:
        src = qualified_table(schema, source)
        dst = qualified_table(schema, target)
        def copy_and_verify(conn: Connection) -> None:
            conn.exec_driver_sql(f"LOCK TABLE {src} IN SHARE MODE")
            conn.exec_driver_sql(_copy_sql(schema, source, target, columns))
            differences = " OR ".join(
                f"s.{ident(name)} IS DISTINCT FROM d.{ident(name)}" for name in columns
            )
            mismatch = conn.exec_driver_sql(
                f"SELECT EXISTS (SELECT 1 FROM {src} s FULL JOIN {dst} d USING (row_id) "
                f"WHERE s.row_id IS NULL OR d.row_id IS NULL OR {differences})"
            ).scalar_one()
            if mismatch:
                raise RuntimeError("Projected rows differ from the previous Entity Table")
            conn.execute(text(
                "SELECT setval(pg_get_serial_sequence(:target, 'row_id'), "
                f"COALESCE(max(row_id), 1), max(row_id) IS NOT NULL) FROM {dst}"
            ), {"target": dst})
        self._run(copy_and_verify)

    def table_exists(self, schema: str, table: str) -> bool:
        engine = get_entity_engine()
        with engine.connect() as conn:
            return _relation_kind(conn, schema, table) == "r"

    def drop_table(self, schema: str, table: str) -> None:
        engine = get_entity_engine()
        q = qualified_table(schema, table)
        with engine.begin() as conn:
            _drop_empty_table(conn, q)

    def drop_head(self, schema: str, table: str, view: str) -> None:
        engine = get_entity_engine()
        with engine.begin() as conn:
            qualified = qualified_table(schema, table)
            is_table = _relation_kind(conn, schema, table) == "r"
            if is_table:
                _lock_and_assert_empty(conn, qualified)
                for name in _profile_views_on_table(conn, schema, table):
                    conn.execute(text(drop_view_sql(ENTITY_EXPOSURE_SCHEMA, f"{name}__gate")))
                    conn.execute(text(drop_view_sql(ENTITY_EXPOSURE_SCHEMA, name)))
                    conn.execute(text(drop_view_sql(ENTITY_ACCESS_SCHEMA, name)))
            if _relation_kind(conn, schema, view) == "v":
                conn.execute(text(drop_view_sql(schema, view)))
            if is_table:
                conn.execute(text(f"DROP TABLE {qualified}"))  # type: ignore[union-attr]

    def create_physical_table(
        self,
        schema: str,
        table: str,
        attributes: list[AttributeRecord],
        *,
        comment: str | None = None,
    ) -> None:
        statements = create_table_statements(schema, table, attributes)
        if comment is not None:
            statements.append(comment_table_sql(schema, table, comment))

        def write(conn: object) -> None:
            if _relation_kind(conn, schema, table) is not None:
                raise EntityTableNameConflict(table)
            for sql in statements:
                conn.execute(text(sql))  # type: ignore[union-attr]

        self._run(write)

    def swap_stem_view(
        self,
        schema: str,
        stem: str,
        *,
        physical: str,
        expected_target: str | None,
    ) -> None:
        def write(conn: object) -> None:
            kind = _relation_kind(conn, schema, stem)
            if expected_target is None:
                if kind is not None:
                    raise EntityTableNameConflict(stem)
            else:
                if kind != "v" or view_base_table(conn, schema, stem) != expected_target:
                    raise EntityTableNameConflict(stem)
                conn.execute(text(drop_view_sql(schema, stem)))  # type: ignore[union-attr]
            conn.execute(text(create_view_sql(schema, stem, physical)))  # type: ignore[union-attr]
            for sql in view_security_statements(schema, stem):
                conn.execute(text(sql))  # type: ignore[union-attr]

        self._run(write)

    def execute_ddl(self, statements: list[str]) -> None:
        def write(conn: object) -> None:
            for sql in statements:
                conn.execute(text(sql))  # type: ignore[union-attr]

        self._run(write)

    def analyze_table(self, schema: str, table: str) -> None:
        qualified = qualified_table(schema, table)

        def write(conn: object) -> None:
            conn.execute(text(f"ANALYZE {qualified}"))  # type: ignore[union-attr]

        self._run(write)

    def drop_retired_table(self, schema: str, table: str) -> None:
        """Drop a retired physical table even when it has rows.

        Refuses when a stem view or a profile view still reads the table.
        """
        engine = get_entity_engine()
        with engine.begin() as conn:
            if _view_depends_on(conn, schema, table):
                raise EntityTableNameConflict(table)
            qualified = qualified_table(schema, table)
            conn.execute(text(f"DROP TABLE IF EXISTS {qualified}"))

    @contextmanager
    def ddl_transaction(self) -> Iterator[Connection]:
        """Join table create, stem swap, and profile views on one connection."""
        engine = get_entity_engine()
        with engine.begin() as conn:
            token = _PG_CONN.set(conn)
            try:
                yield conn
            finally:
                _PG_CONN.reset(token)

    def _run(self, write) -> None:
        joined = _PG_CONN.get()
        if joined is not None:
            write(joined)
            return
        engine = get_entity_engine()
        with engine.begin() as conn:
            write(conn)

    def drop_stem_view(self, schema: str, stem: str) -> None:
        engine = get_entity_engine()
        with engine.begin() as conn:
            conn.execute(text(drop_view_sql(schema, stem)))

    def revert_physical_table(self, schema: str, table: str) -> None:
        engine = get_entity_engine()
        q = qualified_table(schema, table)
        with engine.begin() as conn:
            if _relation_kind(conn, schema, table) != "r":
                return
            _drop_empty_table(conn, q)

    def probe_ready(self) -> bool:
        try:
            with get_entity_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            from backend.entity.maintenance import schedule_analyze_backfill

            schedule_analyze_backfill()
            return True
        except Exception:  # noqa: BLE001
            return False

    def estimate_table_rows(self, schema: str, tables: Sequence[str]) -> dict[str, int]:
        """Owner-pool reltuples. Unanalyzed tables are ANALYZE'd, then reread.

        Missing relations and estimates that stay negative are omitted.
        """
        names = list(dict.fromkeys(tables))
        if not names:
            return {}
        engine = get_entity_engine()
        found = _reltuples(engine, schema, names)
        pending = [name for name, est in found.items() if est < 0]
        if pending:
            _analyze_tables(engine, schema, pending)
            found = _reltuples(engine, schema, names)
        return {name: int(est) for name, est in found.items() if est >= 0}


def _copy_sql(schema: str, source: str, target: str, columns: list[str]) -> str:
    fields = ", ".join(ident(name) for name in ["row_id", *columns])
    return (f"INSERT INTO {qualified_table(schema, target)} ({fields}) "
            f"SELECT {fields} FROM {qualified_table(schema, source)}")


def _lock_and_assert_empty(conn: object, qualified: str) -> None:
    """Hold the table exclusively, then read emptiness on that same snapshot.

    ACCESS EXCLUSIVE waits out writers. Under READ COMMITTED the following
    SELECT sees the rows those writers committed, so a drop cannot land
    between the check and DROP TABLE.
    """
    conn.execute(text(f"LOCK TABLE {qualified} IN ACCESS EXCLUSIVE MODE"))  # type: ignore[union-attr]
    nonempty = bool(
        conn.execute(  # type: ignore[union-attr]
            text(f"SELECT EXISTS (SELECT 1 FROM {qualified})")
        ).scalar()
    )
    if nonempty:
        raise EntityTableHasRows(qualified)


def _view_depends_on(conn: object, schema: str, table: str) -> bool:
    found = conn.execute(  # type: ignore[union-attr]
        text(
            "SELECT 1 "
            "FROM pg_depend dep "
            "JOIN pg_rewrite rule ON rule.oid = dep.objid "
            "JOIN pg_class view_rel ON view_rel.oid = rule.ev_class "
            "JOIN pg_namespace view_ns ON view_ns.oid = view_rel.relnamespace "
            "JOIN pg_class table_rel ON table_rel.oid = dep.refobjid "
            "JOIN pg_namespace table_ns ON table_ns.oid = table_rel.relnamespace "
            "WHERE dep.classid = 'pg_rewrite'::regclass "
            "AND dep.refclassid = 'pg_class'::regclass "
            "AND table_ns.nspname = :schema "
            "AND table_rel.relname = :table "
            "AND view_rel.relkind = 'v' "
            "AND view_ns.nspname IN (:schema, :access_schema) "
            "AND view_rel.oid <> table_rel.oid "
            "LIMIT 1"
        ),
        {"schema": schema, "table": table, "access_schema": ENTITY_ACCESS_SCHEMA},
    ).scalar()
    return found is not None


def _profile_views_on_table(conn: object, schema: str, table: str) -> list[str]:
    """Profile views in ``entity_access`` whose query names this physical table.

    Names only. The caller drops each view without ``CASCADE``.
    """
    rows = conn.execute(  # type: ignore[union-attr]
        text(
            "SELECT DISTINCT view_rel.relname "
            "FROM pg_depend dep "
            "JOIN pg_rewrite rule ON rule.oid = dep.objid "
            "JOIN pg_class view_rel ON view_rel.oid = rule.ev_class "
            "JOIN pg_namespace view_ns ON view_ns.oid = view_rel.relnamespace "
            "JOIN pg_class table_rel ON table_rel.oid = dep.refobjid "
            "JOIN pg_namespace table_ns ON table_ns.oid = table_rel.relnamespace "
            "WHERE dep.classid = 'pg_rewrite'::regclass "
            "AND dep.refclassid = 'pg_class'::regclass "
            "AND table_ns.nspname = :schema "
            "AND table_rel.relname = :table "
            "AND view_rel.relkind = 'v' "
            "AND view_ns.nspname = :access_schema "
            "AND view_rel.oid <> table_rel.oid "
            "ORDER BY view_rel.relname"
        ),
        {"schema": schema, "table": table, "access_schema": ENTITY_ACCESS_SCHEMA},
    )
    return [str(name) for name in rows.scalars()]


def _drop_empty_table(conn: object, qualified: str) -> None:
    _lock_and_assert_empty(conn, qualified)
    conn.execute(text(f"DROP TABLE {qualified}"))  # type: ignore[union-attr]


def _relation_kind(conn: object, schema: str, name: str) -> str | None:
    kind = conn.execute(  # type: ignore[union-attr]
        text(
            "SELECT c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :schema AND c.relname = :name"
        ),
        {"schema": schema, "name": name},
    ).scalar()
    if kind is None:
        return None
    return str(kind)


def view_base_table(conn: object, schema: str, view: str) -> str | None:
    name = conn.execute(  # type: ignore[union-attr]
        text(
            "SELECT ref.relname "
            "FROM pg_class v "
            "JOIN pg_namespace n ON n.oid = v.relnamespace "
            "JOIN pg_rewrite rw ON rw.ev_class = v.oid "
            "JOIN pg_depend d ON d.objid = rw.oid AND d.deptype = 'n' "
            "AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass "
            "JOIN pg_class ref ON ref.oid = d.refobjid AND ref.relkind = 'r' "
            "WHERE n.nspname = :schema AND ref.relnamespace = n.oid "
            "AND v.relname = :view AND ref.oid <> v.oid"
        ),
        {"schema": schema, "view": view},
    ).scalar()
    if name is None:
        return None
    return str(name)


def _reltuples(engine: object, schema: str, names: Sequence[str]) -> dict[str, float]:
    wanted = set(names)
    with engine.connect() as conn:  # type: ignore[attr-defined]
        rows = conn.execute(
            text(
                "SELECT c.relname, c.reltuples "
                "FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relkind = 'r'"
            ),
            {"schema": schema},
        ).fetchall()
    return {str(name): float(est) for name, est in rows if str(name) in wanted}


def _analyze_tables(engine: object, schema: str, names: Sequence[str]) -> None:
    """Sampling ANALYZE on the owner connection. A timeout skips that table."""
    raw = engine.raw_connection()  # type: ignore[attr-defined]
    prev_autocommit = raw.autocommit
    try:
        raw.autocommit = True
        cursor = raw.cursor()
        try:
            cursor.execute("SET lock_timeout = '2s'")
            cursor.execute("SET statement_timeout = '15s'")
            for name in names:
                try:
                    cursor.execute(f"ANALYZE {qualified_table(schema, name)}")
                except Exception:
                    logger.warning(
                        "entity table analyze skipped schema=%s table=%s",
                        schema,
                        name,
                        exc_info=True,
                    )
                    continue
        finally:
            try:
                cursor.execute("RESET lock_timeout")
                cursor.execute("RESET statement_timeout")
            except Exception:  # noqa: BLE001
                raw.invalidate()
            finally:
                cursor.close()
    finally:
        try:
            raw.autocommit = prev_autocommit
        except Exception:  # noqa: BLE001
            pass
        raw.close()


class EntityTableHasRows(Exception):
    """Raised when a drop finds rows while holding the table exclusively."""

    def __init__(self, table: str) -> None:
        super().__init__(table)
        self.table = table


class EntityTableNameConflict(Exception):
    """Raised when publish would occupy a name already present in the schema."""

    def __init__(self, table: str) -> None:
        super().__init__(table)
        self.table = table


_bound: EntityTablePort | None = None
_recording: RecordingEntityTablePort | None = None
_lock = threading.Lock()


def bind_entity_table_port(port: EntityTablePort) -> None:
    global _bound
    _bound = port


def get_entity_table_port() -> EntityTablePort:
    if _bound is not None:
        return _bound
    settings = get_settings()
    if settings.store_backend == "memory":
        return _recording_port()
    require_entity_database_url(settings.entity_database_url)
    return PostgresEntityTablePort()


def _recording_port() -> RecordingEntityTablePort:
    global _recording
    with _lock:
        if _recording is None:
            _recording = RecordingEntityTablePort()
        return _recording


def reset_entity_table_port() -> None:
    global _bound, _recording
    _bound = None
    with _lock:
        _recording = None
