"""Server-side DataLoader for 1-hop Entity Reference display resolution."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any

from backend.core.request_id import get_request_id
from backend.core.time import utc_now
from backend.entity.access.actor_token import current_actor_token_id
from backend.entity.access.compiler import (
    CompiledPolicy,
    Outcome,
    Policy,
    compile_policy,
    predicate_depends_on_row,
    subject_outcome,
)
from backend.entity.access.enforce import (
    DataAccess,
    read_context,
    read_contexts,
    shape_names,
)
from backend.entity.access.membership import readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.access.plan import Head, load_head, load_policy
from backend.entity.access.records import AccessLogRecord, OUTCOME_OK
from backend.entity.access.service import view_ready
from backend.entity.access.store import get_access_store
from backend.entity.data import sql as data_sql
from backend.entity.data.capabilities import FILTER_IN_VALUES_MAX
from backend.entity.data.filters import compile_filters
from backend.entity.data.head import HeadTarget, resolve_head
from backend.entity.data.schema import visible_title_attribute
from backend.entity.ddl import ENTITY_ACCESS_SCHEMA, qualified_table
from backend.entity.errors import EntityDeprecated, EntityNotFound, EntityNotServing
from backend.entity.ids import new_access_log_id
from backend.entity.lifecycle import is_deprecated
from backend.entity.records import AttributeRecord, BusinessEntityRecord
from backend.entity.reference_binding import business_key_attr
from backend.entity.store import get_entity_store

__all__ = ["resolve_references_for_rows", "visible_target_titles_for"]


@dataclass(frozen=True, slots=True)
class _TargetPlan:
    entity: BusinessEntityRecord
    head: Head
    target: HeadTarget
    outcome: Outcome
    policy: Policy
    compiled: CompiledPolicy
    revision: int
    bk_attr: AttributeRecord
    title_attr: str | None
    keys: tuple[Any, ...]
    self_narrowed: bool


def visible_target_titles_for(
    target: HeadTarget,
    scope: ReadScope,
    visible_entity_ids: frozenset[str],
) -> dict[str, str | None]:
    """Return target ``title_attribute`` per readable target id, hidden-column filtered."""
    store = get_entity_store()
    access_store = get_access_store()
    titles: dict[str, str | None] = {}
    for attr in target.attributes:
        if attr.type != "reference" or not attr.target_entity_id:
            continue
        tid = attr.target_entity_id
        if tid in titles or tid not in visible_entity_ids:
            continue
        entity = store.get_entity(tid)
        if entity is None:
            continue
        if not entity.title_attribute:
            titles[tid] = None
            continue
        if tid == target.entity.id:
            titles[tid] = visible_title_attribute(
                entity.title_attribute, target.attributes
            )
            continue
        head = load_head(entity.id)
        revision = access_store.revision(entity.id)
        policy = load_policy(head, revision, people=(scope.person,))
        compiled = compile_policy(policy)
        outcome = subject_outcome(
            compiled, policy, scope.person, action="read", narrow=scope.narrow
        )
        if not outcome.grant_ids or outcome.over_limit or outcome.shape is None:
            titles[tid] = None
            continue
        names = shape_names(outcome)
        shaped = tuple(item for item in head.attributes if item.name in names)
        titles[tid] = visible_title_attribute(entity.title_attribute, shaped)
    return titles


def resolve_references_for_rows(
    access: DataAccess,
    rows: list[dict[str, Any]],
    *,
    fields: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Resolve 1-hop reference display labels through each target's Profile View."""
    field_set = set(fields) if fields is not None else None
    columns_by_name = {col.attr.name: col for col in access.outcome.columns}
    ref_attrs = [
        attr
        for attr in access.target.attributes
        if attr.type == "reference"
        and attr.target_entity_id
        and (field_set is None or attr.name in field_set)
        and _has_clear_level(columns_by_name.get(attr.name))
    ]
    if not ref_attrs or not rows:
        return {}

    keys_by_target: dict[str, list[Any]] = {}
    seen_by_target: dict[str, set[tuple[str, Any]]] = {}
    withheld_field = access.outcome.withheld_field

    for row in rows:
        withheld = (
            set(row.get(withheld_field) or ())
            if withheld_field and isinstance(row.get(withheld_field), list)
            else set()
        )
        for attr in ref_attrs:
            if attr.name in withheld:
                continue
            val = row.get(attr.name)
            if val is None or val == "":
                continue
            tid = attr.target_entity_id
            assert tid is not None
            token = (type(val).__name__, val)
            seen = seen_by_target.setdefault(tid, set())
            if token not in seen:
                seen.add(token)
                keys_by_target.setdefault(tid, []).append(val)

    if not keys_by_target:
        return {}

    visible_ids = _readable_targets(access, tuple(keys_by_target))
    out: dict[str, dict[str, Any]] = {}
    cross_plans: list[_TargetPlan] = []
    self_plan: _TargetPlan | None = None

    for tid, keys in keys_by_target.items():
        if tid not in visible_ids:
            continue
        plan, stub = _plan_target(access, tid, tuple(keys))
        if stub is not None:
            out[stub["table_name"]] = stub
        elif plan is not None:
            if plan.self_narrowed:
                self_plan = plan
            else:
                cross_plans.append(plan)

    if self_plan is not None:
        _execute_plans([self_plan], read_context(access), access, out)

    if cross_plans:
        ctx = read_contexts(
            [(plan.policy, plan.compiled) for plan in cross_plans],
            ReadScope(person=access.person, narrow=access.narrow),
            action="read",
        )
        _execute_plans(cross_plans, ctx, access, out)

    return out


