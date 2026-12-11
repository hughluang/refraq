"""SQL CatalogStore persistence adapter."""

from __future__ import annotations

from backend.core.time import utc_now
import json
from collections.abc import Sequence
from contextlib import contextmanager, nullcontext
from datetime import datetime
from typing import Any, Iterator

from sqlalchemy import and_, bindparam, case, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, defer, noload, selectinload

from backend.core.db import get_session_factory, session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page
from backend.metadata.catalog.identity import (
    _recompute_column_locator,
    _recompute_object_locator,
)
from backend.metadata.catalog.records import (
    CatalogColumnRecord,
    CatalogForeignKeyRecord,
    CatalogIndexRecord,
    CatalogJoinRecord,
    CatalogObjectRecord,
    UNSET,
)
from backend.metadata.catalog.list_query import list_object_sql_filters
from backend.metadata.catalog.structure_merge import StructureRefreshPlan
from backend.metadata.catalog.join_pair import Inserted, Occupied, apply_insert_join
from backend.metadata.catalog.structure_persist import (
    apply_join_detection_plan,
    apply_structure_plan,
)
from backend.metadata.structure_diffs.store import (
    StructureDiffRecord,
    get_structure_diff_store,
)
from backend.metadata.catalog.join_changes import (
    CatalogJoinChangeRecord,
    join_change_for_amend,
    join_change_for_rejection_toggle,
)
from backend.metadata.join_detection_jobs.reconcile import JoinDetectionPlan
from backend.metadata.catalog.embedding import CatalogEmbeddingRecord
from backend.metadata.catalog.records import new_embedding_id
from backend.metadata.catalog.semantics_changes import CatalogSemanticsChangeRecord
from backend.metadata.models import (
    CatalogColumnRow,
    CatalogEmbeddingRow,
    CatalogForeignKeyRow,
    CatalogIndexRow,
    CatalogJoinChangeRow,
    CatalogJoinRow,
    CatalogObjectRow,
    CatalogSemanticsChangeRow,
)


def _dumps_json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value)


def _loads_json(raw: str | None) -> Any:
    if raw is None:
        return None
    return json.loads(raw)


# Physical width of catalog_embeddings.embedding and of the halfvec HNSW
# indexes (migration 0125). Matches EMBEDDING_OUTPUT_DIM. Zero-padding to
# this width does not change cosine distance. embedding_dim keeps the
# source width so two spaces still do not compare.
CATALOG_EMBEDDING_WIDTH = 1024
# Scoped neighbor search scores exactly while the scope is at or below
# this many rows (about 40 MiB of 1024-d vectors). Above it, search uses
# the HNSW index. Unscoped search always uses the index.
EXACT_SCOPE_CAP = 10_000
NEIGHBOR_CANDIDATE_MULTIPLIER = 4
# Index tuples an ANN scan may visit. Greater than EXACT_SCOPE_CAP so a
# scope just above the exact cutoff still walks farther than that cutoff
# would have read, and the walk stays capped no matter how large the
# catalog is.
HNSW_MAX_SCAN_TUPLES = 50_000
HNSW_INDEX_NAMES = {
    "object": "ix_catalog_embeddings_object_hnsw",
    "column": "ix_catalog_embeddings_column_hnsw",
}


def fit_catalog_embedding(values: Sequence[float]) -> tuple[list[float], int]:
    """Return ``(stored vector, source dim)``.

    Shorter vectors are zero-padded to ``CATALOG_EMBEDDING_WIDTH``. Longer
    vectors are rejected: the HNSW expression is ``halfvec(1024)``.
    """
    source_dim = len(values)
    if source_dim > CATALOG_EMBEDDING_WIDTH:
        raise ValueError(
            f"catalog embedding has {source_dim} dimensions; "
            f"storage width is {CATALOG_EMBEDDING_WIDTH}"
        )
    stored = [float(value) for value in values]
    if source_dim < CATALOG_EMBEDDING_WIDTH:
        stored.extend(0.0 for _ in range(CATALOG_EMBEDDING_WIDTH - source_dim))
    return stored, source_dim


def _vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(number)) for number in values) + "]"


def _kind_literal(kind: str) -> str:
    if kind not in HNSW_INDEX_NAMES:
        raise ValueError(
            f"catalog embedding kind must be object or column, got {kind!r}"
        )
    return "'" + kind + "'"


def _neighbor_from(kind: str, *, scoped: bool) -> str:
    if not scoped:
        return "catalog_embeddings e"
    if kind == "column":
        return (
            "catalog_embeddings e "
            "JOIN catalog_columns c ON c.id = e.target_id "
            "JOIN catalog_objects o ON o.id = c.object_id"
        )
    return "catalog_embeddings e JOIN catalog_objects o ON o.id = e.target_id"


def _neighbor_where(kind: str, scope: str) -> str:
    return (
        f"e.kind = {_kind_literal(kind)}\n"
        "              AND e.generation = :generation\n"
        "              AND e.embedding_dim = :dim\n"
        f"              {scope}"
    )


def _scope_probe_sql(kind: str, scope: str) -> str:
    return f"""
        SELECT 1
        FROM {_neighbor_from(kind, scoped=True)}
        WHERE {_neighbor_where(kind, scope)}
        LIMIT :probe_limit
    """


def _exact_neighbor_sql(kind: str, scope: str) -> str:
    return f"""
        SELECT target_id
        FROM (
            SELECT e.target_id,
                   e.embedding <=> CAST(:q AS vector({CATALOG_EMBEDDING_WIDTH})) AS d
            FROM {_neighbor_from(kind, scoped=True)}
            WHERE {_neighbor_where(kind, scope)}
        ) scored
        WHERE d < 1
        ORDER BY d, target_id COLLATE "C"
        LIMIT :k
    """


def _ann_neighbor_sql(kind: str, scope: str, *, scoped: bool) -> str:
    width = CATALOG_EMBEDDING_WIDTH
    return f"""
        WITH candidates AS MATERIALIZED (
            SELECT e.target_id, e.embedding
            FROM {_neighbor_from(kind, scoped=scoped)}
            WHERE {_neighbor_where(kind, scope)}
            ORDER BY e.embedding::halfvec({width})
                 <=> CAST(:q AS halfvec({width}))
            LIMIT :n
        )
        SELECT target_id
        FROM (
            SELECT target_id,
                   embedding <=> CAST(:q AS vector({width})) AS d
            FROM candidates
        ) scored
        WHERE d < 1
        ORDER BY d, target_id COLLATE "C"
        LIMIT :k
    """


