"""In-process AST binding of run-scoped dataset aliases in entity SQL."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from backend.channel.dataset_ref import DATASET_REFERENCE_SCHEMA
from backend.channel.dataset_registry import (
    DatasetRecord,
    DatasetRegistry,
    dataset_belongs_to_run,
    get_dataset_store,
    iter_dataset_record_chunks,
    postgres_relation,
)
from backend.channel.dataset_storage.types import pg_type_for_column
from backend.core.time import utc_now
from backend.entity.datasets import ORD_COLUMN

if TYPE_CHECKING:
    from backend.channel.nodes.spec import EngineHooks, NodeResult, Problem


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

__all__ = [
    "DATASETS_CONFIG_SCHEMA",
    "SMALL_BINDING_MAX_BYTES",
    "SMALL_BINDING_MAX_ROWS",
    "BoundEntityQuery",
    "bind_dataset_sql",
    "bind_entity_query",
    "resolve_dataset_records",
    "validate_dataset_bindings",
]

_DIALECT = "postgres"
_ALIAS_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
SMALL_BINDING_MAX_ROWS = 5_000
SMALL_BINDING_MAX_BYTES = 2 * 1024 * 1024
_AUTOCOMMIT_DATASETS = "datasets cannot be used when autocommit is true"

DATASETS_CONFIG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Datasets",
    "description": (
        "SQL table aliases mapped to dataset references. "
        "Available only when source is entity. "
        "Each alias exposes _ord (1 to count), the table's only index."
    ),
    "additionalProperties": {
        "type": "string",
        "minLength": 1,
        "x-refraq-template": DATASET_REFERENCE_SCHEMA,
    },
}


def validate_dataset_bindings(config: Mapping[str, Any]) -> list[Problem]:
    """Validate optional ``datasets`` alias map in node configuration."""
    from backend.channel.nodes.spec import Problem

    raw = config.get("datasets")
    autocommit_problem = _autocommit_problem(config, raw)
    if raw is None or raw == {}:
        return [autocommit_problem] if autocommit_problem is not None else []
    if not isinstance(raw, Mapping):
        problems = [
            Problem(
                "CHANNEL_NODE_CONFIG_INVALID",
                "datasets must be an object mapping SQL aliases to dataset references",
                path=("datasets",),
            )
        ]
        if autocommit_problem is not None:
            problems.append(autocommit_problem)
        return problems
    source = config.get("source")
    if not isinstance(source, Mapping) or source.get("kind") != "entity":
        problems = [
            Problem(
                "CHANNEL_NODE_CONFIG_INVALID",
                "datasets is supported only when source is entity",
                path=("datasets",),
            )
        ]
        if autocommit_problem is not None:
            problems.append(autocommit_problem)
        return problems
    problems = []
    if autocommit_problem is not None:
        problems.append(autocommit_problem)
    for alias in raw:
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            problems.append(
                Problem(
                    "CHANNEL_NODE_CONFIG_INVALID",
                    f"Dataset alias is not a valid SQL identifier: {alias}",
                    path=("datasets", str(alias)),
                )
            )
    return problems


def _autocommit_problem(config: Mapping[str, Any], raw: Any) -> Problem | None:
    from backend.channel.nodes.spec import Problem

    if config.get("autocommit") is not True or raw in (None, {}):
        return None
    return Problem(
        "CHANNEL_NODE_CONFIG_INVALID",
        _AUTOCOMMIT_DATASETS,
        path=("autocommit",),
    )


def resolve_dataset_records(
    raw: Any,
    hooks: EngineHooks,
) -> tuple[dict[str, DatasetRecord], NodeResult | None]:
    """Render and verify ``datasets`` templates into DatasetRecord objects."""
    if raw is None or raw == {}:
        return {}, None
    if not isinstance(raw, Mapping):
        return {}, NodeResult(
            status="failed",
            error_code="CHANNEL_NODE_CONFIG_INVALID",
            error_message="datasets must be an object",
        )
    store = get_dataset_store()
    registry = DatasetRegistry(store)
    records: dict[str, DatasetRecord] = {}
    from backend.channel.node_support import render_field
    from backend.channel.nodes.spec import NodeResult

    for alias, tmpl in raw.items():
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            return {}, NodeResult(
                status="failed",
                error_code="CHANNEL_NODE_CONFIG_INVALID",
                error_message=f"Dataset alias is not a valid SQL identifier: {alias}",
            )
        ref, error = render_field(
            hooks, tmpl, DATASET_REFERENCE_SCHEMA, path=f"datasets.{alias}"
        )
        if error is not None:
            return {}, error
        dataset_id = ref.get("dataset_id")
        if not isinstance(dataset_id, str) or dataset_id == "":
            return {}, _unavailable("not_found")
        record = store.get(dataset_id)
        if record is None:
            return {}, _unavailable("not_found")
        if not dataset_belongs_to_run(record, hooks.run_id):
            return {}, _unavailable("foreign_run")
        if record.expires_at is not None and record.expires_at <= utc_now():
            return {}, _unavailable("expired")
        if record.status != "ready":
            return {}, _unavailable("not_found")
        if registry.is_lost(dataset_id):
            return {}, _unavailable("lost")
        records[alias] = record
    return records, None


@dataclass(frozen=True)
class BoundEntityQuery:
    """One entity statement with dataset aliases already resolved.

    ``sql`` is the statement the driver runs. ``params`` is the full bound
    parameter list, dataset arrays first. ``prepare`` loads large datasets
    into transaction-scoped temporary tables and is a no-op for every other
    statement.
    """

    sql: str
    params: tuple[Any, ...] | None
    prepare: Callable[[Any], None] | None


def bind_entity_query(
    sql: str,
    records: Mapping[str, DatasetRecord],
    *,
    user_params: Sequence[Any] | None = None,
    autocommit: bool = False,
) -> BoundEntityQuery:
    """Resolve dataset aliases without exposing the small-set and large-set paths.

    Small external datasets become parameterized ``unnest`` CTEs. Large ones
    are loaded by ``prepare`` into ``CREATE TEMP TABLE ... ON COMMIT DROP``.
    ``autocommit`` with any dataset is rejected because that temporary table
    would disappear before the statement runs.
    """
    if autocommit and records:
        raise ValueError(_AUTOCOMMIT_DATASETS)
    if not records:
        params = None if user_params is None else tuple(user_params)
        return BoundEntityQuery(sql=sql, params=params, prepare=None)

    shielded, user_tokens = _shield_user_placeholders(sql)
    direct_bindings: dict[str, str] = {}
    small_records: list[tuple[str, str, DatasetRecord]] = []
    large_records: list[tuple[str, str, DatasetRecord]] = []
    for idx, (alias, record) in enumerate(records.items()):
        relation = postgres_relation(record)
        if relation is not None:
            direct_bindings[alias] = relation
        elif (
            record.row_count <= SMALL_BINDING_MAX_ROWS
            and record.size_bytes <= SMALL_BINDING_MAX_BYTES
        ):
            cte_name = f"__refraq_ds_{idx}"
            small_records.append((alias, cte_name, record))
            direct_bindings[alias] = cte_name
        else:
            temp_name = f"ds_bind_{idx}"
            large_records.append((alias, temp_name, record))
            direct_bindings[alias] = f"pg_temp.{_ident(temp_name)}"

    rewritten = bind_dataset_sql(shielded, direct_bindings)
    bind_params: list[Any] = []
    if small_records:
        rewritten, bind_params = _inject_small_dataset_ctes(rewritten, small_records)
    rewritten = _restore_user_placeholders(rewritten, user_tokens)
    for index in range(len(bind_params)):
        rewritten = rewritten.replace(f'"__refraq_bind_{index}__"', "%s", 1)
    if user_params is None and not bind_params:
        params: tuple[Any, ...] | None = None
    else:
        params = tuple(bind_params) + tuple(user_params or ())
    prepare = None
    if large_records:
        captured = tuple(large_records)

        def prepare(conn: Any, _large: tuple[tuple[str, str, DatasetRecord], ...] = captured) -> None:
            for _alias, temp_name, record in _large:
                _create_and_copy_temp_table(conn, temp_name, record)

    return BoundEntityQuery(sql=rewritten, params=params, prepare=prepare)


def _shield_user_placeholders(sql: str) -> tuple[str, list[str]]:
    """Replace driver placeholders so sqlglot can re-render the statement."""
    out: list[str] = []
    tokens: list[str] = []
    index = 0
    while index < len(sql):
        if sql.startswith("%%", index):
            out.append("%%")
            index += 2
            continue
        if sql.startswith("%s", index):
            tokens.append("%s")
            out.append(f'"__refraq_user_{len(tokens) - 1}__"')
            index += 2
            continue
        if sql.startswith("%(", index):
            end = sql.find(")s", index)
            if end != -1:
                tokens.append(sql[index : end + 2])
                out.append(f'"__refraq_user_{len(tokens) - 1}__"')
                index = end + 2
                continue
        out.append(sql[index])
        index += 1
    return "".join(out), tokens


def _restore_user_placeholders(sql: str, tokens: list[str]) -> str:
    restored = sql
    for index, token in enumerate(tokens):
        restored = restored.replace(f'"__refraq_user_{index}__"', token, 1)
    return restored


def _inject_small_dataset_ctes(
    sql: str,
    small_records: list[tuple[str, str, DatasetRecord]],
) -> tuple[str, list[Any]]:
    cleaned = (sql or "").strip()
    trailing_semi = cleaned.endswith(";")
    body = cleaned[:-1].strip() if trailing_semi else cleaned
    statements = [
        item
        for item in parse(body, read=_DIALECT)
        if item is not None and not isinstance(item, exp.Semicolon)
    ]
    if len(statements) != 1:
        raise ValueError("SQL must be a single statement when datasets are bound")
    statement = statements[0]
    params: list[Any] = []
    new_ctes: list[exp.CTE] = []
    for _alias, cte_name, record in small_records:
        cte_sql, cte_params = _small_dataset_cte_query(record, param_offset=len(params))
        params.extend(cte_params)
        parsed = [item for item in parse(cte_sql, read=_DIALECT) if item is not None]
        new_ctes.append(
            exp.CTE(
                this=parsed[0],
                alias=exp.TableAlias(this=exp.to_identifier(cte_name)),
            )
        )
    existing_with = statement.args.get("with_")
    if existing_with is None:
        statement.set("with_", exp.With(expressions=new_ctes))
    else:
        existing_with.set("expressions", [*new_ctes, *existing_with.expressions])
    rendered = statement.sql(dialect=_DIALECT)
    sql_out = f"{rendered};" if trailing_semi else rendered
    return sql_out, params


def _small_dataset_cte_query(
    record: DatasetRecord, *, param_offset: int
) -> tuple[str, list[Any]]:
    cols = record.columns
    if not cols or record.row_count <= 0:
        return _empty_dataset_select(cols), []

    ord_vals: list[int] = []
    col_names = [str(col["name"]) for col in cols]
    col_arrays: list[list[Any]] = [[] for _ in cols]
    for page in iter_dataset_record_chunks(record, chunk_size=SMALL_BINDING_MAX_ROWS):
        for order, row_dict in page:
            ord_vals.append(order)
            for idx, name in enumerate(col_names):
                col_arrays[idx].append(_param_cell(row_dict.get(name), cols[idx]))

    if not ord_vals:
        return _empty_dataset_select(cols), []

    params: list[Any] = [ord_vals]
    unnest_args = [_bind_cast(param_offset, "bigint")]
    alias_cols = [_ident(ORD_COLUMN)]
    for idx, col in enumerate(cols):
        params.append(col_arrays[idx])
        unnest_args.append(_bind_cast(param_offset + len(params) - 1, pg_type_for_column(col)))
        alias_cols.append(_ident(str(col["name"])))
    sql = (
        f"SELECT * FROM unnest({', '.join(unnest_args)}) "
        f"AS _ds({', '.join(alias_cols)})"
    )
    return sql, params


def _bind_cast(index: int, pg_type: str) -> str:
    return f'CAST("__refraq_bind_{index}__" AS {pg_type}[])'


def _empty_dataset_select(cols: list[dict[str, Any]]) -> str:
    selects = [f"CAST(NULL AS BIGINT) AS {_ident(ORD_COLUMN)}"]
    for col in cols:
        pg_t = pg_type_for_column(col)
        selects.append(f"CAST(NULL AS {pg_t}) AS {_ident(str(col['name']))}")
    return f"SELECT {', '.join(selects)} WHERE FALSE"


def _param_cell(value: Any, col: Mapping[str, Any]) -> Any:
    if value is None:
        return None
    if str(col.get("normalized_type")) == "json" and not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if str(col.get("normalized_type")) == "binary" and not isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return value


def _create_and_copy_temp_table(
    conn: Any,
    temp_name: str,
    record: DatasetRecord,
) -> None:
    cols = record.columns
    col_defs = [f"{_ident(ORD_COLUMN)} bigint PRIMARY KEY"]
    col_names: list[str] = []
    for col in cols:
        name = str(col["name"])
        pg_t = pg_type_for_column(col)
        col_defs.append(f"{_ident(name)} {pg_t}")
        col_names.append(name)
    table_ref = f"pg_temp.{_ident(temp_name)}"
    conn.exec_driver_sql(
        f"CREATE TEMP TABLE {table_ref} ({', '.join(col_defs)}) ON COMMIT DROP"
    )
    if record.row_count <= 0:
        return
    copy_cols = ", ".join([_ident(ORD_COLUMN), *(_ident(n) for n in col_names)])
    raw = conn.connection.driver_connection
    with raw.cursor() as cursor:
        with cursor.copy(f"COPY {table_ref} ({copy_cols}) FROM STDIN") as copy:
            for page in iter_dataset_record_chunks(record, chunk_size=5000):
                for order, row_dict in page:
                    values = [
                        _copy_cell(row_dict.get(col_names[idx]), cols[idx])
                        for idx in range(len(col_names))
                    ]
                    copy.write_row((order, *values))


def _copy_cell(value: Any, col: Mapping[str, Any]) -> Any:
    if value is None:
        return None
    if str(col.get("normalized_type")) == "json" and not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def bind_dataset_sql(sql: str, bindings: Mapping[str, str]) -> str:
    """Rewrite unshadowed unqualified dataset table aliases to physical relations."""
    if not bindings:
        return sql
    cleaned = (sql or "").strip()
    trailing_semi = cleaned.endswith(";")
    body = cleaned[:-1].strip() if trailing_semi else cleaned
    if not body:
        raise ValueError("SQL must be a single statement when datasets are bound")
    try:
        statements = [
            item
            for item in parse(body, read=_DIALECT)
            if item is not None and not isinstance(item, exp.Semicolon)
        ]
    except SqlglotError as exc:
        raise ValueError(f"SQL could not be parsed for dataset binding: {exc}") from exc
    if len(statements) != 1:
        raise ValueError("SQL must be a single statement when datasets are bound")
    statement = statements[0]
    lowered = {key.lower(): value for key, value in bindings.items()}
    parsed_relations: dict[str, exp.Table] = {}
    for scope in traverse_scope(statement):
        cte_names = _cte_folded_names(scope)
        for table in scope.tables:
            if not isinstance(table.this, exp.Identifier):
                continue
            if table.args.get("db") or table.args.get("catalog"):
                continue
            folded = _fold_identifier(table.this)
            if folded in cte_names:
                continue
            relation_sql = _match_binding(table.this, bindings, lowered)
            if relation_sql is None:
                continue
            _rewrite_table(table, relation_sql, parsed_relations)
    rewritten = statement.sql(dialect=_DIALECT)
    return f"{rewritten};" if trailing_semi else rewritten


def _unavailable(reason: str) -> NodeResult:
    from backend.channel.nodes.spec import NodeResult

    return NodeResult(
        status="failed",
        error_code="CHANNEL_DATASET_UNAVAILABLE",
        error_message="Dataset is not available",
        error_detail={"reason": reason},
    )


def _fold_identifier(ident_expr: exp.Identifier) -> str:
    return ident_expr.this if ident_expr.quoted else ident_expr.this.lower()


def _cte_folded_names(scope: Scope) -> set[str]:
    names: set[str] = set()
    for cte in scope.ctes:
        alias = cte.args.get("alias")
        if isinstance(alias, exp.TableAlias) and isinstance(alias.this, exp.Identifier):
            names.add(_fold_identifier(alias.this))
    for name in scope.cte_sources:
        names.add(name.lower())
    return names


def _match_binding(
    ident_expr: exp.Identifier,
    bindings: Mapping[str, str],
    lowered: Mapping[str, str],
) -> str | None:
    if ident_expr.quoted:
        return bindings.get(ident_expr.this)
    name = ident_expr.this.lower()
    return bindings.get(name) or lowered.get(name)


def _rewrite_table(
    table: exp.Table,
    relation_sql: str,
    parsed: dict[str, exp.Table],
) -> None:
    relation = _relation_table(relation_sql, parsed)
    if table.args.get("alias") is None:
        table.set("alias", exp.TableAlias(this=table.this.copy()))
    table.set("this", relation.this.copy())
    db = relation.args.get("db")
    table.set("db", db.copy() if isinstance(db, exp.Expression) else None)
    catalog = relation.args.get("catalog")
    table.set("catalog", catalog.copy() if isinstance(catalog, exp.Expression) else None)


def _relation_table(text_val: str, parsed: dict[str, exp.Table]) -> exp.Table:
    found = parsed.get(text_val)
    if found is not None:
        return found
    statements = [
        item
        for item in parse(f"SELECT 1 FROM {text_val}", read=_DIALECT)
        if item is not None and not isinstance(item, exp.Semicolon)
    ]
    source = statements[0].args.get("from_") if len(statements) == 1 else None
    table = source.this if source is not None else None
    if not isinstance(table, exp.Table) or not isinstance(table.this, exp.Identifier):
        raise ValueError(f"relation identifier is not a table: {text_val}")
    parsed[text_val] = table
    return table