def _has_clear_level(column: Any) -> bool:
    if column is None:
        return False
    return any(level.mode == "clear" for level in column.levels)


def _readable_targets(access: DataAccess, target_ids: tuple[str, ...]) -> frozenset[str]:
    visible = {access.target.entity.id}
    others = tuple(tid for tid in target_ids if tid != access.target.entity.id)
    if others:
        visible.update(
            readable_entity_ids(
                others,
                ReadScope(person=access.person, narrow=access.narrow),
            )
        )
    return frozenset(visible)


def _plan_target(
    access: DataAccess,
    entity_id: str,
    keys: tuple[Any, ...],
) -> tuple[_TargetPlan | None, dict[str, Any] | None]:
    store = get_entity_store()
    entity = store.get_entity(entity_id)
    if entity is None:
        return None, None
    if is_deprecated(entity):
        return None, _stub(entity, bk_name=None, title_attr=None, available=False)

    if entity_id == access.target.entity.id and access.narrow is not None:
        bk_attr = business_key_attr(access.target.attributes)
        title_attr = visible_title_attribute(
            entity.title_attribute, access.target.attributes
        )
        col_map = {col.attr.name: col for col in access.outcome.columns}
        if bk_attr is None or not _has_clear_level(col_map.get(bk_attr.name)):
            return None, _stub(
                entity,
                bk_name=bk_attr.name if bk_attr else None,
                title_attr=title_attr,
                available=True,
            )
        return (
            _TargetPlan(
                entity=entity,
                head=access.head,
                target=access.target,
                outcome=access.outcome,
                policy=access.policy,
                compiled=access.compiled,
                revision=access.revision,
                bk_attr=bk_attr,
                title_attr=title_attr,
                keys=keys,
                self_narrowed=True,
            ),
            None,
        )

    head = load_head(entity.id)
    revision = get_access_store().revision(entity.id)
    policy = load_policy(head, revision, people=(access.person,))
    compiled = compile_policy(policy)
    outcome = subject_outcome(
        compiled, policy, access.person, action="read", narrow=access.narrow
    )
    if outcome.over_limit or not outcome.grant_ids or outcome.shape is None:
        return None, _stub(entity, bk_name=None, title_attr=None, available=False)
    if not view_ready(head, outcome, revision):
        return None, _stub(entity, bk_name=None, title_attr=None, available=False)
    try:
        full_target = resolve_head(entity.table_name, for_write=False)
    except (EntityNotServing, EntityDeprecated, EntityNotFound):
        return None, _stub(entity, bk_name=None, title_attr=None, available=False)

    names = shape_names(outcome)
    shaped = tuple(attr for attr in full_target.attributes if attr.name in names)
    view = qualified_table(ENTITY_ACCESS_SCHEMA, outcome.shape.view_name)
    narrowed = replace(full_target, attributes=shaped, read_relation=view)
    bk_attr = business_key_attr(shaped)
    title_attr = visible_title_attribute(entity.title_attribute, shaped)
    col_map = {col.attr.name: col for col in outcome.columns}
    if bk_attr is None or not _has_clear_level(col_map.get(bk_attr.name)):
        return None, _stub(
            entity,
            bk_name=bk_attr.name if bk_attr else None,
            title_attr=title_attr,
            available=True,
        )
    return (
        _TargetPlan(
            entity=entity,
            head=head,
            target=narrowed,
            outcome=outcome,
            policy=policy,
            compiled=compiled,
            revision=revision,
            bk_attr=bk_attr,
            title_attr=title_attr,
            keys=keys,
            self_narrowed=False,
        ),
        None,
    )