def _bind_expanding(
    stmt, *, object_ids: list[str] | None, source_ids: list[str] | None
):
    expanding = []
    if object_ids is not None:
        expanding.append(bindparam("object_ids", expanding=True))
    if source_ids is not None:
        expanding.append(bindparam("source_ids", expanding=True))
    if expanding:
        return stmt.bindparams(*expanding)
    return stmt


def _select_joins_for_source(source_id: str):
    """Joins whose endpoints sit on this Source. Subquery — never bind every column id.

    An expanded ``IN (:id1, :id2, …)`` hits PostgreSQL's 65535 bind-parameter cap
    on large catalogs (one Source can have hundreds of thousands of columns).
    """

    source_col_ids = (
        select(CatalogColumnRow.id)
        .join(CatalogObjectRow, CatalogColumnRow.object_id == CatalogObjectRow.id)
        .where(CatalogObjectRow.source_id == source_id)
    )
    return select(CatalogJoinRow).where(
        or_(
            CatalogJoinRow.from_column_id.in_(source_col_ids),
            CatalogJoinRow.to_column_id.in_(source_col_ids),
        )
    )


_LIKE_ESCAPE = "\\"


def _like_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def _search_query(query: str) -> str:
    return query.lower().strip()


def _ilike(column: object, pattern: str):
    return column.ilike(pattern, escape=_LIKE_ESCAPE)


def _nonempty_text(column: object):
    return and_(column.is_not(None), column != "")


def _object_search_clause(q: str):
    escaped = _like_escape(q)
    prefix = f"{escaped}%"
    substr = f"%{escaped}%"
    loc = CatalogObjectRow.locator_key
    name = CatalogObjectRow.name
    schema = CatalogObjectRow.schema_name
    biz_name = CatalogObjectRow.business_name
    biz_desc = CatalogObjectRow.business_description
    schema_ok = schema != ""
    where = or_(
        _ilike(loc, substr),
        _ilike(name, substr),
        and_(schema_ok, _ilike(schema, substr)),
        and_(_nonempty_text(biz_name), _ilike(biz_name, substr)),
        and_(_nonempty_text(biz_desc), _ilike(biz_desc, substr)),
    )
    rank = case(
        (or_(_ilike(loc, escaped), _ilike(name, escaped)), 0),
        (
            or_(
                _ilike(loc, prefix),
                _ilike(name, prefix),
                and_(schema_ok, _ilike(schema, prefix)),
            ),
            1,
        ),
        (
            or_(
                _ilike(name, substr),
                _ilike(loc, substr),
                and_(schema_ok, _ilike(schema, substr)),
            ),
            2,
        ),
        else_=3,
    )
    return where, rank


def _column_search_clause(q: str):
    escaped = _like_escape(q)
    prefix = f"{escaped}%"
    substr = f"%{escaped}%"
    loc = CatalogColumnRow.locator_key
    name = CatalogColumnRow.name
    biz_name = CatalogColumnRow.business_name
    biz_desc = CatalogColumnRow.business_description
    where = or_(
        _ilike(loc, substr),
        _ilike(name, substr),
        and_(_nonempty_text(biz_name), _ilike(biz_name, substr)),
        and_(_nonempty_text(biz_desc), _ilike(biz_desc, substr)),
    )
    rank = case(
        (or_(_ilike(loc, escaped), _ilike(name, escaped)), 0),
        (or_(_ilike(loc, prefix), _ilike(name, prefix)), 1),
        (or_(_ilike(name, substr), _ilike(loc, substr)), 2),
        else_=3,
    )
    return where, rank


class _SqlStructureWrite:
    def __init__(self, session: Session, source_id: str) -> None:
        self._session = session
        self._source_id = source_id

    def load_baseline(
        self,
    ) -> tuple[list[CatalogObjectRecord], list[CatalogJoinRecord]]:
        rows = list(
            self._session.scalars(
                select(CatalogObjectRow)
                .where(CatalogObjectRow.source_id == self._source_id)
                .options(
                    selectinload(CatalogObjectRow.columns),
                    selectinload(CatalogObjectRow.foreign_keys),
                    selectinload(CatalogObjectRow.indexes),
                )
            ).all()
        )
        existing_objects = [_row_to_object(r) for r in rows]
        join_rows = list(
            self._session.scalars(_select_joins_for_source(self._source_id)).all()
        )
        existing_joins = [_row_to_join(j) for j in join_rows]
        return existing_objects, existing_joins

    def persist_plan(self, plan: StructureRefreshPlan) -> None:
        now = utc_now()
        apply_structure_plan(_SqlPersistPort(self._session, now=now), plan, now=now)
        self._session.flush()

    def persist_structure_diff(self, record: StructureDiffRecord) -> None:
        get_structure_diff_store().create(record, session=self._session)

    def persist_join_detection_plan(self, plan: JoinDetectionPlan) -> int:
        now = utc_now()
        inserted = apply_join_detection_plan(
            _SqlPersistPort(self._session, now=now), plan, now=now
        )
        self._session.flush()
        return inserted


