"""Entity Data API orchestration (check order, batch uniqueness)."""

from __future__ import annotations

import logging
from typing import Any

from backend.admin.system_parameters import resolve_int
from backend.admin.user_store import UserRecord
from backend.core.pagination import ENTITY_LIST
from backend.entity.change_log import SOURCE_USER
from backend.entity.access.compiler import predicate_depends_on_row
from backend.entity.access.enforce import (
    DataAccess,
    open_data_access,
    read_context,
    read_view,
    require_write_grant,
    row_visible,
    writable_names,
    write_locator_target,
)
from backend.entity.access.membership import readable_entity_ids
from backend.entity.access.records import MutationDelta
from backend.entity.access.scope import ReadScope
from backend.entity.data.capabilities import ROW_WRITE_LIMIT, upsert_key_for
from backend.entity.data.discovery import (
    list_readable_domains,
    list_readable_entities,
    readable_inbound_references,
)
from backend.entity.data.filters import compile_filters
from backend.entity.data.head import HeadTarget
from backend.entity.data.observe import build_query_shape
from backend.entity.data.paging import (
    resolve_keyset_query,
    resolve_offset_query,
    resolve_sort,
)
from backend.entity.data.references import (
    resolve_references_for_rows,
    visible_target_titles_for,
)
from backend.entity.data.schema import (
    build_schema,
    dictionary_codes_for_attribute,
)
from backend.entity.data import sql as data_sql
from backend.entity.data.values import (
    encode_inbound,
    encode_inbound_map,
    require_business_key_value,
)
from backend.entity.errors import (
    EntityRequestInvalid,
    EntityRowConflict,
    EntityRowInvalid,
    EntityRowNotFound,
)
from backend.entity.reference_binding import business_key_attr

logger = logging.getLogger(__name__)

__all__ = [
    "create_many_rows",
    "create_row",
    "delete_row",
    "delete_where_rows",
    "dictionary_codes_for",
    "get_row",
    "get_row_response",
    "list_readable_domains",
    "list_readable_entities",
    "query_rows",
    "schema_for",
    "update_row",
    "update_where_rows",
    "upsert_one",
]


def schema_for(
    table_name: str,
    body: dict[str, Any],
    user: UserRecord,
    *,
    truncate_codes: bool = True,
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="schema", action="read", for_write=False
    ) as session:
        access = session.access
        unknown = set(body) - {"narrow"}
        if unknown:
            raise EntityRequestInvalid(
                f"Unknown top-level key(s): {', '.join(sorted(unknown))}"
            )
        visible_ids = _visible_reference_targets(access)
        schema = build_schema(
            access.target,
            page_limit_max=resolve_int("entity_page_limit_max").value,
            visible_entity_ids=visible_ids,
            visible_target_titles=visible_target_titles_for(
                access.target,
                ReadScope(person=access.person, narrow=access.narrow),
                visible_ids,
            ),
            truncate_codes=truncate_codes,
        )
        _annotate_schema(schema, access)
        schema["inbound_references"] = readable_inbound_references(
            access.target.entity.id,
            ReadScope(person=access.person, narrow=access.narrow),
        )
        return schema


