"""Inspect one serving Entity and optionally restore its existing recording policy."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, replace
from typing import Any

from sqlalchemy import Connection, text

from backend.core.time import utc_now
from backend.entity import change_log, publish
from backend.entity.ddl import ENTITY_DATA_SCHEMA
from backend.entity.entity_db import get_entity_engine
from backend.entity.lifecycle import PUBLISHED, any_publishing, latest_published_of
from backend.entity.locks import try_acquire_entity_table_lock
from backend.entity.service import require_entity
from backend.entity.store import get_entity_store
from backend.entity.table_name import physical_table_name
from backend.entity.table_port import view_base_table
from backend.entity.write_fence import acquire_publish_fence

_TRIGGERS = {"change_log_insert", "change_log_update", "change_log_delete"}


def _tables(
    conn: Connection, names: list[str], recording: bool
) -> tuple[set[str], list[str], dict[str, list[str]]]:
    rows = conn.execute(
        text(
            "SELECT c.relname, c.relkind, t.tgname, t.tgenabled, "
            "t.tgfoid = 'entity_change_log.append_change()'::regprocedure "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_trigger t ON t.tgrelid = c.oid AND NOT t.tgisinternal "
            "WHERE n.nspname = :schema AND c.relname = ANY(:names)"
        ),
        {"schema": ENTITY_DATA_SCHEMA, "names": names},
    )
    found: dict[str, set[str]] = {}
    invalid = set()
    for table, kind, trigger, enabled, appends in rows:
        if kind != "r":
            invalid.add(table)
            continue
        active = found.setdefault(table, set())
        if appends and enabled in {"O", "A"}:
            active.add(trigger)
    expected = _TRIGGERS if recording else set()
    drift = {
        name: sorted(active ^ expected)
        for name, active in found.items()
        if active != expected
    }
    return set(found), sorted(invalid), drift


def _inspect(conn: Connection, entity_id: str, repair: str | None) -> dict[str, Any]:
    store = get_entity_store()
    entity = store.get_entity(entity_id)
    versions = store.list_all_versions(entity_id)
    head = latest_published_of(versions)
    if entity is None or head is None:
        raise ValueError("Entity has no published version")
    publishing = any_publishing(versions)
    physical = physical_table_name(head, entity.table_name)
    serving = view_base_table(conn, ENTITY_DATA_SCHEMA, entity.table_name)
    candidates = {
        name for v in versions if v.publish_status == PUBLISHED
        and (name := physical_table_name(v, entity.table_name)) is not None
    }
    tables, invalid, drift = _tables(conn, list(candidates), head.change_log_enabled)
    missing = sorted(candidates - tables - set(invalid) - {physical})
    effective = change_log.read_effective(conn, entity_id)
    matching_policy = (
        effective
        if effective is not None
        and effective.recording == head.change_log_enabled
        and effective.retention_days == head.change_log_retention_days
        else None
    )
    head_matches = physical in tables and physical == serving
    ok = (
        head_matches and not (missing or drift or invalid or publishing)
        and matching_policy is not None and matching_policy.applied_version_id == head.id
        and head.change_log_policy == "applied"
    )
    report = {
        "ok": ok, "entity_id": entity_id, "version_id": head.id,
        "publishing": publishing, "head_table": physical, "serving_table": serving,
        "head_matches": head_matches, "missing_historical": missing,
        "invalid_relations": invalid, "trigger_drift": drift,
        "recording": head.change_log_enabled, "retention_days": head.change_log_retention_days,
        "change_log_policy": head.change_log_policy,
        "effective": asdict(effective) if effective is not None else None,
    }
    if repair is None:
        return report
    if repair != head.id or publishing:
        raise ValueError("Repair requires the latest published version and no publication in progress")
    if not physical or not head_matches or invalid or entity.deprecated_at is not None:
        raise ValueError("Repair requires a serving head with matching physical tables")
    if not head.change_log_enabled or matching_policy is None:
        raise ValueError("Repair requires an existing enabled policy with matching retention")
    if not ok:
        # Keep the policy and history intact, even if publication normally purges entries.
        change_log.install_triggers(conn, entity_id, sorted(tables))
        change_log.write_effective(conn, replace(matching_policy, applied_version_id=head.id))
        publish._verify_activation(conn, entity, head, physical)
        if _tables(conn, sorted(tables), True)[2]:
            raise RuntimeError("Historical Change Log triggers did not converge")
    return report


def check_change_log(entity_id: str, *, repair: str | None = None) -> dict[str, Any]:
    """Report drift. Only an explicit published version ID requests repair."""
    engine = get_entity_engine()
    if repair is None:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            return _inspect(conn, entity_id, None)
    lock = try_acquire_entity_table_lock(entity_id)
    if lock is None:
        raise ValueError("Entity lifecycle operation in progress")
    try:
        with engine.begin() as conn:
            acquire_publish_fence(conn, entity_id)
            before = _inspect(conn, entity_id, repair)
        if before["ok"]:
            return before
        # Only acknowledge the entity-database changes once their transaction committed.
        store = get_entity_store()
        versions = store.list_all_versions(entity_id)
        head = latest_published_of(versions)
        if head is None or head.id != repair or any_publishing(versions):
            raise ValueError("Publication changed during repair. Check the Entity again.")
        entity = require_entity(entity_id)
        for item in versions:
            if (
                item.publish_status == PUBLISHED and item.id != head.id
                and physical_table_name(item, entity.table_name) in before["missing_historical"]
            ):
                store.save_version(replace(item, materialized_attributes=[], updated_at=utc_now()))
        publish._store_policy_applied(head.id)
        return check_change_log(entity_id)
    finally:
        lock.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entity_id")
    parser.add_argument("--repair", metavar="PUBLISHED_VERSION_ID")
    args = parser.parse_args()
    try:
        report = check_change_log(args.entity_id, repair=args.repair)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