class SqlCatalogStore:
    def list_objects(
        self,
        source_id: str,
        *,
        name_search: str | None = None,
        include_absent: bool = True,
        object_type: str | None = None,
        business_semantics_ready: bool | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[CatalogObjectRecord], int]:

        filters = list_object_sql_filters(
            CatalogObjectRow,
            source_id=source_id,
            name_search=name_search,
            include_absent=include_absent,
            object_type=object_type,
            business_semantics_ready=business_semantics_ready,
        )
        with session_scope() as session:
            count_stmt = (
                select(func.count()).select_from(CatalogObjectRow).where(*filters)
            )
            total = int(session.execute(count_stmt).scalar_one())
            stmt = (
                select(CatalogObjectRow)
                .where(*filters)
                .options(
                    noload(CatalogObjectRow.columns),
                    noload(CatalogObjectRow.foreign_keys),
                    noload(CatalogObjectRow.indexes),
                    defer(CatalogObjectRow.ddl),
                )
                .order_by(
                    CatalogObjectRow.schema_name,
                    CatalogObjectRow.name,
                    CatalogObjectRow.object_type,
                )
                .offset(offset)
            )
            if limit is not None:
                stmt = stmt.limit(limit)
            rows = session.scalars(stmt).all()
            return (
                [_row_to_object(r, include_structure=False) for r in rows],
                total,
            )

    def search_objects(
        self,
        query: str,
        *,
        source_id: str | None = None,
        source_ids: frozenset[str] | None = None,
        object_type: str | None = None,
        include_absent: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CatalogObjectRecord], int]:
        if source_ids is not None and not source_ids:
            return [], 0
        q = _search_query(query)
        if not q:
            return [], 0
        where, rank = _object_search_clause(q)
        filters = [where]
        if source_id is not None:
            filters.append(CatalogObjectRow.source_id == source_id)
        if source_ids is not None:
            filters.append(CatalogObjectRow.source_id.in_(list(source_ids)))
        if object_type is not None:
            filters.append(CatalogObjectRow.object_type == object_type)
        if not include_absent:
            filters.append(CatalogObjectRow.is_present.is_(True))
        with session_scope() as session:
            total = int(
                session.execute(
                    select(func.count()).select_from(CatalogObjectRow).where(*filters)
                ).scalar_one()
            )
            stmt = (
                select(CatalogObjectRow)
                .where(*filters)
                .options(
                    noload(CatalogObjectRow.columns),
                    noload(CatalogObjectRow.foreign_keys),
                    noload(CatalogObjectRow.indexes),
                    defer(CatalogObjectRow.ddl),
                )
                .order_by(
                    rank,
                    CatalogObjectRow.schema_name.collate("C"),
                    CatalogObjectRow.name.collate("C"),
                    CatalogObjectRow.id.collate("C"),
                )
                .offset(offset)
                .limit(limit)
            )
            rows = session.scalars(stmt).all()
            return (
                [_row_to_object(row, include_structure=False) for row in rows],
                total,
            )

    def search_columns(
        self,
        query: str,
        *,
        source_id: str | None = None,
        source_ids: frozenset[str] | None = None,
        object_type: str | None = None,
        include_absent: bool = True,
        object_ids: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CatalogColumnRecord], int]:
        if source_ids is not None and not source_ids:
            return [], 0
        q = _search_query(query)
        if not q:
            return [], 0
        if object_ids is not None and not object_ids:
            return [], 0
        where, rank = _column_search_clause(q)
        filters = [where]
        if source_id is not None:
            filters.append(CatalogObjectRow.source_id == source_id)
        if source_ids is not None:
            filters.append(CatalogObjectRow.source_id.in_(list(source_ids)))
        if object_type is not None:
            filters.append(CatalogObjectRow.object_type == object_type)
        if object_ids is not None:
            filters.append(CatalogColumnRow.object_id.in_(object_ids))
        if not include_absent:
            filters.append(CatalogColumnRow.is_present.is_(True))
        with session_scope() as session:
            base = (
                select(CatalogColumnRow)
                .join(
                    CatalogObjectRow,
                    CatalogColumnRow.object_id == CatalogObjectRow.id,
                )
                .where(*filters)
            )
            total = int(
                session.execute(select(func.count()).select_from(base.subquery())).scalar_one()
            )
            stmt = (
                base.order_by(
                    rank,
                    CatalogColumnRow.name.collate("C"),
                    CatalogColumnRow.id.collate("C"),
                )
                .offset(offset)
                .limit(limit)
            )
            rows = session.scalars(stmt).all()
            return [_row_to_column(row) for row in rows], total

    def get_object(self, object_id: str) -> CatalogObjectRecord | None:
        with session_scope() as session:
            row = session.get(
                CatalogObjectRow,
                object_id,
                options=(selectinload(CatalogObjectRow.columns),),
            )
            return _row_to_object(row) if row else None

    def get_object_by_locator(self, locator_key: str) -> CatalogObjectRecord | None:
        with session_scope() as session:
            row = session.scalars(
                select(CatalogObjectRow)
                .where(CatalogObjectRow.locator_key == locator_key)
                .options(selectinload(CatalogObjectRow.columns))
            ).first()
            return _row_to_object(row) if row else None

    def get_column(self, column_id: str) -> CatalogColumnRecord | None:
        with session_scope() as session:
            row = session.get(CatalogColumnRow, column_id)
            return _row_to_column(row) if row else None

    def get_objects_by_ids(self, object_ids: list[str]) -> list[CatalogObjectRecord]:
        if not object_ids:
            return []
        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogObjectRow)
                    .where(CatalogObjectRow.id.in_(object_ids))
                    .options(
                        noload(CatalogObjectRow.columns),
                        noload(CatalogObjectRow.foreign_keys),
                        noload(CatalogObjectRow.indexes),
                        defer(CatalogObjectRow.ddl),
                    )
                ).all()
            )
            return [_row_to_object(row, include_structure=False) for row in rows]

    def get_columns_by_ids(self, column_ids: list[str]) -> list[CatalogColumnRecord]:
        if not column_ids:
            return []
        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogColumnRow).where(CatalogColumnRow.id.in_(column_ids))
                ).all()
            )
            return [_row_to_column(row) for row in rows]

    def get_column_by_locator(self, locator_key: str) -> CatalogColumnRecord | None:
        with session_scope() as session:
            row = session.scalars(
                select(CatalogColumnRow).where(
                    CatalogColumnRow.locator_key == locator_key
                )
            ).first()
            return _row_to_column(row) if row else None

    def list_present_for_source(self, source_id: str) -> list[CatalogObjectRecord]:
        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogObjectRow)
                    .where(
                        CatalogObjectRow.source_id == source_id,
                        CatalogObjectRow.is_present.is_(True),
                    )
                    .options(
                        selectinload(CatalogObjectRow.columns),
                        selectinload(CatalogObjectRow.foreign_keys),
                        selectinload(CatalogObjectRow.indexes),
                    )
                    .order_by(
                        CatalogObjectRow.schema_name,
                        CatalogObjectRow.name,
                        CatalogObjectRow.object_type,
                    )
                ).all()
            )
            return [_row_to_object(r) for r in rows]

    def read_baseline(
        self, source_id: str
    ) -> tuple[list[CatalogObjectRecord], list[CatalogJoinRecord]]:
        """Load one source baseline and end the read session before return."""
        session = get_session_factory()()
        try:
            return _SqlStructureWrite(session, source_id).load_baseline()
        finally:
            session.rollback()
            session.close()

    @contextmanager
    def catalog_write(self, source_id: str) -> Iterator[_SqlStructureWrite]:
        """Catalog write unit: persist a plan and Structure Diff in one commit.

        Same-kind runner serialization is the **Kind execution lock** (ADR 0032),
        not this write unit. Automatic join inserts use ON CONFLICT DO NOTHING.
        A refresh loads its baseline with ``read_baseline`` and merges outside
        this unit. Successful exit commits once (catalog plan + Diff rows on
        the same session).
        """
        session = get_session_factory()()
        write = _SqlStructureWrite(session, source_id)
        try:
            yield write
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def recompute_locators_for_source(
        self,
        source_id: str,
        *,
        engine: str | None,
        kind: str,
        source_key: str,
        session: Session | None = None,
    ) -> int:

        changed = 0
        with nullcontext(session) if session is not None else session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogObjectRow)
                    .where(CatalogObjectRow.source_id == source_id)
                    .options(selectinload(CatalogObjectRow.columns))
                ).all()
            )
            for row in rows:
                obj_locator = _recompute_object_locator(
                    engine=engine,
                    kind=kind,
                    source_key=source_key,
                    schema_name=row.schema_name,
                    object_type=row.object_type,
                    name=row.name,
                )
                if row.locator_key != obj_locator:
                    row.locator_key = obj_locator
                    changed += 1
                for col in row.columns:
                    col_locator = _recompute_column_locator(
                        engine=engine,
                        kind=kind,
                        source_key=source_key,
                        schema_name=row.schema_name,
                        object_type=row.object_type,
                        name=row.name,
                        column_name=col.name,
                        field_kind=col.field_kind or "column",
                    )
                    if col.locator_key != col_locator:
                        col.locator_key = col_locator
                        changed += 1
            session.flush()
        return changed

    def delete_objects_for_source(self, source_id: str) -> None:
        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogObjectRow)
                    .where(CatalogObjectRow.source_id == source_id)
                    .options(selectinload(CatalogObjectRow.columns))
                ).all()
            )
            for row in rows:
                session.delete(row)
            session.flush()

    def patch_object_semantics(
        self,
        object_id: str,
        *,
        business_name: Any = UNSET,
        business_description: Any = UNSET,
        object_category: Any = UNSET,
        grain_description: Any = UNSET,
        business_primary_key: Any = UNSET,
        evidence_summary: Any = UNSET,
        open_questions: Any = UNSET,
        semantic_source: Any = UNSET,
        business_semantics_ready: Any = UNSET,
    ) -> CatalogObjectRecord | None:

        with session_scope() as session:
            row = session.get(
                CatalogObjectRow,
                object_id,
                options=(selectinload(CatalogObjectRow.columns),),
            )
            if row is None:
                return None
            now = utc_now()
            changed = False
            if business_name is not UNSET:
                row.business_name = business_name
                changed = True
            if business_description is not UNSET:
                row.business_description = business_description
                changed = True
            if object_category is not UNSET:
                row.object_category = object_category
                changed = True
            if grain_description is not UNSET:
                row.grain_description = grain_description
                changed = True
            if business_primary_key is not UNSET:
                row.business_primary_key_json = _dumps_json(business_primary_key)
                changed = True
            if evidence_summary is not UNSET:
                row.evidence_summary_json = _dumps_json(evidence_summary)
                changed = True
            if open_questions is not UNSET:
                row.open_questions_json = _dumps_json(open_questions)
                changed = True
            if semantic_source is not UNSET:
                row.semantic_source = semantic_source
                changed = True
            if business_semantics_ready is not UNSET:
                row.business_semantics_ready = business_semantics_ready
                changed = True
            row.updated_at = now
            if changed:
                row.semantics_updated_at = now
            session.flush()
            return _row_to_object(row)

    def patch_column_semantics(
        self,
        column_id: str,
        *,
        business_name: Any = UNSET,
        business_description: Any = UNSET,
        column_semantics: Any = UNSET,
        enum_catalog: Any = UNSET,
        semantic_source: Any = UNSET,
        field_kind: Any = UNSET,
    ) -> CatalogColumnRecord | None:

        with session_scope() as session:
            row = session.get(CatalogColumnRow, column_id)
            if row is None:
                return None
            if business_name is not UNSET:
                row.business_name = business_name
            if business_description is not UNSET:
                row.business_description = business_description
            if column_semantics is not UNSET:
                row.column_semantics_json = _dumps_json(column_semantics)
            if enum_catalog is not UNSET:
                row.enum_catalog_json = _dumps_json(enum_catalog)
            if semantic_source is not UNSET:
                row.semantic_source = semantic_source
            if field_kind is not UNSET:
                row.field_kind = field_kind
            row.updated_at = utc_now()
            session.flush()
            return _row_to_column(row)

    def get_join(self, join_id: str) -> CatalogJoinRecord | None:
        with session_scope() as session:
            row = session.get(CatalogJoinRow, join_id)
            return _row_to_join(row) if row else None

    def get_join_by_pair(
        self,
        from_column_id: str,
        to_column_id: str,
    ) -> CatalogJoinRecord | None:

        with session_scope() as session:
            row = session.scalars(
                select(CatalogJoinRow).where(
                    CatalogJoinRow.from_column_id == from_column_id,
                    CatalogJoinRow.to_column_id == to_column_id,
                )
            ).first()
            return _row_to_join(row) if row else None

    def list_joins_for_object(
        self, object_id: str, *, limit: int | None = None, offset: int = 0
    ) -> tuple[list[CatalogJoinRecord], int]:
        with session_scope() as session:
            col_ids = list(
                session.scalars(
                    select(CatalogColumnRow.id).where(
                        CatalogColumnRow.object_id == object_id
                    )
                ).all()
            )
            if not col_ids:
                return [], 0
            pred = or_(
                CatalogJoinRow.from_column_id.in_(col_ids),
                CatalogJoinRow.to_column_id.in_(col_ids),
            )
            total = int(
                session.scalar(
                    select(func.count()).select_from(CatalogJoinRow).where(pred)
                )
                or 0
            )
            stmt = apply_sql_page(
                select(CatalogJoinRow)
                .where(pred)
                .order_by(CatalogJoinRow.created_at, CatalogJoinRow.id),
                limit=limit,
                offset=offset,
            )
            return [_row_to_join(r) for r in session.scalars(stmt).all()], total

    def list_all_joins_for_source(self, source_id: str) -> list[CatalogJoinRecord]:
        with session_scope() as session:
            rows = list(
                session.scalars(
                    _select_joins_for_source(source_id).order_by(
                        CatalogJoinRow.created_at
                    )
                ).all()
            )
            return [_row_to_join(r) for r in rows]

    def write_insert_join(
        self,
        *,
        from_column_id: str,
        to_column_id: str,
        evidence: str,
        created_by_user_id: str | None,
        join_kind: str = "INNER",
        join_expression: str | None = None,
        attester: str,
    ) -> Inserted | Occupied:
        now = utc_now()
        with session_scope() as session:
            return apply_insert_join(
                _SqlPersistPort(session, now=now),
                from_column_id=from_column_id,
                to_column_id=to_column_id,
                evidence=evidence,
                created_by_user_id=created_by_user_id,
                join_kind=join_kind,
                join_expression=join_expression,
                attester=attester,
                now=now,
            )

    def update_join(
        self,
        join_id: str,
        *,
        evidence: str,
        join_kind: str,
        join_expression: str | None,
        actor_user_id: str | None,
    ) -> CatalogJoinRecord | None:
        now = utc_now()
        with session_scope() as session:
            row = session.get(CatalogJoinRow, join_id)
            if row is None:
                return None
            row.evidence = evidence
            row.join_kind = join_kind
            row.join_expression = join_expression
            _sql_append_join_change(
                session,
                join_change_for_amend(
                    from_column_id=row.from_column_id,
                    to_column_id=row.to_column_id,
                    created_at=now,
                    actor_user_id=actor_user_id,
                ),
            )
            session.flush()
            return _row_to_join(row)

    def set_join_rejection(
        self,
        join_id: str,
        *,
        rejected_at: datetime | None,
        rejected_by_user_id: str | None,
        actor_user_id: str | None = None,
    ) -> CatalogJoinRecord | None:
        now = utc_now()
        with session_scope() as session:
            row = session.get(CatalogJoinRow, join_id)
            if row is None:
                return None
            row.rejected_at = rejected_at
            row.rejected_by_user_id = rejected_by_user_id
            _sql_append_join_change(
                session,
                join_change_for_rejection_toggle(
                    from_column_id=row.from_column_id,
                    to_column_id=row.to_column_id,
                    created_at=now,
                    rejected_at=rejected_at,
                    actor_user_id=actor_user_id,
                    rejected_by_user_id=rejected_by_user_id,
                ),
            )
            session.flush()
            return _row_to_join(row)

    def list_join_changes(
        self,
        *,
        from_column_id: str,
        to_column_id: str,
    ) -> list[CatalogJoinChangeRecord]:
        with session_scope() as session:
            rows = list(
                session.scalars(
                    select(CatalogJoinChangeRow)
                    .where(
                        CatalogJoinChangeRow.from_column_id == from_column_id,
                        CatalogJoinChangeRow.to_column_id == to_column_id,
                    )
                    .order_by(CatalogJoinChangeRow.created_at, CatalogJoinChangeRow.id)
                ).all()
            )
            return [_row_to_join_change(r) for r in rows]

    def append_semantics_change(self, change: CatalogSemanticsChangeRecord) -> None:
        with session_scope() as session:
            session.add(
                CatalogSemanticsChangeRow(
                    id=change.id,
                    object_id=change.object_id,
                    column_id=change.column_id,
                    field_name=change.field_name,
                    old_value=change.old_value,
                    new_value=change.new_value,
                    semantic_source=change.semantic_source,
                    actor_user_id=change.actor_user_id,
                    created_at=change.created_at,
                )
            )
            session.flush()

    def list_semantics_changes(
        self,
        object_id: str,
        *,
        scope: str | None = None,
        column_id: str | None = None,
        field_name: str | None = None,
        semantic_source: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[CatalogSemanticsChangeRecord], int]:
        with session_scope() as session:
            stmt = select(CatalogSemanticsChangeRow).where(
                CatalogSemanticsChangeRow.object_id == object_id
            )
            if scope == "object":
                stmt = stmt.where(CatalogSemanticsChangeRow.column_id.is_(None))
            elif scope == "column":
                stmt = stmt.where(CatalogSemanticsChangeRow.column_id.is_not(None))
            if column_id is not None:
                stmt = stmt.where(CatalogSemanticsChangeRow.column_id == column_id)
            if field_name is not None:
                stmt = stmt.where(CatalogSemanticsChangeRow.field_name == field_name)
            if semantic_source is not None:
                stmt = stmt.where(
                    CatalogSemanticsChangeRow.semantic_source == semantic_source
                )
            rows = list(
                session.scalars(
                    stmt.order_by(
                        CatalogSemanticsChangeRow.created_at.desc(),
                        CatalogSemanticsChangeRow.id.desc(),
                    )
                ).all()
            )
            items = [_row_to_semantics_change(r) for r in rows]
            return apply_offset_page(items, limit=limit, offset=offset)

    def upsert_embedding(self, record: CatalogEmbeddingRecord) -> None:
        with session_scope() as session:
            row = session.scalar(
                select(CatalogEmbeddingRow).where(
                    CatalogEmbeddingRow.kind == record.kind,
                    CatalogEmbeddingRow.target_id == record.target_id,
                )
            )
            stored, source_dim = fit_catalog_embedding(record.embedding)
            if row is None:
                session.add(
                    CatalogEmbeddingRow(
                        id=record.id or new_embedding_id(),
                        kind=record.kind,
                        target_id=record.target_id,
                        locator_key=record.locator_key,
                        content_hash=record.content_hash,
                        embedding=stored,
                        embedding_dim=source_dim,
                        indexed_at=record.indexed_at,
                        generation=record.generation,
                    )
                )
            else:
                row.locator_key = record.locator_key
                row.content_hash = record.content_hash
                row.embedding = stored
                row.embedding_dim = source_dim
                row.indexed_at = record.indexed_at
                row.generation = record.generation
            session.flush()

    def get_embedding(
        self, *, kind: str, target_id: str
    ) -> CatalogEmbeddingRecord | None:
        with session_scope() as session:
            row = session.scalar(
                select(CatalogEmbeddingRow).where(
                    CatalogEmbeddingRow.kind == kind,
                    CatalogEmbeddingRow.target_id == target_id,
                )
            )
            return _row_to_embedding(row) if row is not None else None

    def embedding_stamps(
        self, keys: list[tuple[str, str]]
    ) -> dict[tuple[str, str], tuple[str, str, int]]:
        if not keys:
            return {}
        found: dict[tuple[str, str], tuple[str, str, int]] = {}
        with session_scope() as session:
            for start in range(0, len(keys), _STAMP_CHUNK):
                chunk = keys[start : start + _STAMP_CHUNK]
                kinds = [kind for kind, _target in chunk]
                targets = [target for _kind, target in chunk]
                rows = session.execute(
                    text(
                        """
                        SELECT id, kind, target_id, content_hash, generation
                        FROM catalog_embeddings
                        WHERE (kind, target_id) IN (
                            SELECT * FROM unnest(CAST(:kinds AS text[]), CAST(:targets AS text[]))
                        )
                        """
                    ),
                    {"kinds": kinds, "targets": targets},
                ).all()
                for row in rows:
                    found[(str(row.kind), str(row.target_id))] = (
                        str(row.id),
                        str(row.content_hash),
                        int(row.generation),
                    )
        return found

    def delete_orphan_embeddings(self) -> int:
        with session_scope() as session:
            result = session.execute(
                text(
                    """
                    DELETE FROM catalog_embeddings AS e
                    WHERE (
                        e.kind = 'object'
                        AND NOT EXISTS (
                            SELECT 1 FROM catalog_objects AS o WHERE o.id = e.target_id
                        )
                    ) OR (
                        e.kind = 'column'
                        AND NOT EXISTS (
                            SELECT 1 FROM catalog_columns AS c WHERE c.id = e.target_id
                        )
                    )
                    """
                )
            )
            session.flush()
            return int(result.rowcount or 0)

    def nearest_embeddings(
        self,
        *,
        kind: str,
        query: list[float],
        limit: int,
        generation: int,
        source_id: str | None = None,
        source_ids: frozenset[str] | None = None,
        object_type: str | None = None,
        object_ids: list[str] | None = None,
    ) -> list[str]:
        if not query or limit < 1:
            return []
        if object_ids is not None and not object_ids:
            return []
        if source_ids is not None and not source_ids:
            return []
        stored, source_dim = fit_catalog_embedding(query)
        params: dict[str, object] = {
            "generation": generation,
            "dim": source_dim,
            "q": _vector_literal(stored),
            "k": int(limit),
        }
        extra: list[str] = []
        if source_id is not None:
            extra.append("AND o.source_id = :source_id")
            params["source_id"] = source_id
        if source_ids is not None:
            extra.append("AND o.source_id IN :source_ids")
            params["source_ids"] = list(source_ids)
        if object_type is not None:
            extra.append("AND o.object_type = :object_type")
            params["object_type"] = object_type
        if object_ids is not None:
            extra.append("AND o.id IN :object_ids")
            params["object_ids"] = list(object_ids)
        scope = " ".join(extra)
        scoped = bool(extra)
        bound_ids = list(object_ids) if object_ids is not None else None
        bound_sources = list(source_ids) if source_ids is not None else None
        with session_scope() as session:
            use_ann = not scoped
            if scoped:
                probe = _bind_expanding(
                    text(_scope_probe_sql(kind, scope)),
                    object_ids=bound_ids,
                    source_ids=bound_sources,
                )
                found = session.execute(
                    probe,
                    {**params, "probe_limit": EXACT_SCOPE_CAP + 1},
                ).all()
                use_ann = len(found) > EXACT_SCOPE_CAP
            if use_ann:
                candidate_limit = NEIGHBOR_CANDIDATE_MULTIPLIER * int(limit)
                session.execute(
                    text(
                        """
                        SELECT set_config('hnsw.ef_search', :ef, true),
                               set_config('hnsw.iterative_scan', 'relaxed_order', true),
                               set_config('hnsw.max_scan_tuples', :scan, true)
                        """
                    ),
                    {
                        "ef": str(candidate_limit),
                        "scan": str(HNSW_MAX_SCAN_TUPLES),
                    },
                ).one()
                stmt = text(_ann_neighbor_sql(kind, scope, scoped=scoped))
                params = {**params, "n": candidate_limit}
            else:
                stmt = text(_exact_neighbor_sql(kind, scope))
            stmt = _bind_expanding(stmt, object_ids=bound_ids, source_ids=bound_sources)
            rows = session.execute(stmt, params).all()
            return [str(row[0]) for row in rows]

    def delete_embeddings(self) -> None:
        with session_scope() as session:
            session.execute(delete(CatalogEmbeddingRow))
            session.flush()

    def delete_join(self, join_id: str) -> bool:
        with session_scope() as session:
            row = session.get(CatalogJoinRow, join_id)
            if row is None:
                return False
            session.delete(row)
            session.flush()
            return True

    def mcp_activity_summary(
        self,
        source_ids: Sequence[str],
        *,
        since_24h: datetime,
        since_7d: datetime,
    ) -> tuple[int, int, int, int, int]:
        wanted = list(dict.fromkeys(source_ids))
        if not wanted:
            return 0, 0, 0, 0, 0
        with session_scope() as session:
            obj_ids_subq = select(CatalogObjectRow.id).where(
                CatalogObjectRow.source_id.in_(wanted)
            )
            sem_24h = int(
                session.scalar(
                    select(func.count())
                    .select_from(CatalogSemanticsChangeRow)
                    .where(
                        CatalogSemanticsChangeRow.object_id.in_(obj_ids_subq),
                        CatalogSemanticsChangeRow.created_at >= since_24h,
                    )
                )
                or 0
            )
            sem_7d = int(
                session.scalar(
                    select(func.count())
                    .select_from(CatalogSemanticsChangeRow)
                    .where(
                        CatalogSemanticsChangeRow.object_id.in_(obj_ids_subq),
                        CatalogSemanticsChangeRow.created_at >= since_7d,
                    )
                )
                or 0
            )
            col_ids_subq = (
                select(CatalogColumnRow.id)
                .join(
                    CatalogObjectRow,
                    CatalogColumnRow.object_id == CatalogObjectRow.id,
                )
                .where(CatalogObjectRow.source_id.in_(wanted))
            )
            join_7d_rows = session.execute(
                select(CatalogJoinChangeRow.attester).where(
                    CatalogJoinChangeRow.created_at >= since_7d,
                    (
                        CatalogJoinChangeRow.from_column_id.in_(col_ids_subq)
                        | CatalogJoinChangeRow.to_column_id.in_(col_ids_subq)
                    ),
                )
            ).all()
            join_7d = len(join_7d_rows)
            mcp_join_7d = sum(1 for (att,) in join_7d_rows if att == "mcp")
            open_q_objs = int(
                session.scalar(
                    select(func.count())
                    .select_from(CatalogObjectRow)
                    .where(
                        CatalogObjectRow.source_id.in_(wanted),
                        CatalogObjectRow.is_present.is_(True),
                        CatalogObjectRow.open_questions_json.is_not(None),
                        CatalogObjectRow.open_questions_json != "[]",
                        CatalogObjectRow.open_questions_json != "null",
                    )
                )
                or 0
            )
            return sem_24h, sem_7d, join_7d, mcp_join_7d, open_q_objs

    def object_readiness_counts(
        self, source_ids: Sequence[str]
    ) -> tuple[int, int]:
        wanted = list(dict.fromkeys(source_ids))
        if not wanted:
            return 0, 0
        with session_scope() as session:
            present = int(
                session.scalar(
                    select(func.count())
                    .select_from(CatalogObjectRow)
                    .where(
                        CatalogObjectRow.source_id.in_(wanted),
                        CatalogObjectRow.is_present.is_(True),
                    )
                )
                or 0
            )
            ready = int(
                session.scalar(
                    select(func.count())
                    .select_from(CatalogObjectRow)
                    .where(
                        CatalogObjectRow.source_id.in_(wanted),
                        CatalogObjectRow.is_present.is_(True),
                        CatalogObjectRow.business_semantics_ready.is_(True),
                    )
                )
                or 0
            )
            return present, ready


