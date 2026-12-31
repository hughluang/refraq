"""Entity SQL gate and name binding.

One PostgreSQL statement in, a bound statement or a rejection out. No database
access. Profile View lookup stays with the caller, who passes each visible
Entity ``table_name`` and the relation identifier to substitute.

The statement is parsed by PostgreSQL's own parser (``libpg_query`` via
``pglast``). Unquoted identifiers arrive already folded; quoted identifiers
keep the spelling the caller wrote.
"""

from __future__ import annotations

from collections.abc import Mapping, Set as AbstractSet
from dataclasses import dataclass, field

from pglast import ast, parse_sql
from pglast.enums import (
    LockClauseStrength,
    LockWaitPolicy,
    SetOperation,
    TransactionStmtKind,
    VariableSetKind,
)
from pglast.parser import ParseError, scan
from pglast.stream import RawStream

_LOCK_STRENGTH = {
    LockClauseStrength.LCS_FORUPDATE: "FOR UPDATE",
    LockClauseStrength.LCS_FORNOKEYUPDATE: "FOR NO KEY UPDATE",
    LockClauseStrength.LCS_FORSHARE: "FOR SHARE",
    LockClauseStrength.LCS_FORKEYSHARE: "FOR KEY SHARE",
}
_LOCK_WAIT = {
    LockWaitPolicy.LockWaitSkip: "SKIP LOCKED",
    LockWaitPolicy.LockWaitError: "NOWAIT",
}
_STATEMENT_LABELS = {
    "InsertStmt": "INSERT",
    "UpdateStmt": "UPDATE",
    "DeleteStmt": "DELETE",
    "MergeStmt": "MERGE",
    "CopyStmt": "COPY",
    "DropStmt": "DROP",
    "TruncateStmt": "TRUNCATE",
    "ExplainStmt": "EXPLAIN",
    "VacuumStmt": "VACUUM",
    "DoStmt": "DO",
    "LockStmt": "LOCK",
    "PrepareStmt": "PREPARE",
    "ExecuteStmt": "EXECUTE",
    "DeallocateStmt": "DEALLOCATE",
    "CallStmt": "CALL",
    "ListenStmt": "LISTEN",
    "UnlistenStmt": "UNLISTEN",
    "NotifyStmt": "NOTIFY",
    "FetchStmt": "FETCH",
    "GrantStmt": "GRANT",
    "GrantRoleStmt": "GRANT",
    "CreateStmt": "CREATE",
    "AlterTableStmt": "ALTER",
    "RenameStmt": "ALTER",
    "IndexStmt": "CREATE",
    "ViewStmt": "CREATE",
    "CreateTableAsStmt": "CREATE",
    "CreateSchemaStmt": "CREATE",
    "VariableShowStmt": "SHOW",
    "DeclareCursorStmt": "DECLARE",
    "RefreshMatViewStmt": "REFRESH MATERIALIZED VIEW",
    "CheckPointStmt": "CHECKPOINT",
    "CommentStmt": "COMMENT",
    "DiscardStmt": "DISCARD",
    "ReindexStmt": "REINDEX",
    "ClusterStmt": "CLUSTER",
    "LoadStmt": "LOAD",
}
_TRANSACTION_LABELS = {
    TransactionStmtKind.TRANS_STMT_BEGIN: "BEGIN",
    TransactionStmtKind.TRANS_STMT_START: "START TRANSACTION",
    TransactionStmtKind.TRANS_STMT_COMMIT: "COMMIT",
    TransactionStmtKind.TRANS_STMT_ROLLBACK: "ROLLBACK",
    TransactionStmtKind.TRANS_STMT_SAVEPOINT: "SAVEPOINT",
    TransactionStmtKind.TRANS_STMT_RELEASE: "RELEASE",
    TransactionStmtKind.TRANS_STMT_ROLLBACK_TO: "ROLLBACK",
    TransactionStmtKind.TRANS_STMT_PREPARE: "PREPARE",
    TransactionStmtKind.TRANS_STMT_COMMIT_PREPARED: "COMMIT",
    TransactionStmtKind.TRANS_STMT_ROLLBACK_PREPARED: "ROLLBACK",
}


