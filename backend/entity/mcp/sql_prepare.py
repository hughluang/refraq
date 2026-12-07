"""Prepare one Entity SQL statement for validation and later execution.

The gate runs first, then each referenced Entity is decided in ``table_name``
order. This step never opens an entity connection and never writes an Entity
Access Log record. The read decision lives in ``entity.access.enforce``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.admin.user_store import UserRecord
from backend.entity.access.enforce import DataAccess, decide_sql_read
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.ddl import ENTITY_ACCESS_SCHEMA, qualified_table
from backend.entity.errors import EntityNotFound, EntitySqlInvalid
from backend.entity.sql_gate import (
    EntitySqlError as GateSqlError,
    EntitySqlNotFound as GateSqlNotFound,
    bind_entity_sql,
)
from backend.entity.store import get_entity_store

_PLACEHOLDER = qualified_table(ENTITY_ACCESS_SCHEMA, "placeholder")


@dataclass(frozen=True, slots=True)
class PartialColumn:
    """One row-varying column the statement names."""

    table_name: str
    column: str


@dataclass(frozen=True, slots=True)
class PreparedSql:
    """Bound statement and the per-Entity facts execution needs.

    ``submitted_sql`` is the caller's text. A tool may echo it and must not
    echo ``bound_sql``. ``entities`` is the referenced ``table_name`` values,
    sorted. ``partial_columns`` is sorted by ``table_name`` then ``column``.
    ``decisions[i]`` is the read :class:`DataAccess` for ``entities[i]``:
    ``policy`` and ``compiled`` for signing, ``outcome.grant_ids``,
    ``outcome.shape.view_name``, ``revision``, and ``target.entity.id`` for
    the access log, and ``target.read_relation`` as the bound relation.
    ``views`` maps each bare Profile View name to that Entity's ``table_name``
    so a database error can replace the view identifier. ``physical_names``
    maps each bare physical table or head name the same way.
    """

    submitted_sql: str
    bound_sql: str
    entities: tuple[str, ...]
    partial_columns: tuple[PartialColumn, ...]
    decisions: tuple[DataAccess, ...]
    views: dict[str, str]
    physical_names: dict[str, str] = field(default_factory=dict)


def prepare_entity_sql(sql: str, user: UserRecord) -> PreparedSql:
    """Gate, bind, and resolve read access for every referenced Entity.

    The first failure wins: a gate rejection, then an unknown or invisible
    name, then each referenced Entity in ``table_name`` order.
    """

    relations = _visible_relations(user)
    probed = _gate(sql, relations)
    decisions: list[DataAccess] = []
    varying: dict[str, frozenset[str]] = {}
    views: dict[str, str] = {}
    bound_relations = dict(relations)
    for table_name in sorted(probed.entities):
        access = decide_sql_read(table_name, user)
        decisions.append(access)
        varying[table_name] = frozenset(
            column.attr.name
            for column in access.outcome.columns
            if column.row_varying
        )
        # decide_sql_read raises unless the outcome has a shape and read relation.
        assert access.outcome.shape is not None
        views[access.outcome.shape.view_name] = table_name
        bound_relations[table_name] = access.target.read_relation
    bound = _gate(sql, bound_relations, varying)
    partial = tuple(
        sorted(
            (
                PartialColumn(item.table_name, item.column)
                for item in bound.partial_columns
            ),
            key=lambda item: (item.table_name, item.column),
        )
    )
    return PreparedSql(
        submitted_sql=sql,
        bound_sql=bound.bound_sql,
        entities=tuple(sorted(bound.entities)),
        partial_columns=partial,
        decisions=tuple(decisions),
        views=views,
        physical_names=_physical_names(decisions),
    )


def _physical_names(decisions: list[DataAccess]) -> dict[str, str]:
    """Map physical table and head names to Entity ``table_name`` for error text."""
    found: dict[str, str] = {}
    for access in decisions:
        table_name = access.target.entity.table_name
        names = (
            access.target.physical_table,
            access.full.physical_table,
            access.head.physical,
        )
        for name in names:
            if isinstance(name, str) and name and name != table_name:
                found[name] = table_name
    return found


def _visible_relations(user: UserRecord) -> dict[str, str]:
    """Visible ``table_name`` values, including deprecated and not-serving ones.

    The placeholder relation is only for the probe bind. The bound statement
    uses each Entity's Profile View after the access decision.
    """

    entities = get_entity_store().list_all_entities()
    visible = readable_entity_ids(
        [entity.id for entity in entities],
        ReadScope(person=person_of(user), narrow=None),
    )
    return {
        entity.table_name: _PLACEHOLDER
        for entity in entities
        if entity.id in visible
    }


def _gate(
    sql: str,
    relations: dict[str, str],
    varying: dict[str, frozenset[str]] | None = None,
):
    try:
        return bind_entity_sql(
            sql, relations=relations, row_varying_columns=varying
        )
    except GateSqlNotFound as exc:
        raise _not_found(exc.name) from exc
    except GateSqlError as exc:
        raise EntitySqlInvalid(exc.message) from exc


def _not_found(table_name: str) -> EntityNotFound:
    return EntityNotFound(
        f"Business Entity with table_name '{table_name}' was not found"
    )
