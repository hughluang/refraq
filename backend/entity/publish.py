"""One Publish attempt: accept a version, then create its table and store published."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)

from backend.admin.audit import persist_audit_event
from backend.admin.audit_store import MemoryAuditStore, get_audit_store
from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.entity.access.compiler import compile_policy
from backend.entity.access.records import GrantRecord, ProfileRecord
from backend.entity.access.seed import (
    ALL_CLEAR_KEY,
    candidate_publisher_grant,
    ensure_system_grant,
)
from backend.entity.access.plan import load_policy, make_head
from backend.entity.access.store import get_access_store
from backend.entity.access.views import (
    persist_ready,
    profile_view_statements,
    restore_profile_views,
)
from backend.entity import change_log as entity_change_log
from backend.entity.change_log import (
    ChangeLogEffective,
    delete_entries,
    delete_entries_before,
    install_triggers,
    remove_triggers,
)
from backend.entity.classify import classify_shapes
from backend.entity.ddl import ENTITY_DATA_SCHEMA, attr_wants_index
from backend.entity.dictionary_binding import (
    bind_publish,
    freeze_publish_bindings,
    frozen_bindings_cover,
    require_attribute_dictionaries,
)
from backend.entity.entity_db import get_entity_engine
from backend.entity.errors import (
    EntityAttributeInvalid,
    EntityNotUnpublished,
    EntityPublishEmpty,
    EntityPublishing,
    EntityVersionSuperseded,
)
from backend.entity.ids import new_attribute_id
from backend.entity.kinds import KIND_RECONCILE
from backend.entity.lifecycle import (
    PUBLISHED,
    PUBLISHING,
    UNPUBLISHED,
    current_version_of,
    latest_published_of,
)
from backend.entity.preserve_rows import require_preserve_rows
from backend.entity.projection import drop_entity_projection
from backend.entity.reference_binding import (
    bind_reference_publish,
    freeze_reference_bindings,
    frozen_reference_bindings_cover,
    require_business_key_stable,
)
from backend.entity.publish_confirmation import change_log_publish_effect
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.entity.service import (
    _assert_not_deprecated,
    _require_writable_shape,
    change_log_on_entity_database,
    live_change_log,
    require_entity,
    require_version,
)
from backend.entity.store import get_entity_store
from backend.entity.validate import TITLE_ATTRIBUTE_TYPES
from backend.entity.table_name import (
    compose_physical_table_name,
    physical_table_name,
)
from backend.entity.table_port import (
    EntityTableHasRows,
    EntityTableNameConflict,
    get_entity_table_port,
    view_base_table,
)
from backend.entity.write_fence import acquire_publish_fence
from backend.jobs.store import (
    TERMINAL,
    JobRecord,
    MemoryJobStore,
    append_job_log,
    create_queued_job,
    format_job_log_line,
    get_job_store,
    mark_failed,
    mark_succeeded,
)

__all__ = [
    "accept",
    "assign_attribute_ids",
    "execute",
    "rollback_status",
]


def accept(
    *,
    entity_id: str,
    version_id: str,
    actor_user_id: str,
    actor_token_id: str | None,
    preserve_rows: bool = False,
) -> tuple[JobRecord, bool]:
    """Validate, freeze dictionary bindings, mark publishing, and enqueue."""
    from backend.entity import jobs as entity_jobs

    entity = require_entity(entity_id)
    version = _prepare(entity_id, version_id)
    inflight = entity_jobs.find_inflight_entity_table_job(version.id)
    if inflight is not None:
        if bool(inflight.input.get("preserve_rows")) != preserve_rows:
            raise EntityPublishing()
        return inflight, False
    if version.publish_status == PUBLISHING:
        prior_id = version.latest_reconcile_job_id
        prior = get_job_store().get(prior_id) if prior_id else None
        if prior is None:
            raise EntityPublishing("The original publication inputs are unavailable")
        if bool(prior.input.get("preserve_rows")) != preserve_rows:
            raise EntityPublishing("Retry the original publication with its original copy mode")
        payload = prior.input
    else:
        if preserve_rows:
            require_preserve_rows(entity, version, effective=live_change_log(entity.id))
        payload = {
            "entity_version_id": version.id,
            **({"preserve_rows": True} if preserve_rows else {}),
            "dictionary_bindings": freeze_publish_bindings(version.attributes),
            "reference_bindings": freeze_reference_bindings(
                get_entity_store(),
                version.attributes,
                entity_id=entity.id,
            ),
        }
    job = create_queued_job(
        kind=KIND_RECONCILE,
        input=payload,
        created_by=actor_user_id,
        summary=f"entity_reconcile · {entity.table_name}",
        trigger_kind="user",
        trigger_ref=actor_user_id,
        log_body=format_job_log_line(level="info", message="queued entity table publish"),
    )
    get_entity_store().save_version(
        replace(
            version,
            publish_status=PUBLISHED if version.publish_status == PUBLISHED else PUBLISHING,
            latest_reconcile_job_id=job.id,
            updated_at=utc_now(),
        )
    )
    entity_jobs.dispatch_entity_job(job)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.publish_enqueue",
        result="success",
        detail={"job_id": job.id, "version_id": version.id},
    )
    return job, True


def execute(job_id: str, job_input: dict[str, Any]) -> dict[str, str]:
    """Create the table, swap the stem view, then store published. Or roll back."""
    version_id = job_input.get("entity_version_id")
    version = get_entity_store().get_version(version_id)
    if version is None:
        return _fail(job_id, "ENTITY_VERSION_NOT_FOUND", "Entity Version not found")
    entity = get_entity_store().get_entity(version.entity_id)
    if entity is None:
        return _fail(job_id, "ENTITY_NOT_FOUND", "Business Entity not found")
    if version.latest_reconcile_job_id != job_id:
        return _fail(job_id, "ENTITY_VERSION_SUPERSEDED", "Inactive publication")
    if version.publish_status == PUBLISHED and version.change_log_policy == "pending":
        if latest_published_of(get_entity_store().list_all_versions(entity.id)) != version:
            return _fail(job_id, "ENTITY_VERSION_SUPERSEDED", "Policy target is no longer the head")
        return _finish_change_log_policy(job_id, entity, version)
    if version.publish_status != PUBLISHING:
        return _fail(job_id, "ENTITY_VERSION_SUPERSEDED", "Inactive publication")
    bindings = frozen_bindings_cover(
        version.attributes, job_input.get("dictionary_bindings")
    )
    reference_bindings = frozen_reference_bindings_cover(
        version.attributes, job_input.get("reference_bindings")
    )
    if bindings is None or reference_bindings is None:
        rollback_status(version.id, job_id)
        return _fail(
            job_id,
            "JOB_INPUT_INVALID",
            "publish bindings do not cover the version's dictionary and reference attributes",
        )
    schema = ENTITY_DATA_SCHEMA
    stem = entity.table_name
    physical, comment = compose_physical_table_name(stem, version.version, version.id)
    versions = get_entity_store().list_all_versions(entity.id)
    previous = latest_published_of(versions)
    expected_target = physical_table_name(previous, stem) if previous else None
    resuming = version.change_log_policy == "pending"
    attributes = version.attributes if resuming else assign_attribute_ids(version.attributes, previous)
    preserve_rows = job_input.get("preserve_rows") is True
    try:
        definition, snapshots = bind_publish(attributes, bindings)
        definition, reference_snapshots = bind_reference_publish(
            get_entity_store(),
            definition,
            reference_bindings,
            entity_id=entity.id,
        )
    except EntityAttributeInvalid as exc:
        rollback_status(version.id, job_id)
        return _fail(job_id, exc.code, exc.message)
    access_store = get_access_store()
    previous_bindings = access_store.bindings(entity.id)
    previous_progress = access_store.view_progress([entity.id])[entity.id]
    planned = replace(
        version,
        attributes=definition,
        dictionary_snapshots=snapshots,
        reference_snapshots=reference_snapshots,
    )
    head = make_head(
        entity_id=entity.id,
        table_name=entity.table_name,
        version_id=version.id,
        version=planned,
        attributes=tuple(definition),
        physical=physical,
    )
    activated = False
    persisted = False
    prior_profile = access_store.profile_by_key(entity.id, ALL_CLEAR_KEY)
    try:
        if preserve_rows and not resuming:
            source = require_preserve_rows(entity, version, effective=live_change_log(entity.id))
            if previous is None or source.id != previous.id:
                raise EntityVersionSuperseded()
        if not resuming and change_log_on_entity_database():
            # Freeze IDs before the cross-database commit so a retry compiles the
            # same profiles even if the process exits immediately after DDL.
            version = replace(version, attributes=attributes, change_log_policy="pending")
            get_entity_store().save_version(version)
        ensure_system_grant(entity.id, definition)
        candidate: GrantRecord | None = None
        publisher: str | None = None
        if previous is None:
            job = get_job_store().get(job_id)
            raw_publisher = job.created_by if job is not None else None
            if isinstance(raw_publisher, str) and raw_publisher:
                publisher = raw_publisher
                candidate = candidate_publisher_grant(entity.id, publisher, definition)
        base_revision = access_store.revision(entity.id)
        policy_revision = base_revision + (1 if candidate is not None else 0)
        compiled = compile_policy(
            load_policy(
                head,
                policy_revision,
                extra_grants=[candidate] if candidate is not None else None,
            )
        )
        view_names = [item.view_name for item in compiled.bindings]
        view_statements = profile_view_statements(
            compiled,
            [item.view_name for item in previous_bindings],
            source_sql=head.source_sql or None,
        )
        port = get_entity_table_port()
        append_job_log(
            job_id,
            level="info",
            message=f"creating {schema}.{physical}",
        )
        with port.ddl_transaction() as conn:
            if conn is not None:
                acquire_publish_fence(conn, entity.id)
                _require_owner(version.id, job_id)
            recovered = conn is not None and view_base_table(conn, schema, stem) == physical
            if recovered and not resuming:
                raise EntityTableNameConflict(physical)
            if not recovered:
                if preserve_rows and resuming:
                    effective = entity_change_log.read_effective(conn, entity.id)
                    require_preserve_rows(
                        entity, version,
                        effective=(effective.recording, effective.retention_days)
                        if effective else (False, None),
                    )
                port.create_physical_table(schema, physical, definition, comment=comment)
                if preserve_rows:
                    if expected_target is None:
                        raise EntityVersionSuperseded()
                    port.copy_rows(schema, expected_target, physical, [a.name for a in definition])
                port.analyze_table(schema, physical)
                if conn is not None:
                    _apply_change_log_policy(conn, entity, version, physical)
                port.swap_stem_view(
                    schema,
                    stem,
                    physical=physical,
                    expected_target=expected_target,
                )
            port.execute_ddl(view_statements)
            if conn is not None:
                _verify_activation(conn, entity, version, physical)
                _require_owner(version.id, job_id)
        activated = True
        materialized = [
            {**attribute_to_dict(attr), "attribute_id": attr.attribute_id}
            for attr in definition
        ]
        unique_added = sum(1 for attr in definition if attr.unique)
        indexes_added = sum(1 for attr in definition if attr_wants_index(attr))
        result = {
            "schema": "entity_reconcile.v1",
            "entity_version_id": version_id,
            "table_name": physical,
            "action": "created",
            **({"preserve_rows": True} if preserve_rows else {}),
            "columns_added": len(definition),
            "nullability_relaxed": 0,
            "types_widened": 0,
            "unique_added": unique_added,
            "unique_dropped": 0,
            "indexes_added": indexes_added,
            "indexes_dropped": 0,
        }
        _complete_publication(
            job_id=job_id,
            entity=entity,
            version=version,
            attributes=attributes,
            head=head,
            compiled=compiled,
            policy_revision=policy_revision,
            base_revision=base_revision,
            candidate=candidate,
            publisher=publisher,
            materialized=materialized,
            snapshots=snapshots,
            reference_snapshots=reference_snapshots,
            result=result,
        )
        persisted = True
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, EntityTableNameConflict):
            code = "ENTITY_TABLE_NAME_CONFLICT"
            summary = f"{exc.table} already exists in {schema}"
        else:
            code = "JOB_EXECUTION_FAILED"
            summary = str(exc)
        if activated and version.change_log_policy == "pending":
            # The database committed. Keep writes blocked until metadata catches up.
            return _fail(job_id, code, f"Retry publication to reconcile activation: {summary}")
        if activated:
            undo_error = _undo_entity_changes(
                job_id,
                schema=schema,
                stem=stem,
                physical=physical,
                expected_target=expected_target,
                view_scripts=[(item.view_name, item.sql) for item in previous_bindings],
                view_names=[item.view_name for item in previous_bindings] + view_names,
            )
            if persisted:
                with access_store.transaction(entity.id):
                    progress = access_store.view_progress([entity.id])[entity.id]
                    access_store.replace_bindings(entity.id, previous_bindings)
                    access_store.set_views_revision(entity.id, previous_progress.views_revision)
                    access_store.set_generations(entity.id, progress.requested, previous_progress.applied)
            if undo_error is not None:
                summary = f"{summary}; restore view failed: {undo_error}"
        if not rollback_status(version.id, job_id, prior_profile=prior_profile):
            summary = f"Retry publication to reconcile activation: {summary}"
        return _fail(job_id, code, summary)
    drop_entity_projection(entity.id)
    try:
        from backend.entity.monitoring.volume import seed_initial_volume_snapshot

        seed_initial_volume_snapshot(entity.id)
    except Exception:  # noqa: BLE001
        logger.warning(
            "initial volume snapshot seed failed entity_id=%s",
            entity.id,
            exc_info=True,
        )
    append_job_log(job_id, level="info", message="publish created")
    return {"status": "succeeded"}


def _complete_publication(
    *,
    job_id: str,
    entity: BusinessEntityRecord,
    version: EntityVersionRecord,
    attributes: list[AttributeRecord],
    head: Any,
    compiled: Any,
    policy_revision: int,
    base_revision: int,
    candidate: GrantRecord | None,
    publisher: str | None,
    materialized: list[dict[str, Any]],
    snapshots: dict[str, Any],
    reference_snapshots: dict[str, Any],
    result: dict[str, Any],
) -> None:
    """Commit grant, bindings, published status, and Job success together."""
    access_store = get_access_store()
    entity_store = get_entity_store()
    memory_snap = None
    if get_settings().store_backend == "memory":
        job_store = get_job_store()
        audit_store = get_audit_store()
        memory_snap = {
            "entities": deepcopy(getattr(entity_store, "_entities")),
            "versions": deepcopy(getattr(entity_store, "_versions")),
            "jobs": deepcopy(getattr(job_store, "_by_id"))
            if isinstance(job_store, MemoryJobStore)
            else None,
            "audit": deepcopy(getattr(audit_store, "_by_id"))
            if isinstance(audit_store, MemoryAuditStore)
            else None,
        }
    try:
        with access_store.transaction(entity.id) as session:
            fresh = entity_store.get_version(version.id)
            job = get_job_store().get(job_id)
            if (
                fresh is None
                or fresh.publish_status != PUBLISHING
                or fresh.latest_reconcile_job_id != job_id
            ):
                raise EntityVersionSuperseded()
            if job is None or job.status != "running":
                raise RuntimeError("publication job is no longer running")
            if access_store.revision(entity.id) != base_revision:
                raise RuntimeError("policy revision changed during publication")
            if candidate is not None:
                access_store.insert_grant(candidate)
                access_store.set_revision(entity.id, policy_revision)
                persist_audit_event(
                    actor_user_id=publisher,
                    actor_token_id=None,
                    resource_type="entity_access_grant",
                    resource_id=candidate.id,
                    action="create",
                    result="success",
                    detail={
                        "entity_id": entity.id,
                        "policy_revision": policy_revision,
                        "creator_grant": True,
                        "first_publish": True,
                    },
                    session=session,
                )
            persist_ready(head, compiled, policy_revision)
            if entity.title_attribute is not None and not any(
                attr.name == entity.title_attribute and attr.type in TITLE_ATTRIBUTE_TYPES
                for attr in attributes
            ):
                entity_store.set_title_attribute(
                    entity.id,
                    title_attribute=None,
                    now=utc_now(),
                    session=session,
                )
            entity_store.save_version(
                replace(
                    version,
                    attributes=attributes,
                    publish_status=PUBLISHED,
                    materialized_attributes=materialized,
                    dictionary_snapshots=snapshots,
                    reference_snapshots=reference_snapshots,
                    latest_reconcile_job_id=job_id,
                    change_log_policy=(
                        "applied" if change_log_on_entity_database() else None
                    ),
                    updated_at=utc_now(),
                ),
                session=session,
            )
            succeeded = mark_succeeded(job_id, result=result, session=session)
            if succeeded is None or succeeded.status != "succeeded":
                raise RuntimeError("publication job is no longer running")
    except Exception:
        if memory_snap is not None:
            entity_store._entities = memory_snap["entities"]  # type: ignore[attr-defined]
            entity_store._versions = memory_snap["versions"]  # type: ignore[attr-defined]
            job_store = get_job_store()
            if memory_snap["jobs"] is not None and isinstance(job_store, MemoryJobStore):
                job_store._by_id = memory_snap["jobs"]
            audit_store = get_audit_store()
            if memory_snap["audit"] is not None and isinstance(
                audit_store, MemoryAuditStore
            ):
                audit_store._by_id = memory_snap["audit"]
        raise


def assign_attribute_ids(
    attributes: list[AttributeRecord],
    previous: EntityVersionRecord | None,
) -> list[AttributeRecord]:
    """Carry each id from the same-named attribute of the latest published version.

    Any other name, including a rename, is a new attribute with a new id.
    """
    carried = {
        attr.name: attr.attribute_id
        for attr in (previous.attributes if previous is not None else [])
        if attr.attribute_id is not None
    }
    return [
        replace(attr, attribute_id=carried.get(attr.name) or new_attribute_id())
        for attr in attributes
    ]


def _finish_change_log_policy(
    job_id: str,
    entity: BusinessEntityRecord,
    version: EntityVersionRecord,
) -> dict[str, str]:
    """Run an unfinished policy. The head and published status stay as they are."""
    try:
        physical = physical_table_name(version, entity.table_name)
        with get_entity_engine().begin() as conn:
            acquire_publish_fence(conn, entity.id)
            if not physical or view_base_table(conn, ENTITY_DATA_SCHEMA, entity.table_name) != physical:
                raise RuntimeError("Policy target is not the serving table")
            _apply_change_log_policy(conn, entity, version, physical)
            _verify_activation(conn, entity, version, physical)
        _store_policy_applied(version.id)
    except Exception as exc:  # noqa: BLE001
        return _fail(job_id, "JOB_EXECUTION_FAILED", str(exc))
    result = {
        "schema": "entity_reconcile.v1",
        "entity_version_id": version.id,
        "table_name": physical,
        "action": "change_log_policy",
    }
    append_job_log(job_id, level="info", message="change log policy applied")
    mark_succeeded(job_id, result=result)
    return {"status": "succeeded"}


def _store_policy_applied(version_id: str) -> None:
    fresh = get_entity_store().get_version(version_id)
    if fresh is None:
        raise RuntimeError("Entity Version not found")
    get_entity_store().save_version(
        replace(fresh, change_log_policy="applied", updated_at=utc_now())
    )


def _require_owner(version_id: str, job_id: str) -> None:
    stored = get_entity_store().get_version(version_id)
    job = get_job_store().get(job_id)
    if (
        stored is None or stored.publish_status != PUBLISHING
        or stored.latest_reconcile_job_id != job_id or not job or job.status in TERMINAL
    ):
        raise EntityVersionSuperseded()


def _activation_uncertain(entity: BusinessEntityRecord, physical: str) -> bool:
    try:
        with get_entity_engine().begin() as conn:
            acquire_publish_fence(conn, entity.id)
            return view_base_table(conn, ENTITY_DATA_SCHEMA, entity.table_name) == physical
    except Exception:
        logger.exception("Could not confirm activation for %s", entity.id)
        return True


def _verify_activation(
    conn: Connection, entity: BusinessEntityRecord, version: EntityVersionRecord, physical: str
) -> None:
    effective = entity_change_log.read_effective(conn, entity.id)
    if (
        view_base_table(conn, ENTITY_DATA_SCHEMA, entity.table_name) != physical
        or effective is None
        or effective.applied_version_id != version.id
        or effective.recording != version.change_log_enabled
        or effective.retention_days != version.change_log_retention_days
    ):
        raise RuntimeError("Entity serving view and Change Log policy do not match")
    triggers = conn.execute(
        text(
            "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname=:schema AND c.relname=:table AND NOT t.tgisinternal "
            "AND t.tgenabled IN ('O','A') AND t.tgfoid = "
            "'entity_change_log.append_change()'::regprocedure"
        ),
        {"schema": ENTITY_DATA_SCHEMA, "table": physical},
    ).scalars()
    required = {"change_log_insert", "change_log_update", "change_log_delete"}
    if set(triggers) != (required if effective.recording else set()):
        raise RuntimeError("Incomplete Change Log triggers on serving table")


def _apply_change_log_policy(
    conn: Connection, entity: BusinessEntityRecord, version: EntityVersionRecord, physical: str
) -> None:
    """Reconcile existing tables and policy in the activation transaction."""
    candidates = {physical}
    for item in get_entity_store().list_all_versions(entity.id):
        name = physical_table_name(item, entity.table_name)
        if name is not None:
            candidates.add(name)
    relations = conn.execute(
        text(
            "SELECT c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :schema AND c.relname = ANY(:names)"
        ),
        {"schema": ENTITY_DATA_SCHEMA, "names": sorted(candidates)},
    ).all()
    tables = {name for name, kind in relations if kind == "r"}
    if physical not in tables or len(tables) != len(relations):
        raise RuntimeError("Expected physical Entity Table missing or invalid")
    if missing := candidates - tables:
        logger.warning("Missing historical Entity Tables for %s: %s", entity.id, sorted(missing))
    draft_on = bool(version.change_log_enabled)
    draft_days = version.change_log_retention_days
    effective = entity_change_log.read_effective(conn, entity.id)
    effect = change_log_publish_effect(
        effective_recording=effective.recording if effective else False,
        effective_retention_days=effective.retention_days if effective else None,
        draft_recording=draft_on,
        draft_retention_days=draft_days,
    )
    if draft_on:
        install_triggers(conn, entity.id, sorted(tables))
    else:
        remove_triggers(conn, entity.id, sorted(tables))
        delete_entries(conn, entity.id)
    if effect == "delete_expired" and draft_days is not None:
        delete_entries_before(conn, entity.id, utc_now() - timedelta(days=draft_days))
    entity_change_log.write_effective(
        conn,
        ChangeLogEffective(
            entity_id=entity.id,
            recording=draft_on,
            retention_days=draft_days,
            applied_version_id=version.id,
        ),
    )


def _prepare(entity_id: str, version_id: str) -> EntityVersionRecord:
    """Validate publish and return the current unpublished version.

    A published version whose change-log policy is still pending is retried
    as itself, even when a later draft is already current.
    """
    entity = require_entity(entity_id)
    version = require_version(entity_id, version_id)
    if version.publish_status == PUBLISHED and version.change_log_policy == "pending":
        _assert_not_deprecated(entity)
        if latest_published_of(get_entity_store().list_all_versions(entity.id)) != version:
            raise EntityVersionSuperseded()
        return version
    versions = get_entity_store().list_all_versions(entity_id)
    current = current_version_of(versions)
    if current is None or current.id != version.id:
        raise EntityVersionSuperseded()
    _assert_not_deprecated(entity)
    if current.publish_status == PUBLISHING:
        return current
    if current.publish_status != UNPUBLISHED:
        raise EntityNotUnpublished()
    if not current.attributes:
        raise EntityPublishEmpty()
    accepted = latest_published_of(versions)
    if accepted is None or not _shape_unchanged(
        accepted.attributes, current.attributes, versions=versions
    ):
        _require_writable_shape(
            current.attributes, entity_id=entity.id, previous=current.attributes
        )
    require_attribute_dictionaries(current.attributes, previous=current.attributes)
    if accepted is not None:
        require_business_key_stable(
            get_entity_store(),
            entity.id,
            accepted.attributes,
            current.attributes,
        )
    return current


def _shape_unchanged(
    before: list[AttributeRecord],
    after: list[AttributeRecord],
    *,
    versions: list[EntityVersionRecord],
) -> bool:
    return (
        classify_shapes(before, after, versions=versions).change_class == "unchanged"
    )


def rollback_status(
    version_id: str, job_id: str, *, prior_profile: ProfileRecord | None = None
) -> bool:
    """Only the owning attempt can restore metadata after a confirmed rollback."""
    fresh = get_entity_store().get_version(version_id)
    if fresh is None or fresh.publish_status != PUBLISHING or fresh.latest_reconcile_job_id != job_id:
        return False
    if fresh.change_log_policy == "pending":
        entity = require_entity(fresh.entity_id)
        physical, _ = compose_physical_table_name(entity.table_name, fresh.version, fresh.id)
        if _activation_uncertain(entity, physical):
            return False
    if prior_profile is not None:
        get_access_store().update_profile(prior_profile)
    get_entity_store().save_version(
        replace(
            fresh,
            publish_status=UNPUBLISHED,
            change_log_policy=None,
            materialized_attributes=[],
            dictionary_snapshots={},
            reference_snapshots={},
            updated_at=utc_now(),
        )
    )
    return True


def _undo_entity_changes(
    job_id: str,
    *,
    schema: str,
    stem: str,
    physical: str,
    expected_target: str | None,
    view_scripts: list[tuple[str, str]],
    view_names: list[str],
) -> Exception | None:
    try:
        _restore_stem_view(
            schema=schema,
            stem=stem,
            physical=physical,
            expected_target=expected_target,
        )
        _revert_physical_table(job_id, schema, physical)
        restore_profile_views(view_scripts, view_names)
    except Exception as exc:  # noqa: BLE001
        return exc
    return None


def _restore_stem_view(
    *,
    schema: str,
    stem: str,
    physical: str,
    expected_target: str | None,
) -> None:
    port = get_entity_table_port()
    if expected_target is None:
        port.drop_stem_view(schema, stem)
    else:
        port.swap_stem_view(
            schema,
            stem,
            physical=expected_target,
            expected_target=physical,
        )


def _revert_physical_table(job_id: str, schema: str, table: str) -> None:
    try:
        get_entity_table_port().revert_physical_table(schema, table)
    except EntityTableHasRows as exc:
        append_job_log(
            job_id,
            level="warn",
            message=f"{exc.table} has rows and was left in place",
        )
        return
    except Exception as exc:  # noqa: BLE001
        append_job_log(
            job_id,
            level="error",
            message=f"revert failed: {exc}",
        )
        return


def _fail(job_id: str, error_code: str, error_summary: str) -> dict[str, str]:
    current = get_job_store().get(job_id)
    if current is not None and current.status in TERMINAL:
        return {"status": current.status}
    append_job_log(
        job_id,
        level="error",
        message=f"failed: {error_code} — {error_summary}",
    )
    mark_failed(job_id, error_code=error_code, error_summary=error_summary)
    return {"status": "failed", "error_code": error_code}
