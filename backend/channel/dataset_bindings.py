"""In-process AST binding of run-scoped dataset aliases in entity SQL."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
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
    "bind_dataset_sql",
    "prepare_entity_dataset_sql",
    "resolve_dataset_records",
    "validate_dataset_bindings",
]

_DIALECT = "postgres"
_ALIAS_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
SMALL_BINDING_MAX_ROWS = 10_000
SMALL_BINDING_MAX_BYTES = 4 * 1024 * 1024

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
    raw = config.get("datasets")
    if raw is None or raw == {}:
        return []
    if not isinstance(raw, Mapping):
        return [
            Problem(
                "CHANNEL_NODE_CONFIG_INVALID",
                "datasets must be an object mapping SQL aliases to dataset references",
                path=("datasets",),
            )
        ]
    source = config.get("source")
    if not isinstance(source, Mapping) or source.get("kind") != "entity":
        return [
            Problem(
                "CHANNEL_NODE_CONFIG_INVALID",
                "datasets is supported only when source is entity",
                path=("datasets",),
            )
        ]
    problems: list[Problem] = []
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


def prepare_entity_dataset_sql(
    sql: str,
    records: Mapping[str, DatasetRecord],
) -> tuple[str, Callable[[Any], str] | None]:
    """Rewrite ``sql`` for dataset aliases using a tiered materialization strategy.

    - Legacy ``pg_unlogged`` datasets are rewritten directly to their physical relation.
    - Small external datasets (``<= SMALL_BINDING_MAX_ROWS`` and ``<= SMALL_BINDING_MAX_BYTES``)
      are injected as pure-SQL ``unnest`` CTEs (zero PG DDL, zero catalog bloat).
    - Large external datasets return a ``prepare_conn(conn) -> str`` callback that loads
      each dataset into a transaction-scoped ``CREATE TEMP TABLE ... ON COMMIT DROP``
      via ``COPY FROM STDIN`` and returns the rewritten SQL.
    """
    if not records:
        return sql, None

    direct_bindings: dict[str, str] = {}
    small_records: list[tuple[str, str, DatasetRecord]] = []
    large_records: list[tuple[str, str, DatasetRecord]] = []

    for idx, (alias, record) in enumerate(records.items()):
        if record.storage_kind == "pg_unlogged" and record.relation:
            direct_bindings[alias] = record.relation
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
            direct_bindings[alias] = f'pg_temp.{_ident(temp_name)}'

    rewritten_sql = bind_dataset_sql(sql, direct_bindings)
    if small_records:
        rewritten_sql = _inject_small_dataset_ctes(rewritten_sql, small_records)

    if not large_records:
        return rewritten_sql, None

    def _prepare_conn(conn: Any) -> str:
        for _alias, temp_name, record in large_records:
            _create_and_copy_temp_table(conn, temp_name, record)
        return rewritten_sql

    return rewritten_sql, _prepare_conn


def _inject_small_dataset_ctes(
    sql: str,
    small_records: list[tuple[str, str, DatasetRecord]],
) -> str:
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
    new_ctes = [
        exp.CTE(
            this=parse(_small_dataset_cte_query(record), read=_DIALECT)[0],
            alias=exp.TableAlias(this=exp.to_identifier(cte_name)),
        )
        for _alias, cte_name, record in small_records
    ]
    existing_with = statement.args.get("with_")
    if existing_with is None:
        statement.set("with_", exp.With(expressions=new_ctes))
    else:
        existing_with.set("expressions", [*new_ctes, *existing_with.expressions])
    rendered = statement.sql(dialect=_DIALECT)
    return f"{rendered};" if trailing_semi else rendered


def _small_dataset_cte_query(record: DatasetRecord) -> str:
    cols = record.columns
    if not cols or record.row_count <= 0:
        selects = [f"CAST(NULL AS BIGINT) AS {_ident(ORD_COLUMN)}"]
        for col in cols:
            pg_t = pg_type_for_column(col)
            selects.append(f"CAST(NULL AS {pg_t}) AS {_ident(str(col['name']))}")
        return f"SELECT {', '.join(selects)} WHERE FALSE"

    ord_vals: list[int] = []
    col_names = [str(col["name"]) for col in cols]
    col_arrays: list[list[Any]] = [[] for _ in cols]
    for page in iter_dataset_record_chunks(record, chunk_size=SMALL_BINDING_MAX_ROWS):
        for order, row_dict in page:
            ord_vals.append(order)
            for idx, name in enumerate(col_names):
                col_arrays[idx].append(row_dict.get(name))

    if not ord_vals:
        selects = [f"CAST(NULL AS BIGINT) AS {_ident(ORD_COLUMN)}"]
        for col in cols:
            pg_t = pg_type_for_column(col)
            selects.append(f"CAST(NULL AS {pg_t}) AS {_ident(str(col['name']))}")
        return f"SELECT {', '.join(selects)} WHERE FALSE"

    ord_arr = f"ARRAY[{', '.join(str(v) for v in ord_vals)}]::bigint[]"
    unnest_args = [ord_arr]
    alias_cols = [_ident(ORD_COLUMN)]
    for idx, col in enumerate(cols):
        pg_t = pg_type_for_column(col)
        literals = ", ".join(_pg_literal(v, col, pg_t) for v in col_arrays[idx])
        unnest_args.append(f"ARRAY[{literals}]::{pg_t}[]")
        alias_cols.append(_ident(str(col["name"])))

    return f"SELECT * FROM unnest({', '.join(unnest_args)}) AS _ds({', '.join(alias_cols)})"


def _pg_literal(value: Any, col: Mapping[str, Any], pg_type: str) -> str:
    if value is None:
        return f"NULL::{pg_type}"
    normalized = str(col.get("normalized_type") or "string")
    if normalized == "boolean":
        return "TRUE" if value else "FALSE"
    if normalized == "integer":
        return str(int(value))
    if normalized == "number":
        fval = float(value)
        if not math.isfinite(fval):
            return f"'{fval}'::double precision"
        return repr(fval)
    if normalized == "decimal":
        return f"{_quote_str(str(value))}::{pg_type}"
    if normalized == "binary":
        raw = bytes(value) if not isinstance(value, bytes) else value
        return f"decode({_quote_str(raw.hex())}, 'hex')"
    if normalized == "json":
        text_val = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        return f"{_quote_str(text_val)}::{pg_type}"
    if isinstance(value, datetime):
        return f"{_quote_str(value.isoformat())}::{pg_type}"
    if isinstance(value, date):
        return f"{_quote_str(value.isoformat())}::{pg_type}"
    if isinstance(value, time):
        return f"{_quote_str(value.isoformat())}::{pg_type}"
    if isinstance(value, timedelta):
        return f"{_quote_str(f'{value.days} days {value.seconds} seconds {value.microseconds} microseconds')}::{pg_type}"
    return f"{_quote_str(str(value))}::{pg_type}"


def _quote_str(text_value: str) -> str:
    return "'" + text_value.replace("'", "''") + "'"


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
