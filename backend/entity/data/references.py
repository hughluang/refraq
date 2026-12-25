"""Server-side DataLoader for 1-hop Entity Reference display resolution."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from backend.admin.user_store import UserRecord, get_user_store
from backend.entity.access.compiler import Outcome
from backend.entity.access.enforce import (
    DataAccess,
    read_context,
    read_contexts,
    readable_head_attributes,
    try_read_access,
)
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.records import OUTCOME_OK
from backend.entity.access.scope import ReadScope
from backend.entity.data import sql as data_sql
from backend.entity.data.capabilities import FILTER_IN_VALUES_MAX
from backend.entity.data.filters import compile_filters
from backend.entity.data.head import HeadTarget
from backend.entity.data.schema import visible_title_attribute
from backend.entity.lifecycle import is_deprecated
from backend.entity.records import AttributeRecord, BusinessEntityRecord
from backend.entity.reference_binding import business_key_attr
from backend.entity.store import get_entity_store

__all__ = [
    "resolve_preview_references",
    "resolve_references_for_rows",
    "visible_target_titles_for",
]


@dataclass(frozen=True, slots=True)
class _TargetPlan:
    access: DataAccess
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
        shaped = readable_head_attributes(entity.id, scope)
        if shaped is None:
            titles[tid] = None
            continue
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
        _execute_plans([self_plan], read_context(access), out)

    if cross_plans:
        ctx = read_contexts(
            [(plan.access.policy, plan.access.compiled) for plan in cross_plans],
            ReadScope(person=access.person, narrow=access.narrow),
            action="read",
        )
        _execute_plans(cross_plans, ctx, out)

    return out


def _has_clear_level(column: Any) -> bool:
    if column is None:
        return False
    return any(level.mode == "clear" for level in column.levels)


def _readable_targets(
    access: DataAccess, target_ids: tuple[str, ...]
) -> frozenset[str]:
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

    reuse = entity_id == access.target.entity.id and access.narrow is not None
    decided = (
        access
        if reuse
        else try_read_access(
            entity_id,
            access.user,
            scope=ReadScope(person=access.person, narrow=access.narrow),
        )
    )
    return _target_plan(entity, decided, keys, self_narrowed=reuse)


def _target_plan(
    entity: BusinessEntityRecord,
    decided: DataAccess | None,
    keys: tuple[Any, ...],
    *,
    self_narrowed: bool = False,
) -> tuple[_TargetPlan | None, dict[str, Any] | None]:
    if decided is None:
        return None, _stub(entity, bk_name=None, title_attr=None, available=False)
    bk_attr = business_key_attr(decided.target.attributes)
    title_attr = visible_title_attribute(
        entity.title_attribute, decided.target.attributes
    )
    col_map = {col.attr.name: col for col in decided.outcome.columns}
    if bk_attr is None or not _has_clear_level(col_map.get(bk_attr.name)):
        return None, _stub(
            entity,
            bk_name=bk_attr.name if bk_attr else None,
            title_attr=title_attr,
            available=True,
        )
    return (
        _TargetPlan(
            access=decided,
            bk_attr=bk_attr,
            title_attr=title_attr,
            keys=keys,
            self_narrowed=self_narrowed,
        ),
        None,
    )


def _execute_plans(
    plans: list[_TargetPlan],
    ctx: str | None,
    out: dict[str, dict[str, Any]],
    *,
    preview_subject_user_id: str | None = None,
) -> None:
    try:
        with data_sql.entity_read_connection(ctx) as conn:
            for plan in plans:
                entity = plan.access.target.entity
                started = time.perf_counter()
                try:
                    resolved = _query_target(conn, plan)
                    elapsed = int((time.perf_counter() - started) * 1000)
                    plan.access.log(
                        row_count=len(resolved),
                        outcome_code=OUTCOME_OK,
                        verb="resolve",
                        duration_ms=elapsed,
                        preview_subject_user_id=preview_subject_user_id,
                    )
                    out[entity.table_name] = {
                        "entity_id": entity.id,
                        "name": entity.name,
                        "table_name": entity.table_name,
                        "business_key": plan.bk_attr.name,
                        "title_attribute": plan.title_attr,
                        "available": True,
                        "resolved": resolved,
                    }
                except Exception as exc:  # noqa: BLE001
                    elapsed = int((time.perf_counter() - started) * 1000)
                    code = getattr(exc, "code", None)
                    plan.access.log(
                        row_count=None,
                        outcome_code=code if isinstance(code, str) else "error",
                        verb="resolve",
                        duration_ms=elapsed,
                        preview_subject_user_id=preview_subject_user_id,
                    )
                    out[entity.table_name] = _stub(
                        entity,
                        bk_name=plan.bk_attr.name,
                        title_attr=plan.title_attr,
                        available=False,
                    )
    except Exception:  # noqa: BLE001
        for plan in plans:
            entity = plan.access.target.entity
            out.setdefault(
                entity.table_name,
                _stub(
                    entity,
                    bk_name=plan.bk_attr.name,
                    title_attr=plan.title_attr,
                    available=False,
                ),
            )


def _query_target(conn: Any, plan: _TargetPlan) -> list[dict[str, Any]]:
    row_dependent = plan.access.row_dependent
    fields = ["row_id", plan.bk_attr.name]
    if plan.title_attr and plan.title_attr != plan.bk_attr.name:
        fields.append(plan.title_attr)
    withheld_field = plan.access.outcome.withheld_field
    if withheld_field:
        fields.append(withheld_field)

    resolved: list[dict[str, Any]] = []
    for offset in range(0, len(plan.keys), FILTER_IN_VALUES_MAX):
        chunk = list(plan.keys[offset : offset + FILTER_IN_VALUES_MAX])
        compiled = compile_filters(
            {"field": plan.bk_attr.name, "op": "in", "value": chunk},
            plan.access.target,
            require_leaf=False,
        )
        assert compiled is not None
        rows = data_sql.query_in_rows(
            conn,
            plan.access.target,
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


def _preview_targets(
    keys: dict[str, dict[Any, None]],
    caller: UserRecord,
    scope: ReadScope,
    subject_id: str,
) -> dict[str, dict[str, Any]]:
    """Use signed target views even for self references. Attribute reads to the operator."""
    plans: list[_TargetPlan] = []
    groups: dict[str, dict[str, Any]] = {}
    for tid in keys:
        entity = get_entity_store().get_entity(tid)
        if entity is None:
            continue
        access = try_read_access(tid, caller, scope=scope)
        plan, stub = _target_plan(entity, access, tuple(keys[tid]))
        if stub:
            groups[entity.table_name] = stub
        if plan:
            # A possibly masked key cannot establish target row identity.
            key = next(
                c
                for c in plan.access.outcome.columns
                if c.attr.name == plan.bk_attr.name
            )
            if all(level.mode == "clear" for level in key.levels):
                plans.append(plan)
    if plans:
        ctx = read_contexts(
            [(p.access.policy, p.access.compiled) for p in plans], scope, action="read"
        )
        _execute_plans(plans, ctx, groups, preview_subject_user_id=subject_id)
    return {g["entity_id"]: g for g in groups.values()}


def resolve_preview_references(
    rows: list[dict[str, Any]],
    attributes: tuple[AttributeRecord, ...],
    outcome: Outcome,
    scope: ReadScope,
    *,
    caller_user_id: str,
) -> None:
    """Attach display-only results to eligible cells, never a page-wide key lookup."""
    targets = {a.name: a.target_entity_id for a in attributes if a.type == "reference"}
    if not targets:
        return
    modes = {
        c.attr.name: dict(c.grant_modes)
        for c in outcome.columns
        if c.attr.name in targets
    }
    keys: dict[str, dict[Any, None]] = {}
    cells: list[tuple[dict[str, Any], str, Any]] = []
    for row in rows:
        refs: dict[str, Any] = {}
        row["__references"] = refs
        for name, grants in modes.items():
            value = row.get(name)
            tid = targets[name]
            if not tid or value in (None, "") or name in row.get("__withheld", ()):
                continue
            sources = row["__sources"].get(name)
            if not sources or any(grants.get(gid) != "clear" for gid in sources):
                continue
            refs[name] = {"status": "inaccessible"}
            keys.setdefault(tid, {})[value] = None
            cells.append((refs[name], tid, value))
    if not cells:
        return
    subject_id = scope.person.user_id
    try:
        caller = get_user_store().get_by_id(caller_user_id)
        if caller is None:
            raise LookupError(caller_user_id)
        viewer_scope = ReadScope(person=person_of(caller), narrow=None)
        visible = readable_entity_ids(tuple(keys), scope)
        if viewer_scope != scope:
            visible &= readable_entity_ids(tuple(keys), viewer_scope)
        eligible = {tid: values for tid, values in keys.items() if tid in visible}
        if not eligible:
            return
        subject = _preview_targets(eligible, caller, scope, subject_id)
        viewer = (
            subject
            if viewer_scope == scope
            else _preview_targets(eligible, caller, viewer_scope, subject_id)
        )
    except Exception:  # Resolution must not fail the source page.
        for cell, _, _ in cells:
            cell["status"] = "unavailable"
        return

    def index(
        groups: dict[str, dict[str, Any]],
    ) -> dict[tuple[str, Any], dict[str, Any]]:
        return {
            (tid, entry["business_key"]): entry
            for tid, group in groups.items()
            for entry in group["resolved"]
        }

    subject_rows = index(subject)
    viewer_rows = subject_rows if subject is viewer else index(viewer)
    for cell, tid, value in cells:
        if tid not in eligible:
            continue
        if any(
            not groups.get(tid, {}).get("available") for groups in (subject, viewer)
        ):
            cell["status"] = "unavailable"
            continue
        result = subject_rows.get((tid, value))
        allowed = viewer_rows.get((tid, value))
        if result and allowed and result["row_id"] == allowed["row_id"]:
            cell["status"] = "resolved"
            if result["label"] and result["label"] == allowed["label"]:
                cell["label"] = result["label"]
