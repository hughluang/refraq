"""Data-plane access decision: visibility, shape, write attribution, and the log."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.core.db import map_platform_db_error
from backend.core.request_id import get_request_id
from backend.core.runtime import current_process_role
from backend.core.time import utc_now
from backend.entity.access.actor_token import current_actor_token_id
from backend.entity.access.context import (
    CONTEXT_TTL_SEC,
    KeyRing,
    issue_context,
    issue_contexts,
    load_shared_ring,
)
from backend.entity.access.compiler import (
    CompiledPolicy,
    Outcome,
    Policy,
    Shape,
    compile_decisions,
    compile_policy,
    is_current_exposure_script,
    predicate_depends_on_row,
    subject_outcome,
)
from backend.entity.access.dsl import eval_rule, rule_sql
from backend.entity.access.errors import (
    EntityAccessCombinationLimit,
    EntityAccessPending,
    EntityAccessWriteDenied,
)
from backend.entity.access.facts import GrantSpec, Narrow, Person
from backend.entity.access.membership import person_of
from backend.entity.access.scope import ReadScope, resolve_scope
from backend.entity.ids import new_access_log_id
from backend.entity.access.plan import Head, load_head, load_policy
from backend.entity.access.records import (
    OUTCOME_OK,
    AccessLogRecord,
    MutationDelta,
    infer_surface,
)
from backend.entity.access.store import get_access_store
from backend.entity.ddl import (
    ENTITY_ACCESS_SCHEMA,
    ENTITY_EXPOSURE_SCHEMA,
    qualified_table,
)
from backend.entity.entity_db import get_entity_engine, get_entity_signer_engine
from backend.entity.data.head import HeadTarget, resolve_head
from backend.entity.errors import (
    EntityDeprecated,
    EntityNotFound,
    EntityNotServing,
    EntityRequestInvalid,
)
from backend.entity.lifecycle import is_deprecated
from backend.entity.records import AttributeRecord
from backend.entity.store import get_entity_store

__all__ = [
    "DataAccess",
    "SqlAccessSession",
    "append_sql_log",
    "begin_data",
    "bind_access_surface",
    "covering_write_grants",
    "decide_sql_read",
    "definition_read_names",
    "first_uncovered_write_column",
    "open_data_access",
    "open_sql_access",
    "read_context",
    "read_contexts",
    "read_view",
    "readable_head_attributes",
    "require_write_grant",
    "reset_signing_ring",
    "row_visible",
    "shape_names",
    "sign_read_contexts",
    "try_read_access",
    "writable_names",
    "write_grants_unconditional",
    "write_image_sql",
    "write_locator_target",
]


@dataclass
class DataAccess:
    user: UserRecord
    head: Head
    target: HeadTarget
    full: HeadTarget
    outcome: Outcome
    policy: Policy
    compiled: CompiledPolicy
    person: Person
    narrow: Narrow | None
    revision: int
    action: str
    started: float

    @property
    def row_dependent(self) -> bool:
        shape = self.outcome.shape
        if shape is None:
            return False
        return predicate_depends_on_row(shape)

    def log(
        self,
        *,
        row_count: int | None,
        outcome_code: str,
        verb: str,
        duration_ms: int | None = None,
    ) -> None:
        elapsed = (
            duration_ms
            if duration_ms is not None
            else int((time.perf_counter() - self.started) * 1000)
        )
        view_name = self.outcome.shape.view_name if self.outcome.shape is not None else None
        narrowing = None if self.narrow is None else {"type": self.narrow.kind, "id": self.narrow.id}
        chosen = _access_surface.get() or infer_surface(verb)
        get_access_store().append_log(
            AccessLogRecord(
                id=new_access_log_id(),
                created_at=utc_now(),
                user_id=self.user.id,
                pat_id=current_actor_token_id(),
                request_id=get_request_id(),
                entity_id=self.target.entity.id,
                verb=verb,
                effective_grant_ids=list(self.outcome.grant_ids),
                narrowing=narrowing,
                view_name=view_name,
                policy_revision=self.revision,
                row_count=row_count,
                outcome_code=outcome_code,
                preview_subject_user_id=None,
                duration_ms=elapsed,
                sql_sha256=None,
                statement_summary=None,
                surface=chosen,
            )
        )


_SQL_SUMMARY_CHARS = 200


def append_sql_log(
    *,
    user_id: str,
    request_id: str | None,
    pat_id: str | None,
    entity_id: str,
    effective_grant_ids: list[str],
    view_name: str | None,
    policy_revision: int,
    row_count: int | None,
    outcome_code: str,
    duration_ms: int,
    sql_sha256: str,
    statement_summary: str,
) -> None:
    """Append one verb-sql record. Repeat per referenced Entity, same request id."""
    get_access_store().append_log(
        AccessLogRecord(
            id=new_access_log_id(),
            created_at=utc_now(),
            user_id=user_id,
            pat_id=pat_id,
            request_id=request_id,
            entity_id=entity_id,
            verb="sql",
            effective_grant_ids=list(effective_grant_ids),
            narrowing=None,
            view_name=view_name,
            policy_revision=policy_revision,
            row_count=row_count,
            outcome_code=outcome_code,
            preview_subject_user_id=None,
            duration_ms=duration_ms,
            sql_sha256=sql_sha256,
            statement_summary=statement_summary[:_SQL_SUMMARY_CHARS],
            surface=_access_surface.get() or "entity_mcp",
        )
    )


_access_surface: ContextVar[str | None] = ContextVar("entity_access_surface", default=None)


def bind_access_surface(surface: str) -> object:
    """Bind the surface for every log written on this context until reset."""
    return _access_surface.set(surface)


def reset_access_surface(token: object) -> None:
    _access_surface.reset(token)  # type: ignore[arg-type]


@dataclass
class DataAccessSession:
    """One data call. ``record_mutation`` is the only row-count input for writes."""

    access: DataAccess
    row_count: int | None = None

    def record_mutation(self, delta: MutationDelta) -> None:
        self.row_count = delta.mutated_rows

    def set_row_count(self, row_count: int | None) -> None:
        self.row_count = row_count


@contextmanager
def open_data_access(
    table_name: str,
    user: UserRecord,
    body: dict,
    *,
    verb: str,
    action: str,
    for_write: bool,
) -> Iterator[DataAccessSession]:
    """After visibility and the base grant, exactly one log is written."""
    access = begin_data(
        table_name, user, body, action=action, for_write=for_write, verb=verb
    )
    session = DataAccessSession(access=access)
    try:
        yield session
        access.log(row_count=session.row_count, outcome_code=OUTCOME_OK, verb=verb)
    except Exception as exc:
        code = getattr(exc, "code", None)
        access.log(
            row_count=None,
            outcome_code=code if isinstance(code, str) else "error",
            verb=verb,
        )
        raise


@dataclass
class SqlAccessSession:
    """One SQL execution. A suppressed exit writes no access log."""

    row_count: int | None = None
    outcome_code: str = OUTCOME_OK
    suppress: bool = False

    def fail(self, code: str) -> None:
        self.outcome_code = code

    def suppress_log(self) -> None:
        self.suppress = True


@contextmanager
def open_sql_access(
    decisions: Sequence[DataAccess],
    user: UserRecord,
    *,
    pat_id: str | None,
    request_id: str | None,
    submitted_sql: str,
) -> Iterator[SqlAccessSession]:
    """After the SQL read decision, exit writes one sql log per Entity."""
    started = time.perf_counter()
    session = SqlAccessSession()
    try:
        yield session
    except Exception as exc:
        if not session.suppress and session.outcome_code == OUTCOME_OK:
            code = getattr(exc, "code", None)
            session.outcome_code = code if isinstance(code, str) else "error"
        raise
    finally:
        if not session.suppress:
            _write_sql_logs(
                decisions,
                user,
                pat_id=pat_id,
                request_id=request_id,
                submitted_sql=submitted_sql,
                row_count=session.row_count,
                outcome_code=session.outcome_code,
                started=started,
            )


def _write_sql_logs(
    decisions: Sequence[DataAccess],
    user: UserRecord,
    *,
    pat_id: str | None,
    request_id: str | None,
    submitted_sql: str,
    row_count: int | None,
    outcome_code: str,
    started: float,
) -> None:
    elapsed = int((time.perf_counter() - started) * 1000)
    digest = hashlib.sha256(submitted_sql.encode("utf-8")).hexdigest()
    for access in decisions:
        shape = access.outcome.shape
        append_sql_log(
            user_id=user.id,
            request_id=request_id,
            pat_id=pat_id,
            entity_id=access.target.entity.id,
            effective_grant_ids=list(access.outcome.grant_ids),
            view_name=shape.view_name if shape is not None else None,
            policy_revision=int(access.revision),
            row_count=row_count,
            outcome_code=outcome_code,
            duration_ms=elapsed,
            sql_sha256=digest,
            statement_summary=submitted_sql,
        )


def begin_data(
    table_name: str,
    user: UserRecord,
    body: dict,
    *,
    action: str,
    for_write: bool,
    verb: str | None = None,
) -> DataAccess:
    """Visibility, then configuration, then lifecycle, then narrow."""
    return _decide_access(
        table_name,
        user,
        action=action,
        for_write=for_write,
        verb=verb,
        log_pending=True,
        prefer_companion=False,
        person_for=lambda: _person(user.id),
        narrow_for=lambda person: _read_scope(body, person, action=action).narrow,
    )


def decide_sql_read(table_name: str, user: UserRecord) -> DataAccess:
    """Read decision for Entity SQL.

    Same visibility and view-generation rules as ``begin_data``. A pending view
    propagates without an access log. An open shape binds the exposure companion.
    """
    return _decide_access(
        table_name,
        user,
        action="read",
        for_write=False,
        verb=None,
        log_pending=False,
        prefer_companion=True,
        person_for=lambda: person_of(user),
        narrow_for=lambda _person: None,
    )


def try_read_access(
    entity_id: str, user: UserRecord, *, scope: ReadScope
) -> DataAccess | None:
    """Read decision for one reference target. None when the target cannot be read.

    Does not enqueue view generation. A missing, deprecated, over-limit, ungranted,
    not-ready, or not-serving Entity is hidden.
    """
    entity = get_entity_store().get_entity(entity_id)
    if entity is None or is_deprecated(entity):
        return None
    started = time.perf_counter()
    head = load_head(entity.id)
    revision = get_access_store().revision(entity.id)
    policy = load_policy(head, revision, people=(scope.person,))
    compiled = compile_policy(policy)
    outcome = subject_outcome(
        compiled, policy, scope.person, action="read", narrow=scope.narrow
    )
    if outcome.over_limit or not outcome.grant_ids or outcome.shape is None:
        return None
    if not view_ready(head, outcome, revision):
        return None
    try:
        target = resolve_head(entity.table_name, for_write=False)
    except (EntityNotServing, EntityDeprecated, EntityNotFound):
        return None
    return _shaped_access(
        user=user,
        head=head,
        target=target,
        outcome=outcome,
        policy=policy,
        compiled=compiled,
        person=scope.person,
        narrow=scope.narrow,
        revision=revision,
        action="read",
        started=started,
        prefer_companion=False,
    )


def readable_head_attributes(
    entity_id: str, scope: ReadScope
) -> tuple[AttributeRecord, ...] | None:
    """Head attributes the scope can read, or None when the Entity is not readable.

    Column hiding follows the read shape. View generation is not required.
    """
    head = load_head(entity_id)
    revision = get_access_store().revision(entity_id)
    policy = load_policy(head, revision, people=(scope.person,))
    compiled = compile_policy(policy)
    outcome = subject_outcome(
        compiled, policy, scope.person, action="read", narrow=scope.narrow
    )
    if not outcome.grant_ids or outcome.over_limit or outcome.shape is None:
        return None
    names = shape_names(outcome)
    return tuple(item for item in head.attributes if item.name in names)


def definition_read_names(entity_id: str, user: UserRecord) -> set[str] | None:
    """Attribute names a definition reader may see, or None when the Entity is hidden.

    An over-limit shape stays visible and contributes no names. This does not
    generate Profile Views.
    """
    head = load_head(entity_id)
    revision = get_access_store().revision(entity_id)
    person = person_of(user)
    policy = load_policy(head, revision, people=(person,))
    compiled = compile_decisions(policy)
    outcome = subject_outcome(compiled, policy, person, action="read", narrow=None)
    if not outcome.grant_ids and not outcome.over_limit:
        return None
    return {column.attr.name for column in outcome.columns}


def _decide_access(
    table_name: str,
    user: UserRecord,
    *,
    action: str,
    for_write: bool,
    verb: str | None,
    log_pending: bool,
    prefer_companion: bool,
    person_for: Callable[[], Person],
    narrow_for: Callable[[Person], Narrow | None],
) -> DataAccess:
    """One Entity read or write decision.

    The unnarrowed shape is decided first. A ``None`` narrow reuses that shape.
    Narrowing is resolved only after the head exists, matching ``begin_data``.
    """
    started = time.perf_counter()
    entity = get_entity_store().get_entity_by_table_name(table_name)
    if entity is None:
        raise _missing(table_name)
    head = load_head(entity.id)
    revision = get_access_store().revision(entity.id)
    person = person_for()
    policy = load_policy(head, revision, people=(person,))
    compiled = compile_policy(policy)
    outcome = _subject_outcome(head, revision, person, policy, compiled, action, None)
    if outcome.over_limit:
        raise EntityAccessCombinationLimit(
            "access configuration over limit for this subject"
        )
    if not outcome.grant_ids:
        raise _missing(table_name)
    _ensure_ready(
        head,
        outcome,
        revision,
        user,
        entity_id=entity.id,
        verb=verb or action,
        started=started,
        log_pending=log_pending,
    )
    target = resolve_head(table_name, for_write=for_write)
    narrow = narrow_for(person)
    if narrow is not None:
        outcome = _subject_outcome(
            head, revision, person, policy, compiled, action, narrow
        )
        if outcome.over_limit:
            raise EntityAccessCombinationLimit(
                "access configuration over limit for this subject"
            )
        if not outcome.grant_ids or outcome.shape is None:
            raise _missing(table_name)
        _ensure_ready(
            head,
            outcome,
            revision,
            user,
            entity_id=entity.id,
            verb=verb or action,
            started=started,
            log_pending=log_pending,
        )
    elif outcome.shape is None:
        raise _missing(table_name)
    return _shaped_access(
        user=user,
        head=head,
        target=target,
        outcome=outcome,
        policy=policy,
        compiled=compiled,
        person=person,
        narrow=narrow,
        revision=revision,
        action=action,
        started=started,
        prefer_companion=prefer_companion,
    )


def _shaped_access(
    *,
    user: UserRecord,
    head: Head,
    target: HeadTarget,
    outcome: Outcome,
    policy: Policy,
    compiled: CompiledPolicy,
    person: Person,
    narrow: Narrow | None,
    revision: int,
    action: str,
    started: float,
    prefer_companion: bool,
) -> DataAccess:
    shape = outcome.shape
    assert shape is not None
    names = shape_names(outcome)
    shaped = tuple(attr for attr in target.attributes if attr.name in names)
    view = _read_relation(target.entity.id, shape, prefer_companion=prefer_companion)
    narrowed = replace(target, attributes=shaped, read_relation=view)
    return DataAccess(
        user=user,
        head=head,
        target=narrowed,
        full=target,
        outcome=outcome,
        policy=policy,
        compiled=compiled,
        person=person,
        narrow=narrow,
        revision=revision,
        action=action,
        started=started,
    )


def _ensure_ready(
    head: Head,
    outcome: Outcome,
    revision: int,
    user: UserRecord,
    *,
    entity_id: str,
    verb: str,
    started: float,
    log_pending: bool,
) -> None:
    try:
        _ensure_generated(head, outcome, revision, user_id=user.id)
    except EntityAccessPending:
        if log_pending:
            _log_pending(user, entity_id, outcome, revision, verb, started)
        raise


def _read_relation(entity_id: str, shape: Shape, *, prefer_companion: bool) -> str:
    """Barrier view, or the open companion when Entity SQL can bind it."""
    schema = ENTITY_ACCESS_SCHEMA
    if (
        prefer_companion
        and not shape.force_empty
        and not predicate_depends_on_row(shape)
        and _exposure_ready(entity_id, shape.view_name)
    ):
        schema = ENTITY_EXPOSURE_SCHEMA
    return qualified_table(schema, shape.view_name)


def _exposure_ready(entity_id: str, view_name: str) -> bool:
    """True when the stored script is the current open companion.

    A barrier-only script is current for rebuild, but it has no companion view
    to bind. Routing those reads at ``entity_exposure`` would miss the barrier.
    """
    for item in get_access_store().bindings(entity_id):
        if item.view_name != view_name:
            continue
        sql = item.sql or ""
        return ENTITY_EXPOSURE_SCHEMA in sql and is_current_exposure_script(sql)
    return False


def row_visible(access: DataAccess, row: dict) -> bool:
    outcome = subject_outcome(
        access.compiled,
        access.policy,
        access.person,
        action="read",
        narrow=access.narrow,
    )
    attrs = {item.attribute_id: item for item in access.policy.attributes}
    values = access.policy.subject_values.get(access.person.user_id, {})
    covered = False
    for grant_id in outcome.grant_ids:
        grant = _grant(access, grant_id)
        if grant is None:
            continue
        if eval_rule(
            grant.row_rule,
            row,
            attrs,
            subject_id=access.person.user_id,
            subject_values=values,
            now=access.policy.now,
        ):
            covered = True
            break
    if not covered:
        return False
    for item in access.policy.restrictions:
        if "read" not in item.actions or item.id in access.compiled.broken_restrictions:
            continue
        if item.mode != "all" and not _restriction_applies(item, access.person):
            continue
        if not eval_rule(
            item.row_rule,
            row,
            attrs,
            subject_id=access.person.user_id,
            subject_values=values,
            now=access.policy.now,
        ):
            return False
    return True


def writable_names(access: DataAccess) -> set[str]:
    outcome = subject_outcome(
        access.compiled,
        access.policy,
        access.person,
        action="write",
        narrow=None,
    )
    names: set[str] = set()
    for grant_id in outcome.grant_ids:
        grant = _grant(access, grant_id)
        if grant is not None and "write" in grant.actions:
            names |= _clear_names(access, grant)
    return names


def shape_names(outcome: Outcome) -> set[str]:
    return {column.attr.name for column in outcome.columns}


def require_write_grant(
    access: DataAccess,
    *,
    written: set[str],
    before: list[dict],
    after: list[dict],
) -> GrantSpec:
    """One write grant must cover every column and every pre-image and post-image."""
    matches: list[GrantSpec] = []
    grants = {
        grant.id: grant
        for grant in access.policy.grants
        if grant.id in access.outcome.grant_ids and "write" in grant.actions
    }
    # Recompute write grants; the opened outcome may be the read action.
    write_outcome = subject_outcome(
        access.compiled,
        access.policy,
        access.person,
        action="write",
        narrow=None,
    )
    for grant_id in write_outcome.grant_ids:
        grant = grants.get(grant_id) or _grant(access, grant_id)
        if grant is None or "write" not in grant.actions:
            continue
        if not written <= _clear_names(access, grant):
            continue
        if all(
            _row_ok(access, grant, row) for row in [*before, *after]
        ):
            matches.append(grant)
    if not matches:
        raise EntityAccessWriteDenied()
    return matches[0]


def read_context(access: DataAccess) -> str | None:
    """Sign with the entity database's current acl key. None only in the memory backend.

    A failure is raised: a read without the context would silently see no rows.
    """
    if get_settings().store_backend != "persistent":
        return None
    try:
        ring = _signing_ring()
    except Exception as exc:
        mapped = map_platform_db_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise
    return issue_context(
        access.policy,
        access.compiled,
        access.person,
        ring,
        action=access.action,
        narrow=access.narrow,
        request_id=get_request_id() or "",
    )


def sign_read_contexts(
    policies: list[tuple[Policy, CompiledPolicy]],
    scope: ReadScope,
    *,
    action: str = "read",
    request_id: str = "",
    ttl_sec: int = CONTEXT_TTL_SEC,
) -> str:
    """Sign one combined context across multiple Entity policies.

    Always signs, including the memory backend and an empty policy list.
    Entity SQL uses this so a statement that names no Entity still receives a token.
    """
    try:
        ring = _signing_ring()
    except Exception as exc:
        mapped = map_platform_db_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise
    return issue_contexts(
        policies,
        scope,
        ring,
        action=action,
        request_id=request_id,
        ttl_sec=ttl_sec,
    )


def read_contexts(
    policies: list[tuple[Policy, CompiledPolicy]],
    scope: ReadScope,
    *,
    action: str = "read",
) -> str | None:
    """Sign one combined context across multiple Entity policies.

    None unless the backend is persistent and a policy is present.
    """
    if not policies or get_settings().store_backend != "persistent":
        return None
    return sign_read_contexts(
        policies,
        scope,
        action=action,
        request_id=get_request_id() or "",
    )


def read_view(access: DataAccess) -> DataAccess | None:
    """The caller's read shape on the same Entity, for presenting written rows.

    None when the caller has no read grant or that view is not generated yet.
    """
    if access.action == "read":
        return access
    outcome = _subject_outcome(
        access.head,
        access.revision,
        access.person,
        access.policy,
        access.compiled,
        "read",
        None,
    )
    if outcome.over_limit or not outcome.grant_ids or outcome.shape is None:
        return None
    if not view_ready(access.head, outcome, access.revision):
        return None
    names = shape_names(outcome)
    target = replace(
        access.full,
        attributes=tuple(attr for attr in access.full.attributes if attr.name in names),
        read_relation=qualified_table(ENTITY_ACCESS_SCHEMA, outcome.shape.view_name),
    )
    return replace(access, target=target, outcome=outcome, action="read", narrow=None)


def write_locator_target(access: DataAccess) -> HeadTarget:
    """Write filters and locators compare stored values, so they may name only clear columns."""
    clear = writable_names(access)
    return replace(
        access.target,
        attributes=tuple(attr for attr in access.target.attributes if attr.name in clear),
    )


def covering_write_grants(
    access: DataAccess, written: set[str]
) -> tuple[GrantSpec, ...]:
    """Write grants whose clear columns cover ``written``.

    The opened outcome may be a read. Coverage is the write decision.
    """
    outcome = subject_outcome(
        access.compiled,
        access.policy,
        access.person,
        action="write",
        narrow=None,
    )
    found: list[GrantSpec] = []
    for grant_id in outcome.grant_ids:
        grant = _grant(access, grant_id)
        if grant is None or "write" not in grant.actions:
            continue
        if written <= _clear_names(access, grant):
            found.append(grant)
    return tuple(found)


def first_uncovered_write_column(
    access: DataAccess, column_ords: Mapping[str, int]
) -> tuple[int, str] | None:
    """Smallest uncovered source column, or None when one write grant covers all."""
    if not column_ords:
        return None
    union = set(column_ords)
    grants: list[GrantSpec] = []
    for grant_id in access.outcome.grant_ids:
        grant = _grant(access, grant_id)
        if grant is None or "write" not in grant.actions:
            continue
        grants.append(grant)
        if union <= _clear_names(access, grant):
            return None
    best: tuple[int, str] | None = None
    for grant in grants:
        clear = _clear_names(access, grant)
        outside = [name for name in union if name not in clear]
        name = min(outside, key=lambda item: (column_ords[item], item))
        choice = (column_ords[name], name)
        if best is None or choice < best:
            best = choice
    if best is None:
        name = min(column_ords, key=lambda item: (column_ords[item], item))
        return column_ords[name], name
    return best


def write_grants_unconditional(
    access: DataAccess, grants: Sequence[GrantSpec]
) -> bool:
    """True when one covering grant has no row rule and no write restriction applies."""
    for item in access.policy.restrictions:
        if "write" not in item.actions or item.id in access.compiled.broken_restrictions:
            continue
        if item.mode == "all" or _restriction_applies(item, access.person):
            return False
    return any(grant.row_rule is None for grant in grants)


def write_image_sql(access: DataAccess, grant: GrantSpec, alias: str) -> str:
    """Row-rule SQL for one grant and the write restrictions that apply to it."""
    facts = {item.attribute_id: item for item in access.policy.attributes}
    values = access.policy.subject_values.get(access.person.user_id, {})
    subject_id = access.person.user_id
    parts = [
        rule_sql(
            grant.row_rule,
            facts,
            alias=alias,
            acl=False,
            subject_id=subject_id,
            subject_values=values,
        )
    ]
    for item in access.policy.restrictions:
        if "write" not in item.actions or item.id in access.compiled.broken_restrictions:
            continue
        if item.mode != "all" and not _restriction_applies(item, access.person):
            continue
        parts.append(
            rule_sql(
                item.row_rule,
                facts,
                alias=alias,
                acl=False,
                subject_id=subject_id,
                subject_values=values,
            )
        )
    return " AND ".join(f"COALESCE({part}, false)" for part in parts)


_RING_TTL_SEC = 30.0
_ring_cache: tuple[float, KeyRing] | None = None


def _signing_ring() -> KeyRing:
    """The newest acl signing key, re-read at most every ``_RING_TTL_SEC``.

    Both installed keys verify, so a cached ring stays valid across one rotation.
    """
    global _ring_cache
    now = time.monotonic()
    if _ring_cache is not None and now - _ring_cache[0] < _RING_TTL_SEC:
        return _ring_cache[1]
    with _signing_engine().connect() as conn:
        ring = load_shared_ring(conn)
        conn.commit()
    _ring_cache = (now, ring)
    return ring


def _signing_engine():
    """Entity MCP signs with the signer pool. API and worker keep the owner pool."""
    if current_process_role() == "entity_mcp":
        return get_entity_signer_engine()
    return get_entity_engine()


def reset_signing_ring() -> None:
    global _ring_cache
    _ring_cache = None


def _subject_outcome(
    head: Head,
    revision: int,
    person: Person,
    policy: Policy,
    compiled: CompiledPolicy,
    action: str,
    narrow: Narrow | None,
) -> Outcome:
    """Outcome from a one-subject compile; the full population decides the cap only when needed.

    Shapes and view names do not depend on other Users, so a generated view is served
    without loading them. A missing view is either new or over the combination cap.
    """
    outcome = subject_outcome(compiled, policy, person, action=action, narrow=narrow)
    if outcome.shape is None or view_ready(head, outcome, revision):
        return outcome
    full_policy = load_policy(head, revision)
    full = subject_outcome(
        compile_policy(full_policy), full_policy, person, action=action, narrow=narrow
    )
    return full if full.over_limit else outcome


def _clear_names(access: DataAccess, grant: GrantSpec) -> set[str]:
    profiles = {item.id: item for item in access.policy.profiles}
    profile = profiles.get(grant.profile_id)
    if profile is None:
        return set()
    denied = _denied_ids(access)
    names: set[str] = set()
    facts = {item.attribute_id: item for item in access.policy.attributes}
    for attribute_id, level_key in profile.columns:
        if attribute_id in denied or level_key != "clear":
            continue
        fact = facts.get(attribute_id)
        if fact is not None:
            names.add(fact.name)
    return names


def _denied_ids(access: DataAccess) -> set[str]:
    denied: set[str] = set()
    for item in access.policy.restrictions:
        if "write" not in item.actions or item.id in access.compiled.broken_restrictions:
            continue
        if item.mode != "all" and not _restriction_applies(item, access.person):
            continue
        denied.update(item.deny_columns)
        for attribute_id, level_key in item.ceilings:
            if level_key != "clear":
                denied.add(attribute_id)
    return denied


def _row_ok(access: DataAccess, grant: GrantSpec, row: dict) -> bool:
    attrs = {item.attribute_id: item for item in access.policy.attributes}
    values = access.policy.subject_values.get(access.person.user_id, {})
    if not eval_rule(
        grant.row_rule,
        row,
        attrs,
        subject_id=access.person.user_id,
        subject_values=values,
        now=access.policy.now,
    ):
        return False
    for item in access.policy.restrictions:
        if "write" not in item.actions or item.id in access.compiled.broken_restrictions:
            continue
        if item.mode != "all" and not _restriction_applies(item, access.person):
            continue
        if not eval_rule(
            item.row_rule,
            row,
            attrs,
            subject_id=access.person.user_id,
            subject_values=values,
            now=access.policy.now,
        ):
            return False
    return True


def _restriction_applies(item: object, person: Person) -> bool:
    mode = getattr(item, "mode")
    hit = False
    for kind, subject_id in getattr(item, "subjects"):
        if kind == "user" and person.user_id == subject_id:
            hit = True
        elif kind == "role" and person.role_id == subject_id:
            hit = True
        elif kind == "group" and subject_id in person.group_ids:
            hit = True
    return hit if mode == "only" else not hit


def _grant(access: DataAccess, grant_id: str) -> GrantSpec | None:
    for grant in access.policy.grants:
        if grant.id == grant_id:
            return grant
    return None


def _read_scope(body: dict, person: Person, *, action: str) -> ReadScope:
    if action == "write" and "narrow" in body:
        raise EntityRequestInvalid("narrow is not accepted on write")
    raw = body["narrow"] if "narrow" in body else None
    return resolve_scope(person, raw)


def _missing(table_name: str) -> EntityNotFound:
    return EntityNotFound(
        f"Business Entity with table_name '{table_name}' was not found"
    )


def _log_pending(
    user: UserRecord,
    entity_id: str,
    outcome: Outcome,
    revision: int,
    verb: str,
    started: float,
) -> None:
    get_access_store().append_log(
        AccessLogRecord(
            id=new_access_log_id(),
            created_at=utc_now(),
            user_id=user.id,
            pat_id=current_actor_token_id(),
            request_id=get_request_id(),
            entity_id=entity_id,
            verb=verb,
            effective_grant_ids=list(outcome.grant_ids),
            narrowing=None,
            view_name=None,
            policy_revision=revision,
            row_count=None,
            outcome_code="ENTITY_ACCESS_PENDING",
            preview_subject_user_id=None,
            duration_ms=int((time.perf_counter() - started) * 1000),
            sql_sha256=None,
            statement_summary=None,
            surface=_access_surface.get() or infer_surface(verb),
        )
    )


# Imported after ``definition_read_names`` is bound. ``access.service`` reaches
# ``entity.jobs``, which reaches ``entity.service``, which imports this module.
from backend.entity.access.service import (  # noqa: E402
    _ensure_generated,
    _person,
    view_ready,
)
