"""Index the latest retained successful Entity write per Entity."""

from alembic import op
from sqlalchemy import text

revision = "0129_entity_last_write"
down_revision = "0128_entity_access_unchanged"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_entity_access_logs_last_write"


def _index_status() -> tuple[bool, bool] | None:
    row = (
        op.get_bind()
        .execute(
            text(
                """
            SELECT i.indisvalid, i.indisready
            FROM pg_index i
            JOIN pg_class idx ON idx.oid = i.indexrelid
            JOIN pg_class tbl ON tbl.oid = i.indrelid
            JOIN pg_namespace ns ON ns.oid = tbl.relnamespace
            WHERE idx.relname = :index_name
              AND tbl.relname = 'entity_access_logs'
              AND ns.nspname = current_schema()
            """
            ),
            {"index_name": _INDEX_NAME},
        )
        .first()
    )
    if row is None:
        return None
    return bool(row.indisvalid), bool(row.indisready)


def _require_valid_index() -> None:
    status = _index_status()
    if status != (True, True):
        raise RuntimeError(
            f"{_INDEX_NAME} on entity_access_logs is missing or not valid and ready"
        )


def upgrade() -> None:
    status = _index_status()
    with op.get_context().autocommit_block():
        if status is not None and status != (True, True):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX_NAME}")
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX_NAME}
            ON entity_access_logs (entity_id, created_at DESC)
            WHERE outcome_code = 'ok'
              AND verb IN (
                'channel-write', 'create', 'create-many',
                'update', 'update-where', 'upsert',
                'delete', 'delete-where'
              )
              AND (
                row_count > 0
                OR (verb = 'channel-write' AND unchanged_rows > 0)
              )
            """
        )
    _require_valid_index()


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX_NAME}")