class EntitySqlError(Exception):
    """A gate rejection. Callers map this; it is not an application error."""


class EntitySqlNotFound(EntitySqlError):
    """The relation name is unknown or not in the caller's visible set.

    ``name`` is the identifier text as written. Unquoted and quoted names that
    miss the visible set share this outcome.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.message = f"unknown name: {name}"
        super().__init__(self.message)


class EntitySqlInvalid(EntitySqlError):
    """The statement is not a single read-only Entity query.

    ``message`` names the rejected construct in English.
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class EntitySqlColumn:
    """One row-varying column the statement names."""

    table_name: str
    column: str


@dataclass(frozen=True, slots=True)
class EntitySqlBound:
    """A statement the gate accepted.

    ``bound_sql`` is the rewritten text. ``entities`` are the referenced
    Entity ``table_name`` values. ``partial_columns`` are the row-varying
    columns the statement names, including every row-varying column of an
    Entity selected with ``*``.
    """

    bound_sql: str
    entities: frozenset[str]
    partial_columns: frozenset[EntitySqlColumn]


@dataclass(slots=True)
class _Scope:
    parent: _Scope | None
    entities: dict[str, str] = field(default_factory=dict)
    blockers: set[str] = field(default_factory=set)


@dataclass(slots=True)
class _SqlText:
    sql: str
    tokens: tuple[object, ...]
    relations: dict[int, str] = field(default_factory=dict)
    aliases: dict[int, str] = field(default_factory=dict)
    referenced: set[str] = field(default_factory=set)
    columns: set[EntitySqlColumn] = field(default_factory=set)
    varying: Mapping[str, frozenset[str]] = field(default_factory=dict)
    parsed_relations: dict[str, str] = field(default_factory=dict)


class _BoundStream(RawStream):
    """Serialize a rewritten statement, keeping caller relation text and alias spelling."""

    def __init__(self, source: _SqlText) -> None:
        super().__init__(special_functions=True)
        self._source = source

    def print_node(self, node, is_name=False, is_symbol=False):  # type: ignore[no-untyped-def]
        if isinstance(node, ast.RangeVar):
            relation = self._source.relations.get(id(node))
            if relation is not None:
                if not node.inh:
                    self.write("ONLY ")
                self.write(relation)
                if node.alias is not None:
                    self.write(" AS ")
                    self.print_node(node.alias)
                self.separator()
                return
        if isinstance(node, ast.Alias):
            spelling = self._source.aliases.get(id(node))
            if spelling is not None:
                self.write(spelling)
                self.separator()
                if node.colnames:
                    self.write(" ")
                    with self.expression(True):
                        self.print_name(node.colnames, ",")
                return
        super().print_node(node, is_name=is_name, is_symbol=is_symbol)


def bind_entity_sql(
    sql: str,
    *,
    relations: Mapping[str, str],
    row_varying_columns: Mapping[str, AbstractSet[str]] | None = None,
) -> EntitySqlBound:
    """Gate ``sql`` and bind each visible Entity reference.

    ``relations`` maps a visible Entity ``table_name`` to the caller's
    relation identifier (the Profile View), for example
    ``"entity_access"."orders__p_ab12"``. Keys are the visible set. A
    referenced name that is not a key is not found, whether or not an Entity
    by that name exists.

    ``row_varying_columns`` maps a ``table_name`` to the column names that
    vary by row. A missing key means that Entity has none. Unquoted SQL
    identifiers are folded to lower case before they are matched; quoted
    identifiers are matched as written. ``table_name`` keys are already the
    caller's canonical names.
    """
    statement = _parse_one(sql)
    source = _SqlText(
        sql=sql,
        tokens=tuple(scan(sql)),
        varying={
            name: frozenset(columns)
            for name, columns in (row_varying_columns or {}).items()
        },
    )
    _reject_table_command(statement, source)
    _reject_statement(statement)
    _walk_reject(statement, source)
    _bind_query(statement, None, set(), source, relations, frozenset())
    rendered = _BoundStream(source)(statement).strip()
    return EntitySqlBound(
        bound_sql=rendered,
        entities=frozenset(source.referenced),
        partial_columns=frozenset(source.columns),
    )