def _execute_plans(
    plans: list[_TargetPlan],
    ctx: str | None,
    access: DataAccess,
    out: dict[str, dict[str, Any]],
) -> None:
    try:
        with data_sql.entity_read_connection(ctx) as conn:
            for plan in plans:
                started = time.perf_counter()
                try:
                    resolved = _query_target(conn, plan)
                    elapsed = int((time.perf_counter() - started) * 1000)
                    _log_resolve(access, plan, row_count=len(resolved), outcome_code=OUTCOME_OK, duration_ms=elapsed)
                    out[plan.entity.table_name] = {
                        "entity_id": plan.entity.id,
                        "name": plan.entity.name,
                        "table_name": plan.entity.table_name,
                        "business_key": plan.bk_attr.name,
                        "title_attribute": plan.title_attr,
                        "available": True,
                        "resolved": resolved,
                    }
                except Exception as exc:  # noqa: BLE001
                    elapsed = int((time.perf_counter() - started) * 1000)
                    code = getattr(exc, "code", None)
                    _log_resolve(
                        access,
                        plan,
                        row_count=None,
                        outcome_code=code if isinstance(code, str) else "error",
                        duration_ms=elapsed,
                    )
                    out[plan.entity.table_name] = _stub(
                        plan.entity,
                        bk_name=plan.bk_attr.name,
                        title_attr=plan.title_attr,
                        available=False,
                    )
    except Exception:  # noqa: BLE001
        for plan in plans:
            out.setdefault(
                plan.entity.table_name,
                _stub(
                    plan.entity,
                    bk_name=plan.bk_attr.name,
                    title_attr=plan.title_attr,
                    available=False,
                ),
            )


def _query_target(conn: Any, plan: _TargetPlan) -> list[dict[str, Any]]:
    assert plan.outcome.shape is not None
    row_dependent = predicate_depends_on_row(plan.outcome.shape)
    fields = ["row_id", plan.bk_attr.name]
    if plan.title_attr and plan.title_attr != plan.bk_attr.name:
        fields.append(plan.title_attr)
    withheld_field = plan.outcome.withheld_field
    if withheld_field:
        fields.append(withheld_field)

    resolved: list[dict[str, Any]] = []
    for offset in range(0, len(plan.keys), FILTER_IN_VALUES_MAX):
        chunk = list(plan.keys[offset : offset + FILTER_IN_VALUES_MAX])
        compiled = compile_filters(
            {"field": plan.bk_attr.name, "op": "in", "value": chunk},
            plan.target,
            require_leaf=False,
        )
        assert compiled is not None
        rows = data_sql.query_in_rows(
            conn,
            plan.target,
            fields=fields,
            compiled=compiled,
            row_dependent=row_dependent,
            limit=len(chunk),
        )
        for row in rows:
            withheld = (
                set(row.get(withheld_field) or ())
                if withheld_field and isinstance(row.get(withheld_field), list)
                else set()
            )
            if plan.bk_attr.name in withheld or row.get(plan.bk_attr.name) is None:
                continue
            label: str | None = None
            if plan.title_attr and plan.title_attr not in withheld:
                raw_label = row.get(plan.title_attr)
                if raw_label is not None and raw_label != "":
                    label = str(raw_label)
            resolved.append(
                {
                    "business_key": row[plan.bk_attr.name],
                    "row_id": row["row_id"],
                    "label": label,
                }
            )
    return resolved


def _log_resolve(
    access: DataAccess,
    plan: _TargetPlan,
    *,
    row_count: int | None,
    outcome_code: str,
    duration_ms: int,
) -> None:
    view_name = plan.outcome.shape.view_name if plan.outcome.shape is not None else None
    narrowing = (
        {"type": access.narrow.kind, "id": access.narrow.id}
        if access.narrow is not None
        else None
    )
    get_access_store().append_log(
        AccessLogRecord(
            id=new_access_log_id(),
            created_at=utc_now(),
            user_id=access.user.id,
            pat_id=current_actor_token_id(),
            request_id=get_request_id(),
            entity_id=plan.entity.id,
            verb="resolve",
            effective_grant_ids=list(plan.outcome.grant_ids),
            narrowing=narrowing,
            view_name=view_name,
            policy_revision=plan.revision,
            row_count=row_count,
            outcome_code=outcome_code,
            preview_subject_user_id=None,
            duration_ms=duration_ms,
            sql_sha256=None,
            statement_summary=None,
        )
    )


def _stub(
    entity: BusinessEntityRecord,
    *,
    bk_name: str | None,
    title_attr: str | None,
    available: bool,
) -> dict[str, Any]:
    return {
        "entity_id": entity.id,
        "name": entity.name,
        "table_name": entity.table_name,
        "business_key": bk_name,
        "title_attribute": title_attr,
        "available": available,
        "resolved": [],
    }