_STAMP_CHUNK = 1000


class _SqlPersistPort:
    def __init__(self, session: Session, *, now: datetime) -> None:
        self._session = session
        self._now = now

    def get_join_by_pair(
        self, from_column_id: str, to_column_id: str
    ) -> CatalogJoinRecord | None:
        row = self._session.scalars(
            select(CatalogJoinRow).where(
                CatalogJoinRow.from_column_id == from_column_id,
                CatalogJoinRow.to_column_id == to_column_id,
            )
        ).first()
        return _row_to_join(row) if row is not None else None

    def insert_join(self, record: CatalogJoinRecord) -> CatalogJoinRecord | None:
        stmt = (
            pg_insert(CatalogJoinRow)
            .values(
                id=record.id,
                from_column_id=record.from_column_id,
                to_column_id=record.to_column_id,
                evidence=record.evidence,
                join_kind=record.join_kind,
                join_expression=record.join_expression,
                created_by_user_id=record.created_by_user_id,
                created_at=record.created_at,
            )
            .on_conflict_do_nothing(constraint="uq_catalog_joins_from_to")
            .returning(CatalogJoinRow.id)
        )
        got = self._session.execute(stmt).first()
        if got is None:
            return None
        return record

    def append_join_change(self, change: CatalogJoinChangeRecord) -> None:
        _sql_append_join_change(self._session, change)

    def put_object(self, obj: CatalogObjectRecord) -> None:
        _sql_persist_object(self._session, obj, now=self._now)

    def stamp_objects(self, plan: StructureRefreshPlan) -> None:
        self._session.flush()
        _sql_stamp_objects(self._session, plan)
        self._session.flush()