def _parse_one(sql: str) -> ast.Node:
    if not sql.strip():
        raise EntitySqlInvalid("SQL statement is empty")
    try:
        statements = parse_sql(sql)
    except ParseError as exc:
        raise EntitySqlInvalid(_plain_invalid_sql(exc)) from exc
    if not statements:
        raise EntitySqlInvalid("SQL statement is empty")
    if len(statements) > 1:
        raise EntitySqlInvalid("Multiple statements are not allowed")
    return statements[0].stmt


def _plain_invalid_sql(exc: ParseError) -> str:
    detail = " ".join(str(exc).split())
    if not detail:
        detail = "SQL could not be parsed"
    return f"Invalid SQL: {detail}"


def _reject_table_command(statement: ast.Node, source: _SqlText) -> None:
    """``TABLE name`` parses as ``SELECT * FROM name``. The keyword is the difference."""
    if not isinstance(statement, ast.SelectStmt):
        return
    for token in source.tokens:
        if token.name == "TABLE" and token.kind == "RESERVED_KEYWORD":  # type: ignore[attr-defined]
            raise EntitySqlInvalid("TABLE is not allowed")


def _reject_statement(statement: ast.Node) -> None:
    if isinstance(statement, ast.SelectStmt):
        return
    raise EntitySqlInvalid(f"{_statement_label(statement)} is not allowed")


def _statement_label(statement: ast.Node) -> str:
    if isinstance(statement, ast.TransactionStmt):
        return _TRANSACTION_LABELS.get(statement.kind, "TRANSACTION")
    if isinstance(statement, ast.VariableSetStmt):
        if statement.kind in (VariableSetKind.VAR_RESET, VariableSetKind.VAR_RESET_ALL):
            return "RESET"
        return "SET"
    name = type(statement).__name__
    label = _STATEMENT_LABELS.get(name)
    if label is not None:
        return label
    if name.startswith("Create"):
        return "CREATE"
    if name.startswith("Alter"):
        return "ALTER"
    if name.startswith("Drop"):
        return "DROP"
    return "SQL"


def _walk_reject(node: object, source: _SqlText) -> None:
    if node is None or isinstance(node, (str, int, float, bool)):
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _walk_reject(item, source)
        return
    if isinstance(node, ast.TypeCast):
        _reject_cast(node)
    elif isinstance(node, ast.FuncCall):
        _reject_function(node, source)
    elif isinstance(node, ast.ParamRef):
        raise EntitySqlInvalid("Parameters are not allowed")
    if not isinstance(node, ast.Node):
        return
    slots = getattr(type(node), "__slots__", None)
    if not isinstance(slots, dict):
        return
    for name in slots:
        _walk_reject(getattr(node, name), source)


def _reject_cast(node: ast.TypeCast) -> None:
    names = _type_names(node.typeName)
    if not names:
        return
    leaf = names[-1].lower()
    if leaf == "oid" or leaf.startswith("reg"):
        shown = ".".join(part.lower() for part in names)
        raise EntitySqlInvalid(f"Cast to {shown} is not allowed")


def _type_names(type_name: ast.TypeName | None) -> list[str]:
    if type_name is None or not type_name.names:
        return []
    return [item.sval for item in type_name.names if isinstance(item, ast.String)]