def dictionary_codes_for(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name,
        user,
        body,
        verb="dictionary-codes",
        action="read",
        for_write=False,
    ) as session:
        access = session.access
        unknown = set(body) - {"attribute", "query_text", "limit", "offset", "narrow"}
        if unknown:
            raise EntityRequestInvalid(
                f"Unknown top-level key(s): {', '.join(sorted(unknown))}"
            )
        attribute = body.get("attribute")
        if not isinstance(attribute, str) or not attribute:
            raise EntityRequestInvalid("attribute must be a non-empty string")
        found = next(
            (attr for attr in access.target.attributes if attr.name == attribute),
            None,
        )
        if found is None:
            raise EntityRequestInvalid(f"Attribute '{attribute}' was not found")
        if found.type != "dictionary":
            raise EntityRequestInvalid(f"Attribute '{attribute}' is not a dictionary")

        query_text = body.get("query_text")
        if query_text is not None and not isinstance(query_text, str):
            raise EntityRequestInvalid("query_text must be a string")

        limit_raw = body.get("limit")
        if limit_raw is None:
            limit = ENTITY_LIST.default_limit
        elif (
            isinstance(limit_raw, bool)
            or not isinstance(limit_raw, int)
            or limit_raw < 1
            or limit_raw > ENTITY_LIST.max_limit
        ):
            raise EntityRequestInvalid(
                f"limit must be an integer between 1 and {ENTITY_LIST.max_limit}"
            )
        else:
            limit = limit_raw

        offset_raw = body.get("offset")
        if offset_raw is None:
            offset = 0
        elif (
            isinstance(offset_raw, bool)
            or not isinstance(offset_raw, int)
            or offset_raw < 0
        ):
            raise EntityRequestInvalid("offset must be an integer >= 0")
        else:
            offset = offset_raw

        codes = dictionary_codes_for_attribute(found, access.target)
        if query_text:
            needle = query_text.casefold()
            codes = [
                item
                for item in codes
                if needle in str(item["code"]).casefold()
                or (
                    isinstance(item.get("label"), str)
                    and needle in item["label"].casefold()
                )
            ]
        page_items = codes[offset : offset + limit]
        session.set_row_count(len(page_items))
        return {
            "items": page_items,
            "total": len(codes),
            "limit": limit,
            "offset": offset,
        }


def create_row(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="create", action="write", for_write=True
    ) as session:
        access = session.access
        _forbid_keys(body, allowed={"values"}, verb="create")
        values_raw = _require_object(body.get("values"), "values")
        encoded = encode_inbound_map(values_raw, access.target, partial=False)
        require_write_grant(
            access, written=set(encoded), before=[], after=[encoded]
        )
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            row_id = data_sql.insert_row(conn, access.target, encoded)
        row = _present(access, [row_id])[0]
        session.record_mutation(MutationDelta(inserted=1))
        return row