def _sql_append_join_change(session: Any, change: CatalogJoinChangeRecord) -> None:
    session.add(
        CatalogJoinChangeRow(
            id=change.id,
            from_column_id=change.from_column_id,
            to_column_id=change.to_column_id,
            kind=change.kind,
            attester=change.attester,
            actor_user_id=change.actor_user_id,
            created_at=change.created_at,
        )
        )


def _sql_stamp_objects(session: Any, plan: StructureRefreshPlan) -> None:
    for offset in range(0, len(plan.collection_stamps), _STAMP_CHUNK):
        chunk = plan.collection_stamps[offset : offset + _STAMP_CHUNK]
        session.execute(
            update(CatalogObjectRow),
            [
                {
                    "id": stamp.object_id,
                    "source_size_bytes": stamp.source_size_bytes,
                    "estimated_rows": stamp.estimated_rows,
                    "collected_at": plan.collected_at,
                    "last_structure_job_id": plan.last_structure_job_id,
                }
                for stamp in chunk
            ],
        )


def _sql_persist_object(
    session: Any, obj: CatalogObjectRecord, *, now: datetime
) -> None:
    """Write a fully-merged CatalogObjectRecord (no merge rules)."""

    row = session.get(
        CatalogObjectRow,
        obj.id,
        options=(
            selectinload(CatalogObjectRow.columns),
            selectinload(CatalogObjectRow.foreign_keys),
            selectinload(CatalogObjectRow.indexes),
        ),
    )
    if row is None:
        row = CatalogObjectRow(
            id=obj.id,
            source_id=obj.source_id,
            locator_key=obj.locator_key,
            object_type=obj.object_type,
            schema_name=obj.schema_name,
            name=obj.name,
            ddl=obj.ddl,
            comment=obj.comment,
            primary_key_json=_dumps_json(obj.primary_key),
            source_size_bytes=obj.source_size_bytes,
            estimated_rows=obj.estimated_rows,
            is_present=obj.is_present,
            business_name=obj.business_name,
            business_description=obj.business_description,
            object_category=obj.object_category,
            grain_description=obj.grain_description,
            business_primary_key_json=_dumps_json(obj.business_primary_key),
            evidence_summary_json=_dumps_json(obj.evidence_summary),
            open_questions_json=_dumps_json(obj.open_questions),
            semantic_source=obj.semantic_source,
            business_semantics_ready=obj.business_semantics_ready,
            semantics_updated_at=obj.semantics_updated_at,
            last_structure_job_id=obj.last_structure_job_id,
            collected_at=obj.collected_at,
            created_at=obj.created_at,
            updated_at=obj.updated_at,
        )
        session.add(row)
    else:
        row.locator_key = obj.locator_key
        row.object_type = obj.object_type
        row.schema_name = obj.schema_name
        row.name = obj.name
        row.ddl = obj.ddl
        row.comment = obj.comment
        row.primary_key_json = _dumps_json(obj.primary_key)
        row.source_size_bytes = obj.source_size_bytes
        row.estimated_rows = obj.estimated_rows
        row.is_present = obj.is_present
        row.last_structure_job_id = obj.last_structure_job_id
        row.collected_at = obj.collected_at
        row.updated_at = obj.updated_at

    col_by_id = {c.id: c for c in list(row.columns)}
    seen_col_ids: set[str] = set()
    for col in obj.columns:
        seen_col_ids.add(col.id)
        prev = col_by_id.get(col.id)
        if prev is None:
            session.add(
                CatalogColumnRow(
                    id=col.id,
                    object_id=obj.id,
                    locator_key=col.locator_key,
                    name=col.name,
                    ordinal=col.ordinal,
                    data_type=col.data_type,
                    normalized_type=col.normalized_type,
                    nullable=col.nullable,
                    default_value=col.default_value,
                    comment=col.comment,
                    is_present=col.is_present,
                    business_name=col.business_name,
                    business_description=col.business_description,
                    column_semantics_json=_dumps_json(col.column_semantics),
                    enum_catalog_json=_dumps_json(col.enum_catalog),
                    semantic_source=col.semantic_source,
                    field_kind=col.field_kind or "column",
                    created_at=col.created_at,
                    updated_at=col.updated_at,
                )
            )
        else:
            prev.locator_key = col.locator_key
            prev.name = col.name
            prev.ordinal = col.ordinal
            prev.data_type = col.data_type
            prev.normalized_type = col.normalized_type
            prev.nullable = col.nullable
            prev.default_value = col.default_value
            prev.comment = col.comment
            prev.field_kind = col.field_kind or prev.field_kind
            prev.is_present = col.is_present
            prev.updated_at = col.updated_at

    for cid, prev in col_by_id.items():
        if cid not in seen_col_ids:
            session.delete(prev)

    fk_by_id = {fk.id: fk for fk in list(row.foreign_keys) if fk.id}
    seen_fk_ids: set[str] = set()
    for fk in obj.foreign_keys:
        fk_id = fk.id
        if fk_id is None:
            raise ValueError(
                f"structure plan FK {fk.name!r} on object {obj.id} missing id"
            )
        seen_fk_ids.add(fk_id)
        prev = fk_by_id.get(fk_id)
        if prev is None:
            session.add(
                CatalogForeignKeyRow(
                    id=fk_id,
                    object_id=obj.id,
                    name=fk.name,
                    columns_json=_dumps_json(fk.columns) or "[]",
                    ref_schema=fk.ref_schema,
                    ref_table=fk.ref_table,
                    ref_columns_json=_dumps_json(fk.ref_columns) or "[]",
                    is_present=fk.is_present,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            prev.name = fk.name
            prev.columns_json = _dumps_json(fk.columns) or "[]"
            prev.ref_schema = fk.ref_schema
            prev.ref_table = fk.ref_table
            prev.ref_columns_json = _dumps_json(fk.ref_columns) or "[]"
            prev.is_present = fk.is_present
            prev.updated_at = now
    for fid, prev in fk_by_id.items():
        if fid not in seen_fk_ids:
            session.delete(prev)

    idx_by_id = {idx.id: idx for idx in list(row.indexes) if idx.id}
    seen_idx_ids: set[str] = set()
    for idx in obj.indexes:
        idx_id = idx.id
        if idx_id is None:
            raise ValueError(
                f"structure plan index {idx.name!r} on object {obj.id} missing id"
            )
        seen_idx_ids.add(idx_id)
        prev = idx_by_id.get(idx_id)
        if prev is None:
            session.add(
                CatalogIndexRow(
                    id=idx_id,
                    object_id=obj.id,
                    name=idx.name,
                    columns_json=_dumps_json(idx.columns) or "[]",
                    is_unique=idx.is_unique,
                    is_present=idx.is_present,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            prev.name = idx.name
            prev.columns_json = _dumps_json(idx.columns) or "[]"
            prev.is_unique = idx.is_unique
            prev.is_present = idx.is_present
            prev.updated_at = now
    for iid, prev in idx_by_id.items():
        if iid not in seen_idx_ids:
            session.delete(prev)


def _row_to_column(row: object) -> CatalogColumnRecord:
    assert isinstance(row, CatalogColumnRow)
    return CatalogColumnRecord(
        id=row.id,
        object_id=row.object_id,
        locator_key=row.locator_key,
        name=row.name,
        ordinal=row.ordinal,
        data_type=row.data_type,
        nullable=row.nullable,
        is_present=row.is_present,
        default_value=row.default_value,
        comment=row.comment,
        business_name=row.business_name,
        business_description=row.business_description,
        column_semantics=_loads_json(row.column_semantics_json),
        enum_catalog=_loads_json(row.enum_catalog_json),
        semantic_source=row.semantic_source,
        field_kind=row.field_kind,
        created_at=row.created_at,
        updated_at=row.updated_at,
        normalized_type=row.normalized_type,
    )


def _row_to_join(row: object) -> CatalogJoinRecord:
    assert isinstance(row, CatalogJoinRow)
    return CatalogJoinRecord(
        id=row.id,
        from_column_id=row.from_column_id,
        to_column_id=row.to_column_id,
        evidence=row.evidence,
        join_kind=row.join_kind,
        join_expression=row.join_expression,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        rejected_at=row.rejected_at,
        rejected_by_user_id=row.rejected_by_user_id,
    )


def _row_to_join_change(row: object) -> CatalogJoinChangeRecord:
    assert isinstance(row, CatalogJoinChangeRow)
    return CatalogJoinChangeRecord(
        id=row.id,
        from_column_id=row.from_column_id,
        to_column_id=row.to_column_id,
        kind=row.kind,
        attester=row.attester,
        actor_user_id=row.actor_user_id,
        created_at=row.created_at,
    )


def _row_to_semantics_change(row: CatalogSemanticsChangeRow) -> CatalogSemanticsChangeRecord:
    return CatalogSemanticsChangeRecord(
        id=row.id,
        object_id=row.object_id,
        column_id=row.column_id,
        field_name=row.field_name,
        old_value=row.old_value,
        new_value=row.new_value,
        semantic_source=row.semantic_source,
        actor_user_id=row.actor_user_id,
        created_at=row.created_at,
    )


def _row_to_embedding(row: CatalogEmbeddingRow) -> CatalogEmbeddingRecord:
    return CatalogEmbeddingRecord(
        id=row.id,
        kind=row.kind,
        target_id=row.target_id,
        locator_key=row.locator_key,
        content_hash=row.content_hash,
        embedding=list(row.embedding or []),
        indexed_at=row.indexed_at,
        generation=row.generation,
    )


def _row_to_object(
    row: object, *, include_structure: bool = True
) -> CatalogObjectRecord:
    assert isinstance(row, CatalogObjectRow)
    columns: list[CatalogColumnRecord] = []
    foreign_keys: list[CatalogForeignKeyRecord] = []
    indexes: list[CatalogIndexRecord] = []
    ddl: str | None = None
    if include_structure:
        columns = [
            _row_to_column(c) for c in sorted(row.columns, key=lambda x: x.ordinal)
        ]
        foreign_keys = [
            CatalogForeignKeyRecord(
                id=fk.id,
                name=fk.name,
                columns=_loads_json(fk.columns_json) or [],
                ref_schema=fk.ref_schema,
                ref_table=fk.ref_table,
                ref_columns=_loads_json(fk.ref_columns_json) or [],
                is_present=fk.is_present,
            )
            for fk in getattr(row, "foreign_keys", []) or []
        ]
        indexes = [
            CatalogIndexRecord(
                id=idx.id,
                name=idx.name,
                columns=_loads_json(idx.columns_json) or [],
                is_unique=idx.is_unique,
                is_present=idx.is_present,
            )
            for idx in getattr(row, "indexes", []) or []
        ]
        ddl = row.ddl
    return CatalogObjectRecord(
        id=row.id,
        source_id=row.source_id,
        locator_key=row.locator_key,
        object_type=row.object_type,
        schema_name=row.schema_name,
        name=row.name,
        ddl=ddl,
        comment=row.comment,
        primary_key=_loads_json(row.primary_key_json),
        source_size_bytes=row.source_size_bytes,
        estimated_rows=row.estimated_rows,
        is_present=row.is_present,
        business_name=row.business_name,
        business_description=row.business_description,
        object_category=row.object_category,
        grain_description=row.grain_description,
        business_primary_key=_loads_json(row.business_primary_key_json),
        evidence_summary=_loads_json(row.evidence_summary_json),
        open_questions=_loads_json(row.open_questions_json),
        semantic_source=row.semantic_source,
        business_semantics_ready=row.business_semantics_ready,
        semantics_updated_at=row.semantics_updated_at,
        last_structure_job_id=row.last_structure_job_id,
        collected_at=row.collected_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        columns=columns,
        foreign_keys=foreign_keys,
        indexes=indexes,
    )
