"""Partial halfvec HNSW indexes for catalog neighbor search.

Revision ID: 0125_catalog_embeddings_hnsw
Revises: 0124_entity_access_log_query_shape

Until this revision, embedding_dim is the physical width (the store wrote
len(embedding) into both). Rows already at 1024 are not rewritten, so the
width check does not detoast them. Shorter rows are zero-padded. Wider rows
fail the upgrade. The indexes match CATALOG_EMBEDDING_WIDTH in
backend.metadata.catalog.store.sql.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0125_catalog_embeddings_hnsw"
down_revision: Union[str, None] = "0124_entity_access_log_query_shape"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_WIDTH = 1024
_MIN_PGVECTOR = (0, 8)
_INDEXES = (
    ("ix_catalog_embeddings_object_hnsw", "object"),
    ("ix_catalog_embeddings_column_hnsw", "column"),
)


def _version_tuple(raw: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in raw.split("."):
        digits: list[str] = []
        for char in piece:
            if char.isdigit():
                digits.append(char)
            else:
                break
        if not digits:
            break
        parts.append(int("".join(digits)))
    return tuple(parts)


def _version_at_least(raw: str, minimum: tuple[int, ...]) -> bool:
    return _version_tuple(raw) >= minimum


def _require_pgvector() -> None:
    found = (
        op.get_bind()
        .execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))
        .scalar()
    )
    if found is None or not _version_at_least(str(found), _MIN_PGVECTOR):
        raise RuntimeError(
            f"pgvector {found!r} is below 0.8; catalog HNSW iterative scan "
            "requires 0.8 or newer"
        )


def _reject_overwide() -> None:
    over = (
        op.get_bind()
        .execute(
            text(
                f"SELECT count(*) FROM catalog_embeddings WHERE embedding_dim > {_WIDTH}"
            )
        )
        .scalar()
    )
    if over:
        raise RuntimeError(
            f"catalog_embeddings: {over} rows are wider than {_WIDTH} "
            "and cannot use the HNSW index"
        )


def _pad_short() -> None:
    op.execute(
        f"""
        UPDATE catalog_embeddings
        SET embedding = embedding || array_fill(
            0, ARRAY[{_WIDTH} - vector_dims(embedding)]
        )::vector
        WHERE embedding_dim < {_WIDTH}
        """
    )


def _drop_invalid(name: str) -> None:
    invalid = (
        op.get_bind()
        .execute(
            text(
                """
            SELECT 1
            FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            WHERE c.relname = :name
              AND NOT i.indisvalid
            """
            ),
            {"name": name},
        )
        .scalar()
    )
    if invalid:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def _require_valid_indexes() -> None:
    names = [name for name, _kind in _INDEXES]
    listed = ", ".join(f"'{name}'" for name in names)
    rows = (
        op.get_bind()
        .execute(
            text(
                f"""
            SELECT c.relname
            FROM pg_class c
            JOIN pg_index i ON i.indexrelid = c.oid
            WHERE c.relname IN ({listed})
              AND i.indisvalid
              AND i.indisready
            """
            )
        )
        .scalars()
        .all()
    )
    missing = sorted(set(names) - set(rows))
    if missing:
        raise RuntimeError(
            "catalog embedding HNSW index is not valid: " + ", ".join(missing)
        )


def upgrade() -> None:
    _require_pgvector()
    _reject_overwide()
    _pad_short()
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET maintenance_work_mem = '4GB'")
        op.execute("SET max_parallel_maintenance_workers = 4")
        try:
            for name, kind in _INDEXES:
                _drop_invalid(name)
                op.execute(
                    f"""
                    CREATE INDEX CONCURRENTLY IF NOT EXISTS {name}
                    ON catalog_embeddings
                    USING hnsw ((embedding::halfvec({_WIDTH})) halfvec_cosine_ops)
                    WHERE kind = '{kind}'
                    """
                )
        finally:
            op.execute("RESET statement_timeout")
            op.execute("RESET maintenance_work_mem")
            op.execute("RESET max_parallel_maintenance_workers")
    _require_valid_indexes()


def downgrade() -> None:
    for name, _kind in _INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