def _reject_function(node: ast.FuncCall, source: _SqlText) -> None:
    """Reject a schema the caller wrote, then a blocked leaf name.

    The parser stores SQL syntax such as ``LIKE ... ESCAPE`` and ``SIMILAR TO``
    as ``pg_catalog`` functions. Those nodes are not calls the caller wrote:
    their source location is the syntax keyword. A missing location is rejected.
    """
    parts = [item.sval for item in node.funcname if isinstance(item, ast.String)]
    if not parts:
        return
    if len(parts) > 1 and _caller_wrote_schema(source, node, parts[0]):
        raise EntitySqlInvalid(
            f"Schema-qualified function {'.'.join(parts)} is not allowed"
        )
    if _blocked_function(parts[-1]):
        raise EntitySqlInvalid(f"Function {parts[-1]} is not allowed")


def _caller_wrote_schema(source: _SqlText, node: ast.FuncCall, schema: str) -> bool:
    """True when the source token spells ``schema``. An unreadable location counts as written."""
    location = node.location if isinstance(node.location, int) else None
    raw = _token_text(source, location)
    if raw is None:
        return True
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1].replace('""', '"') == schema
    return raw.lower() == schema.lower()


def _blocked_function(name: str) -> bool:
    folded = name.lower()
    if folded in {"set_config", "current_setting"}:
        return True
    if folded.startswith("pg_"):
        return True
    if folded.startswith("has_") and folded.endswith("_privilege"):
        return True
    if folded.startswith("to_reg"):
        return True
    if folded.startswith("lo_"):
        return True
    if folded.startswith("dblink"):
        return True
    if folded.startswith(
        ("query_to_xml", "table_to_xml", "cursor_to_xml", "schema_to_xml", "database_to_xml")
    ):
        return True
    return False


def _bind_query(
    statement: ast.Node,
    parent: _Scope | None,
    ctes: set[str],
    source: _SqlText,
    relations: Mapping[str, str],
    defining: frozenset[str],
) -> None:
    if not isinstance(statement, ast.SelectStmt):
        raise EntitySqlInvalid(f"{_statement_label(statement)} is not allowed")
    if statement.valuesLists:
        raise EntitySqlInvalid("VALUES is not allowed")
    if statement.intoClause is not None:
        raise EntitySqlInvalid("SELECT INTO is not allowed")
    if statement.lockingClause:
        raise EntitySqlInvalid(
            f"Row locking ({_lock_label(statement.lockingClause[0])}) is not allowed"
        )
    visible = set(ctes)
    if statement.withClause is not None:
        running = set(ctes)
        for cte in statement.withClause.ctes:
            body = set(running)
            body_defining = defining
            if statement.withClause.recursive:
                body.add(cte.ctename)
            elif cte.ctename:
                body_defining = defining | {cte.ctename}
            _bind_query(cte.ctequery, parent, body, source, relations, body_defining)
            running.add(cte.ctename)
        visible = running
    if statement.op != SetOperation.SETOP_NONE:
        _bind_query(statement.larg, parent, visible, source, relations, defining)
        _bind_query(statement.rarg, parent, visible, source, relations, defining)
        _walk_expr(statement.sortClause, parent, visible, source, relations, defining)
        _walk_expr(statement.limitOffset, parent, visible, source, relations, defining)
        _walk_expr(statement.limitCount, parent, visible, source, relations, defining)
        return
    scope = _Scope(parent)
    if statement.fromClause:
        for item in statement.fromClause:
            _register_from(item, scope, visible, source, relations, defining)
    for clause in (
        statement.distinctClause,
        statement.targetList,
        statement.fromClause,
        statement.whereClause,
        statement.groupClause,
        statement.havingClause,
        statement.windowClause,
        statement.sortClause,
        statement.limitOffset,
        statement.limitCount,
    ):
        _walk_expr(clause, scope, visible, source, relations, defining)


def _lock_label(clause: ast.LockingClause) -> str:
    strength = _LOCK_STRENGTH.get(clause.strength, "FOR UPDATE")
    extras: list[str] = []
    if clause.lockedRels:
        names = [rel.relname for rel in clause.lockedRels if rel.relname]
        if names:
            extras.append("OF " + ", ".join(names))
    wait = _LOCK_WAIT.get(clause.waitPolicy)
    if wait:
        extras.append(wait)
    if not extras:
        return strength
    return strength + " " + " ".join(extras)


