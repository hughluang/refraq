"""Best-effort entity-database table references from one channel SQL text.

PostgreSQL's parser (``pglast``) classifies each relation. A statement that
does not parse yields no references and does not raise.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping

from pglast import ast, parse_sql
from pglast.enums import SetOperation
from pglast.parser import ParseError

_ENTITY_SCHEMA = "entity_data"
_DOLLAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_STATEMENTS = (
    ast.SelectStmt,
    ast.InsertStmt,
    ast.UpdateStmt,
    ast.DeleteStmt,
    ast.MergeStmt,
    ast.TruncateStmt,
    ast.CopyStmt,
)


def _returning_clause(statement: ast.Node):
    """pglast 7 stores RETURNING on returningList; pglast 8 uses returningClause."""
    clause = getattr(statement, "returningList", None)
    if clause is None:
        clause = getattr(statement, "returningClause", None)
    return clause


def extract_sql_table_refs(
    sql: str,
    *,
    dataset_aliases: Collection[str] = (),
    allow_writes: bool = True,
) -> set[tuple[str, str]]:
    """Return ``(relation_name, role)`` pairs visible in ``entity_data``.

    ``role`` is ``write`` for a DML target when ``allow_writes`` is true, and
    ``read`` for every other entity relation. CTE names and dataset aliases
    shadow only unqualified references. Malformed SQL returns an empty set.
    """
    return _extract(
        sql,
        dataset_aliases=frozenset(
            alias for alias in dataset_aliases if isinstance(alias, str) and alias
        ),
        allow_writes=allow_writes,
    )


def _extract(
    sql: str,
    *,
    dataset_aliases: frozenset[str],
    allow_writes: bool,
) -> set[tuple[str, str]]:
    statements = _parse_statements(sql)
    if not statements:
        return set()
    found: set[tuple[str, str]] = set()
    walker = _Walker(found, dataset_aliases, allow_writes=allow_writes)
    for statement in statements:
        walker.walk(statement, set())
    return found


def _parse_statements(sql: str) -> list[ast.Node]:
    text_value = sql or ""
    if not text_value.strip():
        return []
    for blank_templates in (False, True):
        try:
            parsed = parse_sql(_sanitize(text_value, blank_templates=blank_templates))
        except ParseError:
            continue
        statements = [item.stmt for item in parsed if item.stmt is not None]
        if statements:
            return statements
    return []


def _sanitize(sql: str, *, blank_templates: bool) -> str:
    """Make channel templates and driver placeholders parse as SQL."""
    out: list[str] = []
    index = 0
    length = len(sql)
    mode = "code"
    closer = ""

    def consume_template(start: int, *, literal: bool) -> int:
        end = sql.find("}}", start + 2)
        if end == -1:
            out.append(sql[start:])
            return length
        if literal:
            out.append("x")
        elif blank_templates:
            out.append(" ")
        else:
            out.append("NULL")
        return end + 2

    while index < length:
        if mode == "line":
            out.append(sql[index])
            if sql[index] == "\n":
                mode = "code"
            index += 1
            continue
        if mode == "block":
            if sql.startswith("*/", index):
                out.append("*/")
                index += 2
                mode = "code"
                continue
            out.append(sql[index])
            index += 1
            continue
        if mode == "dollar":
            if sql.startswith(closer, index):
                out.append(closer)
                index += len(closer)
                mode = "code"
                continue
            if sql.startswith("{{", index):
                index = consume_template(index, literal=True)
                continue
            out.append(sql[index])
            index += 1
            continue
        if mode in ("sq", "dq"):
            quote = "'" if mode == "sq" else '"'
            if sql.startswith(quote * 2, index):
                out.append(quote * 2)
                index += 2
                continue
            if sql[index] == quote:
                out.append(quote)
                index += 1
                mode = "code"
                continue
            if sql.startswith("{{", index):
                index = consume_template(index, literal=True)
                continue
            out.append(sql[index])
            index += 1
            continue
        if sql.startswith("--", index):
            out.append("--")
            index += 2
            mode = "line"
            continue
        if sql.startswith("/*", index):
            out.append("/*")
            index += 2
            mode = "block"
            continue
        if sql.startswith("{{", index):
            index = consume_template(index, literal=False)
            continue
        if sql[index] == "'":
            mode = "sq"
            out.append("'")
            index += 1
            continue
        if sql[index] == '"':
            mode = "dq"
            out.append('"')
            index += 1
            continue
        if sql.startswith("%%", index):
            out.append("%%")
            index += 2
            continue
        if sql.startswith("%s", index):
            out.append("NULL")
            index += 2
            continue
        if sql.startswith("%(", index):
            end = sql.find(")s", index)
            if end != -1:
                out.append("NULL")
                index = end + 2
                continue
        if sql[index] == "$":
            matched = _DOLLAR.match(sql, index)
            if matched is not None:
                closer = matched.group(0)
                out.append(closer)
                index += len(closer)
                mode = "dollar"
                continue
        out.append(sql[index])
        index += 1
    return "".join(out)


class _Walker:
    def __init__(
        self,
        found: set[tuple[str, str]],
        dataset_aliases: frozenset[str],
        *,
        allow_writes: bool,
    ) -> None:
        self._found = found
        self._alias_folded = {alias.lower() for alias in dataset_aliases}
        self._allow_writes = allow_writes

    def walk(self, node: object, ctes: set[str], role: str = "read") -> None:
        if node is None or isinstance(node, (str, int, float, bool, bytes)):
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                self.walk(item, ctes, role)
            return
        if isinstance(node, ast.RangeVar):
            self._record(node, ctes, role)
            return
        if isinstance(node, _STATEMENTS):
            self._walk_statement(node, ctes)
            return
        if not isinstance(node, ast.Node):
            return
        slots = getattr(type(node), "__slots__", None)
        if not isinstance(slots, dict):
            return
        for name in slots:
            self.walk(getattr(node, name), ctes, role)

    def _walk_statement(self, statement: ast.Node, ctes: set[str]) -> None:
        visible = self._visible_after_with(getattr(statement, "withClause", None), ctes)
        if isinstance(statement, ast.SelectStmt):
            self._walk_select(statement, visible)
            return
        if isinstance(statement, ast.InsertStmt):
            self.walk(statement.relation, visible, "write")
            self.walk(statement.selectStmt, visible)
            self.walk(statement.onConflictClause, visible)
            self.walk(_returning_clause(statement), visible)
            return
        if isinstance(statement, ast.UpdateStmt):
            self.walk(statement.relation, visible, "write")
            self.walk(statement.targetList, visible)
            self.walk(statement.fromClause, visible)
            self.walk(statement.whereClause, visible)
            self.walk(_returning_clause(statement), visible)
            return
        if isinstance(statement, ast.DeleteStmt):
            self.walk(statement.relation, visible, "write")
            self.walk(statement.usingClause, visible)
            self.walk(statement.whereClause, visible)
            self.walk(_returning_clause(statement), visible)
            return
        if isinstance(statement, ast.MergeStmt):
            self.walk(statement.relation, visible, "write")
            self.walk(statement.sourceRelation, visible)
            self.walk(statement.joinCondition, visible)
            self.walk(statement.mergeWhenClauses, visible)
            self.walk(_returning_clause(statement), visible)
            return
        if isinstance(statement, ast.TruncateStmt):
            self.walk(statement.relations, visible, "write")
            return
        if isinstance(statement, ast.CopyStmt):
            role = "write" if statement.is_from else "read"
            self.walk(statement.relation, visible, role)
            self.walk(statement.query, visible)
            self.walk(statement.whereClause, visible)

    def _walk_select(self, statement: ast.SelectStmt, visible: set[str]) -> None:
        if statement.intoClause is not None:
            self.walk(statement.intoClause.rel, visible, "write")
        if statement.op != SetOperation.SETOP_NONE:
            self.walk(statement.larg, visible)
            self.walk(statement.rarg, visible)
            self.walk(statement.sortClause, visible)
            self.walk(statement.limitOffset, visible)
            self.walk(statement.limitCount, visible)
            return
        self.walk(statement.targetList, visible)
        self.walk(statement.fromClause, visible)
        self.walk(statement.whereClause, visible)
        self.walk(statement.groupClause, visible)
        self.walk(statement.havingClause, visible)
        self.walk(statement.windowClause, visible)
        self.walk(statement.valuesLists, visible)
        self.walk(statement.sortClause, visible)
        self.walk(statement.limitOffset, visible)
        self.walk(statement.limitCount, visible)
        self.walk(statement.lockingClause, visible)

    def _visible_after_with(self, with_clause: object, outer: set[str]) -> set[str]:
        if not isinstance(with_clause, ast.WithClause):
            return outer
        running = set(outer)
        for cte in with_clause.ctes or []:
            body = set(running)
            name = cte.ctename if isinstance(cte.ctename, str) else None
            if with_clause.recursive and name:
                body.add(name)
            self.walk(cte.ctequery, body)
            if name:
                running.add(name)
        return running

    def _record(self, relation: ast.RangeVar, ctes: set[str], role: str) -> None:
        if role == "write" and not self._allow_writes:
            return
        if relation.catalogname:
            return
        if relation.schemaname not in (None, _ENTITY_SCHEMA):
            return
        name = relation.relname
        if not isinstance(name, str) or not name or len(name) > 63:
            return
        if relation.schemaname is None and (
            name in ctes or self._is_dataset_alias(name)
        ):
            return
        recorded = "write" if role == "write" else "read"
        self._found.add((name, recorded))

    def _is_dataset_alias(self, name: str) -> bool:
        return name.lower() in self._alias_folded


def dataset_aliases_of(config: Mapping[str, object]) -> frozenset[str]:
    raw = config.get("datasets")
    if not isinstance(raw, Mapping):
        return frozenset()
    return frozenset(key for key in raw if isinstance(key, str) and key)