def create_many_rows(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> list[dict[str, Any]]:
    with open_data_access(
        table_name, user, body, verb="create-many", action="write", for_write=True
    ) as session:
        access = session.access
        target = access.target
        _forbid_keys(body, allowed={"items"}, verb="create-many")
        items = body.get("items")
        if not isinstance(items, list):
            raise EntityRequestInvalid("items must be an array")
        if not items or len(items) > ROW_WRITE_LIMIT:
            raise EntityRequestInvalid(
                f"items length must be between 1 and {ROW_WRITE_LIMIT}"
            )
        encoded_items: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise EntityRequestInvalid(f"items[{index}] must be an object")
            if set(item.keys()) != {"values"}:
                raise EntityRequestInvalid(
                    f"items[{index}] must be an object with only values"
                )
            values_raw = _require_object(item.get("values"), f"items[{index}].values")
            encoded_items.append(
                encode_inbound_map(values_raw, target, partial=False)
            )
        _reject_batch_unique_dups(target, encoded_items)
        written = set().union(*(set(item) for item in encoded_items))
        require_write_grant(
            access, written=written, before=[], after=encoded_items
        )
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            row_ids = [
                data_sql.insert_row(conn, target, values) for values in encoded_items
            ]
        rows = _present(access, row_ids)
        session.record_mutation(MutationDelta(inserted=len(rows)))
        return rows


def get_row(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    return get_row_response(table_name, body, user)["row"]


def get_row_response(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="get", action="read", for_write=False
    ) as session:
        access = session.access
        column, value = _locator(
            body, access.target, verb="get", extra={"resolve_references", "include_clear_user_fields"}
        )
        resolve_refs = _read_flag(body, "resolve_references")
        include_users = _read_flag(body, "include_clear_user_fields")
        with data_sql.entity_read_connection(read_context(access)) as conn:
            row = data_sql.select_by_column(
                conn,
                access.target,
                column,
                value,
                withheld_field=access.outcome.withheld_field,
            )
        session.set_row_count(1)
        response: dict[str, Any] = {"row": row}
        if include_users:
            response["clear_user_fields"] = _clear_user_fields(access)
        if resolve_refs:
            response["references"] = resolve_references_for_rows(access, [row])
        return response


def update_row(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="update", action="write", for_write=True
    ) as session:
        access = session.access
        target = access.target
        if "filters" in body:
            raise EntityRequestInvalid("update must not include filters")
        column, value = _locator(
            body, write_locator_target(access), verb="update", extra={"values"}
        )
        values_raw = _require_object(body.get("values"), "values")
        if not values_raw:
            raise EntityRowInvalid("values must not be empty")
        _reject_business_key_write(values_raw, target)
        encoded = encode_inbound_map(values_raw, target, partial=True)
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            pre, driver = data_sql.select_stored_row(
                conn, access.full, column, value
            )
            if not row_visible(access, pre):
                raise EntityRowNotFound()
            post = {**pre, **encoded}
            require_write_grant(
                access, written=set(encoded), before=[pre], after=[post]
            )
            row_id = int(pre["row_id"])
            changed = _assignment_differs(target, driver, encoded)
            if changed:
                data_sql.update_ids(conn, target, [row_id], encoded)
        row = _present(access, [row_id])[0]
        if changed:
            session.record_mutation(MutationDelta(updated=1))
        else:
            session.record_mutation(MutationDelta())
        return row


def delete_row(table_name: str, body: dict[str, Any], user: UserRecord) -> None:
    with open_data_access(
        table_name, user, body, verb="delete", action="write", for_write=True
    ) as session:
        access = session.access
        column, value = _locator(body, write_locator_target(access), verb="delete")
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            pre = data_sql.select_by_column(conn, access.full, column, value, lock=True)
            if not row_visible(access, pre):
                raise EntityRowNotFound()
            require_write_grant(
                access, written=set(), before=[pre], after=[]
            )
            data_sql.delete_ids(conn, access.target, [int(pre["row_id"])])
        session.record_mutation(MutationDelta(deleted=1))


def query_rows(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="query", action="read", for_write=False
    ) as session:
        access = session.access
        target = access.target
        if "cursor" in body:
            raise EntityRequestInvalid("cursor is not supported")
        if "keys" in body:
            raise EntityRequestInvalid("unknown top-level key")
        known = {
            "filters", "fields", "sort", "limit", "offset",
            "include_total", "total_mode", "after_row_id", "narrow",
            "resolve_references", "include_clear_user_fields",
        }
        unknown = set(body) - known
        if unknown:
            raise EntityRequestInvalid(
                f"Unknown top-level key(s): {', '.join(sorted(unknown))}"
            )
        resolve_refs = _read_flag(body, "resolve_references")
        include_users = _read_flag(body, "include_clear_user_fields")
        keyset = "after_row_id" in body
        if keyset and "sort" in body:
            raise EntityRequestInvalid("after_row_id cannot be combined with sort")
        if keyset and "offset" in body:
            raise EntityRequestInvalid("after_row_id cannot be combined with offset")
        if keyset and body.get("total_mode") not in (None, "none"):
            raise EntityRequestInvalid(
                "after_row_id cannot be combined with total_mode"
            )
        sort = resolve_sort(body, target)
        fields = _read_fields(
            _resolve_fields(body.get("fields"), target),
            access.outcome.withheld_field,
        )
        filters = body.get("filters")
        compiled = compile_filters(filters, target, require_leaf=False)
        row_dependent = predicate_depends_on_row(access.outcome.shape)
        ctx = read_context(access)
        page_limit_max = resolve_int("entity_page_limit_max").value
        if keyset:
            limit, after = resolve_keyset_query(body, maximum=page_limit_max)
            with data_sql.entity_read_connection(ctx) as conn:
                items, next_after = data_sql.query_keyset(
                    conn,
                    target,
                    fields=fields,
                    compiled=compiled,
                    row_dependent=row_dependent,
                    limit=limit,
                    after_row_id=after,
                )
            session.set_row_count(len(items))
            response: dict[str, Any] = {
                "items": items,
                "limit": limit,
                "next_after_row_id": next_after,
            }
            if include_users:
                response["clear_user_fields"] = _clear_user_fields(access, fields)
            if resolve_refs:
                response["references"] = resolve_references_for_rows(
                    access, items, fields=fields
                )
            return response
        limit, offset, total_mode = resolve_offset_query(body, maximum=page_limit_max)
        lane, cost, estimate_rows, estimate_failed = _choose_lane(
            ctx,
            target,
            compiled,
            limit=limit,
            offset=offset,
            sort=sort,
            total_mode=total_mode,
        )
        with data_sql.entity_read_connection(ctx, lane=lane) as conn:
            page = data_sql.query_page(
                conn,
                target,
                fields=fields,
                compiled=compiled,
                row_dependent=row_dependent,
                limit=limit,
                offset=offset,
                total_mode=total_mode,
                sort=sort,
            )
        session.set_row_count(len(page.items))
        session.set_query_shape(
            build_query_shape(
                filters=filters,
                sort=body.get("sort"),
                limit=limit,
                offset=offset,
                total_mode=total_mode,
                lane=lane,
                estimate_cost=cost,
                estimate_rows=(
                    estimate_rows
                    if estimate_rows is not None
                    else page.estimated_total
                ),
                estimate_error=estimate_failed or page.estimate_failed,
            )
        )
        offset_response: dict[str, Any] = {
            "items": page.items,
            "total": page.total,
            "has_more": page.has_more,
            "limit": limit,
            "offset": offset,
        }
        if page.estimated_total is not None:
            offset_response["estimated_total"] = page.estimated_total
        if include_users:
            offset_response["clear_user_fields"] = _clear_user_fields(access, fields)
        if resolve_refs:
            offset_response["references"] = resolve_references_for_rows(
                access, page.items, fields=fields
            )
        return offset_response


def _choose_lane(
    ctx: str | None,
    target: Any,
    compiled: Any,
    *,
    limit: int,
    offset: int,
    sort: Any,
    total_mode: str,
) -> tuple[str, float | None, int | None, bool]:
    """Observe or enforce a cost lane. A failed estimate stays on the fast lane.

    The last value is true when the estimate failed. Capacity and deadline
    errors propagate. Lane mode ``off`` does not estimate.
    """
    from backend.core.errors import AppError
    from backend.entity.parameters import (
        entity_query_cost_threshold,
        entity_query_lane_mode,
    )

    mode = entity_query_lane_mode()
    if mode == "off":
        return "fast", None, None, False
    try:
        with data_sql.entity_read_connection(ctx) as conn:
            cost, rows, failed = data_sql.explain_page_cost(
                conn,
                target,
                compiled,
                limit=limit,
                offset=offset,
                sort=sort,
                total_mode=total_mode,
            )
    except AppError:
        raise
    except Exception:
        logger.warning("entity lane estimate failed", exc_info=True)
        return "fast", None, None, True
    if (
        mode == "enforce"
        and cost is not None
        and cost > entity_query_cost_threshold()
    ):
        return "slow", cost, rows, failed
    return "fast", cost, rows, failed


def update_where_rows(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="update-where", action="write", for_write=True
    ) as session:
        access = session.access
        target = access.target
        _forbid_keys(body, allowed={"filters", "set"}, verb="update-where")
        set_raw = _require_object(body.get("set"), "set")
        if not set_raw:
            raise EntityRowInvalid("set must not be empty")
        _reject_business_key_write(set_raw, target)
        compiled = compile_filters(
            body.get("filters"), write_locator_target(access), require_leaf=True
        )
        assert compiled is not None
        encoded = encode_inbound_map(set_raw, target, partial=True)
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            pairs = data_sql.select_stored_matching(conn, access.full, compiled)
            visible = [
                (decoded, driver)
                for decoded, driver in pairs
                if row_visible(access, decoded)
            ]
            decoded_rows = [decoded for decoded, _driver in visible]
            posts = [{**decoded, **encoded} for decoded, _driver in visible]
            require_write_grant(
                access, written=set(encoded), before=decoded_rows, after=posts
            )
            changed_ids = [
                int(decoded["row_id"])
                for decoded, driver in visible
                if _assignment_differs(target, driver, encoded)
            ]
            affected = (
                data_sql.update_ids(conn, target, changed_ids, encoded)
                if changed_ids
                else 0
            )
        session.record_mutation(MutationDelta(updated=affected))
        return {"affected": affected}


def delete_where_rows(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    with open_data_access(
        table_name, user, body, verb="delete-where", action="write", for_write=True
    ) as session:
        access = session.access
        target = access.target
        _forbid_keys(body, allowed={"filters"}, verb="delete-where")
        compiled = compile_filters(
            body.get("filters"), write_locator_target(access), require_leaf=True
        )
        assert compiled is not None
        with data_sql.entity_connection(access.target) as conn:
            data_sql.set_change_log_actor(conn, SOURCE_USER, user.id)
            rows = data_sql.select_matching(conn, access.full, compiled)
            visible = [row for row in rows if row_visible(access, row)]
            require_write_grant(
                access, written=set(), before=visible, after=[]
            )
            affected = data_sql.delete_ids(
                conn, target, [int(row["row_id"]) for row in visible]
            )
        session.record_mutation(MutationDelta(deleted=affected))
        return {"affected": affected}


def upsert_one(
    table_name: str, body: dict[str, Any], user: UserRecord
) -> tuple[dict[str, Any], bool]:
    with open_data_access(
        table_name, user, body, verb="upsert", action="write", for_write=True
    ) as session:
        access = session.access
        row_id, delta = _upsert_body(access, body)
        row = _present(access, [row_id])[0]
        session.record_mutation(delta)
        return row, bool(delta.inserted)


def _upsert_body(
    access: DataAccess, body: dict[str, Any]
) -> tuple[int, MutationDelta]:
    target = access.target
    _forbid_keys(body, allowed={"key", "values"}, verb="upsert")
    if "key" not in body:
        marked = business_key_attr(target.attributes)
        if marked is None:
            raise EntityRequestInvalid(
                "key is required when the entity has no business_key"
            )
        key_name = marked.name
    else:
        key_name = body.get("key")
        if not isinstance(key_name, str) or not key_name:
            raise EntityRequestInvalid("key must be a non-empty string")
    values_raw = _require_object(body.get("values"), "values")
    by_name = {attr.name: attr for attr in target.attributes}
    attr = by_name.get(key_name)
    if (
        attr is None
        or not upsert_key_for(attr)
        or key_name not in writable_names(access)
    ):
        raise EntityRowInvalid(f"Attribute '{key_name}' is not an upsert_key")
    if key_name not in values_raw or values_raw[key_name] is None:
        raise EntityRowInvalid("values must include a non-null upsert key")
    encoded = encode_inbound_map(values_raw, target, partial=False)
    key_value = encoded[key_name]
    update_values = {name: value for name, value in encoded.items() if name != key_name}
    with data_sql.entity_connection(target) as conn:
        data_sql.set_change_log_actor(conn, SOURCE_USER, access.user.id)
        try:
            found = data_sql.select_stored_row(
                conn, access.full, key_name, key_value
            )
        except EntityRowNotFound:
            found = None
        if found is not None and not row_visible(access, found[0]):
            raise EntityRowConflict()
        if found is None:
            require_write_grant(
                access, written=set(encoded), before=[], after=[encoded]
            )
            return data_sql.insert_row(conn, target, encoded), MutationDelta(inserted=1)
        pre, driver = found
        post = {**pre, **update_values}
        require_write_grant(
            access, written=set(update_values), before=[pre], after=[post]
        )
        row_id = int(pre["row_id"])
        if _assignment_differs(target, driver, update_values):
            updated = data_sql.update_ids(conn, target, [row_id], update_values)
            return row_id, MutationDelta(updated=updated)
        return row_id, MutationDelta()


def _present(access: DataAccess, row_ids: list[int]) -> list[dict[str, Any]]:
    """Written rows through the caller's read view; a row it does not show is only ``row_id``."""
    reader = read_view(access)
    if reader is None:
        return [{"row_id": row_id} for row_id in row_ids]
    with data_sql.entity_read_connection(read_context(reader)) as conn:
        found = data_sql.select_ids(
            conn,
            reader.target,
            row_ids,
            withheld_field=reader.outcome.withheld_field,
        )
    return [found.get(row_id, {"row_id": row_id}) for row_id in row_ids]


def _assignment_differs(
    target: HeadTarget, driver: dict[str, Any], encoded: dict[str, Any]
) -> bool:
    """True when a driver value is distinct from the value this write would set.

    Compares the physical value, not the decoded presentation. Timestamp
    display drops subseconds, so those strings hide a real change. Null matches
    null. A point update skips the statement when this is false for every
    assigned column.
    """
    by_name = {attr.name: attr for attr in target.attributes}
    return any(
        _value_is_distinct(by_name[name], driver.get(name), value)
        for name, value in encoded.items()
    )


def _value_is_distinct(attr: Any, stored: Any, proposed: Any) -> bool:
    if stored is None or proposed is None:
        return stored is not proposed
    if attr.type == "json":
        return _json_is_distinct(stored, proposed.obj)
    return stored != proposed


def _json_is_distinct(stored: Any, proposed: Any) -> bool:
    """jsonb equality. A boolean is not a number, which Python ``!=`` misses."""
    if isinstance(stored, bool) or isinstance(proposed, bool):
        return type(stored) is not type(proposed) or stored is not proposed
    if isinstance(stored, dict) and isinstance(proposed, dict):
        if stored.keys() != proposed.keys():
            return True
        return any(_json_is_distinct(stored[key], proposed[key]) for key in stored)
    if isinstance(stored, list) and isinstance(proposed, list):
        if len(stored) != len(proposed):
            return True
        return any(
            _json_is_distinct(left, right)
            for left, right in zip(stored, proposed, strict=True)
        )
    return stored != proposed


def _reject_batch_unique_dups(
    target: HeadTarget, items: list[dict[str, Any]]
) -> None:
    unique_attrs = [attr.name for attr in target.attributes if attr.unique]
    for name in unique_attrs:
        seen: dict[Any, int] = {}
        for index, item in enumerate(items):
            value = item.get(name)
            if value is None:
                continue
            if value in seen:
                raise EntityRowConflict(
                    f"Duplicate unique value for '{name}' at items "
                    f"{seen[value]} and {index}"
                )
            seen[value] = index


def _read_fields(fields: list[str], withheld_field: str | None) -> list[str]:
    """Append the shape marker. Callers cannot request it by name."""
    if withheld_field:
        return [*fields, withheld_field]
    return fields


def _resolve_fields(raw: Any, target: HeadTarget) -> list[str]:
    allowed = {"row_id", *[attr.name for attr in target.attributes]}
    if raw is None:
        return ["row_id", *[attr.name for attr in target.attributes]]
    if not isinstance(raw, list) or not raw:
        raise EntityRequestInvalid("fields must be a non-empty array")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or item not in allowed:
            raise EntityRowInvalid(f"Unknown field '{item}'")
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _clear_user_fields(access: DataAccess, fields: list[str] | None = None) -> list[str]:
    """Only the policy used for this read can certify the returned columns."""
    selected = set(fields) if fields is not None else None
    return [
        column.attr.name
        for column in access.outcome.columns
        if column.attr.type == "user"
        and (selected is None or column.attr.name in selected)
        and column.levels
        and all(level.mode == "clear" for level in column.levels)
    ]


def _read_flag(body: dict[str, Any], key: str) -> bool:
    raw = body.get(key, False)
    if not isinstance(raw, bool):
        raise EntityRequestInvalid(f"{key} must be a boolean")
    return raw


def _forbid_keys(
    body: dict[str, Any], *, allowed: set[str], verb: str
) -> None:
    unknown = set(body.keys()) - allowed
    if unknown:
        raise EntityRequestInvalid(
            f"Unknown top-level key(s) for {verb}: {', '.join(sorted(unknown))}"
        )


def _require_object(raw: Any, name: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise EntityRequestInvalid(f"{name} must be an object")
    return raw


def _require_row_id(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise EntityRequestInvalid("row_id must be an integer >= 1")
    return raw


def _locator(
    body: dict[str, Any],
    target: HeadTarget,
    *,
    verb: str,
    extra: set[str] | None = None,
) -> tuple[str, Any]:
    allowed = {"row_id", "business_key"}
    if extra:
        allowed |= extra
    _forbid_keys(body, allowed=allowed, verb=verb)
    has_row = "row_id" in body
    has_key = "business_key" in body
    if has_row == has_key:
        raise EntityRequestInvalid(
            "exactly one of row_id or business_key is required"
        )
    if has_row:
        return "row_id", _require_row_id(body.get("row_id"))
    marked = business_key_attr(target.attributes)
    if marked is None:
        raise EntityRequestInvalid("business_key is not declared on this entity")
    try:
        require_business_key_value(marked, body.get("business_key"))
        encoded = encode_inbound(marked, body.get("business_key"), target)
    except EntityRowInvalid as exc:
        raise EntityRequestInvalid(exc.message) from exc
    if encoded is None:
        raise EntityRequestInvalid("business_key must not be null")
    return marked.name, encoded


def _reject_business_key_write(values: dict[str, Any], target: HeadTarget) -> None:
    marked = business_key_attr(target.attributes)
    if marked is not None and marked.name in values:
        raise EntityRowInvalid(
            f"Attribute '{marked.name}' is the business key and cannot be changed"
        )


def _visible_reference_targets(access: DataAccess) -> frozenset[str]:
    """Entity ids a reference target block may name.

    The caller is already reading this Entity, so a self-reference stays
    visible. Every other target needs an effective read grant.
    ``entity:write`` is not consulted.
    """
    wanted = {
        attr.target_entity_id
        for attr in access.target.attributes
        if attr.type == "reference" and attr.target_entity_id
    }
    visible = {access.target.entity.id}
    others = wanted - visible
    if others:
        visible.update(
            readable_entity_ids(
                tuple(others),
                ReadScope(person=access.person, narrow=access.narrow),
            )
        )
    return frozenset(visible)


def _annotate_schema(schema: dict[str, Any], access: DataAccess) -> None:
    clear = writable_names(access)
    by_name = {column.attr.name: column for column in access.outcome.columns}
    for attr in schema["attributes"]:
        column = by_name.get(attr["name"])
        if column is None:
            continue
        attr["attribute_id"] = column.attr.attribute_id
        attr["presentation"] = {
            "row_varying": column.row_varying,
            "levels": [
                {"key": level.key, "mode": level.mode} for level in column.levels
            ],
            "may_be_withheld": column.may_be_withheld,
        }
        attr["writable"] = attr["name"] in clear
        if not attr["writable"]:
            attr["upsert_key"] = False
    schema["withheld_field"] = access.outcome.withheld_field
    schema["access"] = {
        "policy_revision": access.revision,
        "narrowed": access.narrow is not None,
    }