def _register_from(
    item: object,
    scope: _Scope,
    ctes: set[str],
    source: _SqlText,
    relations: Mapping[str, str],
    defining: frozenset[str],
) -> None:
    if isinstance(item, ast.JoinExpr):
        _register_from(item.larg, scope, ctes, source, relations, defining)
        _register_from(item.rarg, scope, ctes, source, relations, defining)
        if item.alias is not None and item.alias.aliasname:
            scope.blockers.add(item.alias.aliasname)
        return
    if isinstance(item, ast.RangeTableSample):
        _register_from(item.relation, scope, ctes, source, relations, defining)
        return
    if isinstance(item, (ast.RangeSubselect, ast.RangeFunction)):
        if item.alias is not None and item.alias.aliasname:
            scope.blockers.add(item.alias.aliasname)
        return
    if not isinstance(item, ast.RangeVar):
        return
    _classify_range(item, scope, ctes, source, relations, defining)


def _classify_range(
    table: ast.RangeVar,
    scope: _Scope,
    ctes: set[str],
    source: _SqlText,
    relations: Mapping[str, str],
    defining: frozenset[str],
) -> None:
    if table.schemaname or table.catalogname:
        raise EntitySqlInvalid(
            "Schema-qualified relation "
            f"{_qualified_label(source, table.location, _name_count(table))} is not allowed"
        )
    folded = table.relname or ""
    source_key = table.alias.aliasname if table.alias is not None and table.alias.aliasname else folded
    if folded in ctes:
        if source_key:
            scope.blockers.add(source_key)
        return
    relation = relations.get(folded)
    if relation is None:
        written = _written_name(source, table.location, folded)
        if folded in defining:
            raise EntitySqlInvalid(
                f"Self-referencing CTE '{written}' requires WITH RECURSIVE"
            )
        raise EntitySqlNotFound(written)
    _remember_relation(relation, source)
    if table.alias is None:
        spelling = _token_text(source, table.location) or folded
        table.alias = ast.Alias(folded)
        source.aliases[id(table.alias)] = spelling
    source.relations[id(table)] = source.parsed_relations[relation]
    source.referenced.add(folded)
    if source_key:
        scope.entities[source_key] = folded


def _name_count(table: ast.RangeVar) -> int:
    count = 1
    if table.schemaname:
        count += 1
    if table.catalogname:
        count += 1
    return count


def _remember_relation(text: str, source: _SqlText) -> None:
    if text in source.parsed_relations:
        return
    source.parsed_relations[text] = _parse_relation(text)


def _parse_relation(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"relation identifier is not a table: {text}")
    try:
        statements = parse_sql(f"SELECT 1 FROM {text}")
    except ParseError as exc:
        raise ValueError(f"relation identifier is not a table: {text}") from exc
    if len(statements) != 1 or not isinstance(statements[0].stmt, ast.SelectStmt):
        raise ValueError(f"relation identifier is not a table: {text}")
    from_clause = statements[0].stmt.fromClause or ()
    table = from_clause[0] if len(from_clause) == 1 else None
    if (
        not isinstance(table, ast.RangeVar)
        or not table.relname
        or table.alias is not None
        or not table.inh
    ):
        raise ValueError(f"relation identifier is not a table: {text}")
    return text.strip()


def _walk_expr(
    node: object,
    scope: _Scope | None,
    ctes: set[str],
    source: _SqlText,
    relations: Mapping[str, str],
    defining: frozenset[str],
) -> None:
    if node is None or isinstance(node, (str, int, float, bool)):
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _walk_expr(item, scope, ctes, source, relations, defining)
        return
    if isinstance(node, ast.SelectStmt):
        _bind_query(node, scope, ctes, source, relations, defining)
        return
    if isinstance(node, ast.ColumnRef):
        _attribute_column(node, scope, source)
        return
    if not isinstance(node, ast.Node):
        return
    slots = getattr(type(node), "__slots__", None)
    if not isinstance(slots, dict):
        return
    for name in slots:
        _walk_expr(getattr(node, name), scope, ctes, source, relations, defining)


