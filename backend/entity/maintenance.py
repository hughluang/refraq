"""Table statistics that publish and health checks keep current."""

from __future__ import annotations

import logging
import threading

from sqlalchemy import text

from backend.entity.ddl import ENTITY_DATA_SCHEMA, qualified_table
from backend.entity.entity_db import get_entity_engine

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()


def schedule_analyze_backfill() -> None:
    """Start one daemon per process. A failed analyze must not fail readiness."""
    global _started
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(
        target=_safe_backfill, name="entity-analyze-backfill", daemon=True
    ).start()


def _safe_backfill() -> None:
    try:
        analyze_unanalyzed_tables()
    except Exception:  # noqa: BLE001
        logger.exception("entity analyze backfill failed")


def analyze_unanalyzed_tables() -> int:
    """ANALYZE entity tables that have never been analyzed."""
    engine = get_entity_engine()
    with engine.connect() as conn:
        names = [
            str(name)
            for name in conn.execute(
                text(
                    "SELECT c.relname "
                    "FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid "
                    "WHERE n.nspname = :schema AND c.relkind = 'r' "
                    "AND s.last_analyze IS NULL AND s.last_autoanalyze IS NULL "
                    "ORDER BY c.relname"
                ),
                {"schema": ENTITY_DATA_SCHEMA},
            ).scalars()
        ]
    done = 0
    for name in names:
        qualified = qualified_table(ENTITY_DATA_SCHEMA, name)
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ANALYZE {qualified}"))
            done += 1
        except Exception:  # noqa: BLE001
            logger.exception("ANALYZE %s failed", name)
    return done