def _attribute_column(node: ast.ColumnRef, scope: _Scope | None, source: _SqlText) -> None:
    fields = node.fields or ()
    names = [item.sval for item in fields if isinstance(item, ast.String)]
    if len(fields) >= 3 and all(isinstance(item, ast.String) for item in fields):
        raise EntitySqlInvalid(
            "Schema-qualified relation "
            f"{_qualified_label(source, node.location, 2)} is not allowed"
        )
    if any(isinstance(item, ast.A_Star) for item in fields):
        qualifier = names[0] if names else None
        _add_star(scope, qualifier, source)
        return
    if len(names) >= 2:
        entity = _lookup_qualified(scope, names[-2])
        column = names[-1]
        if entity is not None and column in source.varying.get(entity, frozenset()):
            source.columns.add(EntitySqlColumn(entity, column))
        return
    if len(names) == 1:
        for entity in _lookup_unqualified(scope, names[0], source.varying):
            source.columns.add(EntitySqlColumn(entity, names[0]))


def _add_star(scope: _Scope | None, qualifier: str | None, source: _SqlText) -> None:
    if qualifier is None:
        names = set(scope.entities.values()) if scope is not None else set()
    else:
        entity = _lookup_qualified(scope, qualifier)
        names = set() if entity is None else {entity}
    for entity in names:
        for column in source.varying.get(entity, frozenset()):
            source.columns.add(EntitySqlColumn(entity, column))


def _lookup_qualified(scope: _Scope | None, key: str) -> str | None:
    current = scope
    while current is not None:
        if key in current.entities:
            return current.entities[key]
        if key in current.blockers:
            return None
        current = current.parent
    return None


def _lookup_unqualified(
    scope: _Scope | None,
    column: str,
    varying: Mapping[str, frozenset[str]],
) -> list[str]:
    current = scope
    while current is not None:
        hits: list[str] = []
        seen: set[str] = set()
        for entity in current.entities.values():
            if entity in seen:
                continue
            seen.add(entity)
            if column in varying.get(entity, frozenset()):
                hits.append(entity)
        if hits:
            return hits
        current = current.parent
    return []


def _qualified_label(source: _SqlText, location: int | None, count: int) -> str:
    index = _token_index(source, location)
    if index is None:
        return "unknown"
    parts: list[str] = []
    cursor = index
    for part in range(count):
        if cursor >= len(source.tokens):
            break
        token = source.tokens[cursor]
        parts.append(source.sql[token.start : token.end + 1])  # type: ignore[attr-defined]
        cursor += 1
        if part + 1 < count and cursor < len(source.tokens):
            dot = source.tokens[cursor]
            if dot.name == "ASCII_46":  # type: ignore[attr-defined]
                cursor += 1
    return ".".join(parts)


def _written_name(source: _SqlText, location: int | None, fallback: str) -> str:
    text = _token_text(source, location)
    if text is None:
        return fallback
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('""', '"')
    return text


def _token_text(source: _SqlText, location: int | None) -> str | None:
    index = _token_index(source, location)
    if index is None:
        return None
    token = source.tokens[index]
    return source.sql[token.start : token.end + 1]  # type: ignore[attr-defined]


def _token_index(source: _SqlText, location: int | None) -> int | None:
    if location is None:
        return None
    for index, token in enumerate(source.tokens):
        if token.start == location:  # type: ignore[attr-defined]
            return index
    return None


__all__ = [
    "EntitySqlBound",
    "EntitySqlColumn",
    "EntitySqlError",
    "EntitySqlInvalid",
    "EntitySqlNotFound",
    "bind_entity_sql",
]
