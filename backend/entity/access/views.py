"""Drop and create every profile view for one Entity in one entity-database transaction.

Shape changes use DROP + CREATE. CREATE OR REPLACE cannot change a view's columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.entity.access.alignment import covers
from backend.entity.access.compiler import (
    Binding,
    CompiledPolicy,
    compile_decisions,
    compile_policy,
    script_source_table,
    script_statements,
)
from backend.entity.access.jobs import request_view_job, view_transaction
from backend.entity.access.plan import Head, load_head, load_policy
from backend.entity.access.records import BindingRecord
from backend.entity.access.store import get_access_store
from backend.entity.ddl import (
    ENTITY_ACCESS_SCHEMA,
    ENTITY_EXPOSURE_SCHEMA,
    ident,
    qualified_table,
)
from backend.entity.table_port import get_entity_table_port
from backend.jobs.store import JobRecord, get_job_store, mark_succeeded

__all__ = [
    "READY",
    "build_views",
    "clear_profile_bindings",
    "finish_view_job",
    "persist_ready",
    "profile_view_statements",
    "restore_profile_views",
]

READY = "ready"


def _drop_view_pair(name: str, source_sql: str | None) -> list[str]:
    statements = [
        f"DROP VIEW IF EXISTS {qualified_table(ENTITY_EXPOSURE_SCHEMA, name + '__gate')}",
        f"DROP VIEW IF EXISTS {qualified_table(ENTITY_EXPOSURE_SCHEMA, name)}",
        f"DROP VIEW IF EXISTS {qualified_table(ENTITY_ACCESS_SCHEMA, name)}",
    ]
    if source_sql:
        statements.append(f"DROP POLICY IF EXISTS {ident(name)} ON {source_sql}")
    return statements


def _source_sql(compiled: CompiledPolicy) -> str | None:
    for binding in compiled.bindings:
        found = script_source_table(binding.sql)
        if found:
            return found
    return None


def profile_view_statements(
    compiled: CompiledPolicy,
    previous_names: list[str],
    *,
    source_sql: str | None = None,
) -> list[str]:
    """DROP every previous and new view, then CREATE, set owner, and grant."""
    creates: list[str] = []
    names: list[str] = []
    for binding in compiled.bindings:
        names.append(binding.view_name)
        creates.extend(script_statements(binding.view_name, binding.sql))
    table = source_sql or _source_sql(compiled)
    drop_names = list(dict.fromkeys([*previous_names, *names]))
    drops = [stmt for name in drop_names for stmt in _drop_view_pair(name, table)]
    return [*drops, *creates]


def clear_profile_bindings(entity_id: str) -> None:
    """Record that this Entity's profile views are gone.

    The entity-database drop already removed the views. This updates the
    binding catalog so it matches that database.
    """
    store = get_access_store()
    with store.transaction(entity_id):
        progress = store.view_progress([entity_id])[entity_id]
        store.replace_bindings(entity_id, [])
        store.set_views_revision(entity_id, progress.revision)
        store.set_generations(entity_id, progress.requested, progress.requested)


@dataclass(frozen=True)
class ViewBuild:
    head: Head
    generation: int
    compiled: CompiledPolicy | None
    result: dict[str, Any]


def build_views(entity_id: str) -> ViewBuild:
    """No metadata transaction spans the entity-database DDL."""
    store = get_access_store()
    head = load_head(entity_id)
    progress = store.view_progress([entity_id])[entity_id]
    revision = progress.revision
    previous = store.bindings(entity_id)
    compiled = None
    if head.physical is not None and head.version_id is not None:
        compiled = compile_policy(load_policy(head, revision))
        statements = profile_view_statements(
            compiled,
            [item.view_name for item in previous],
            source_sql=head.source_sql or None,
        )
        get_entity_table_port().execute_ddl(statements)
    result = _result(
        revision,
        created=len(compiled.bindings) if compiled else 0,
        dropped=len({item.view_name for item in previous}),
        compiled=compiled,
    )
    return ViewBuild(head, progress.requested, compiled, result)


def finish_view_job(job_id: str, build: ViewBuild) -> JobRecord | None:
    """Close the request or create its successor in the same metadata commit."""
    head = build.head
    eid = head.entity_id
    revision = build.result["policy_revision"]
    store = get_access_store()
    with view_transaction(eid) as session:
        job = get_job_store().get(job_id, session=session, for_update=True)
        if job is None or job.status != "running":
            raise RuntimeError("view job is no longer running")
        progress = store.view_progress([eid])[eid]
        persist_ready(head, build.compiled, revision, build.generation)
        # Membership can change without advancing the policy revision. Re-evaluate
        # against the emitted combinations, which now have priority under the cap.
        current = progress.revision == revision
        if current and build.compiled is not None:
            required = compile_decisions(load_policy(head, revision))
            bindings = store.bindings(eid)
            if not covers(head, revision, build.compiled, bindings):
                raise RuntimeError(
                    "generated views failed the compiler compatibility check"
                )
            current = covers(head, revision, required, bindings)
        done = mark_succeeded(job_id, result=build.result, session=session)
        if done is None or done.status != "succeeded":
            raise RuntimeError("view job lost its claim")
        if current:
            store.set_generations(eid, progress.requested, progress.requested)
            return None
        return request_view_job(
            eid,
            session=session,
            policy_revision=progress.revision,
            trigger_kind="system",
            trigger_ref=None,
            created_by=None,
            label=head.table_name,
        )


def persist_ready(
    head: Head,
    compiled: CompiledPolicy | None,
    revision: int,
    generation: int | None = None,
) -> int:
    """Store bindings and their applied revision and generation atomically."""
    eid = head.entity_id
    records = (
        [_ready_record(head, item, revision) for item in compiled.bindings]
        if head.version_id is not None and compiled is not None
        else []
    )
    store = get_access_store()
    with store.transaction(eid):
        progress = store.view_progress([eid])[eid]
        store.replace_bindings(eid, records)
        store.set_views_revision(eid, revision)
        applied = progress.requested if generation is None else generation
        store.set_generations(eid, progress.requested, applied)
    return len(records)


def restore_profile_views(
    scripts: list[tuple[str, str]], drop_names: list[str]
) -> None:
    """Put the previous ``(view_name, create script)`` pairs back after a publish failure."""
    source = next(
        (
            found
            for _name, script in scripts
            if (found := script_source_table(script)) is not None
        ),
        None,
    )
    drops = [
        stmt
        for name in dict.fromkeys(drop_names)
        for stmt in _drop_view_pair(name, source)
    ]
    creates: list[str] = []
    for view_name, script in scripts:
        creates.extend(script_statements(view_name, script))
    statements = [*drops, *creates]
    if statements:
        get_entity_table_port().execute_ddl(statements)


def _ready_record(head: Head, binding: Binding, revision: int) -> BindingRecord:
    return BindingRecord(
        entity_id=head.entity_id,
        head_version_id=head.version_id or "",
        policy_revision=revision,
        combo_key=binding.combo_key,
        shape_key=binding.shape_key,
        action=binding.action,
        view_name=binding.view_name,
        columns=list(binding.columns),
        ddl_sha256=binding.ddl_sha256,
        status=READY,
        sql=binding.sql,
    )


def _result(
    revision: int,
    *,
    created: int,
    dropped: int,
    compiled: CompiledPolicy | None,
) -> dict[str, Any]:
    return {
        "schema": "entity_access_views.v1",
        "policy_revision": revision,
        "views_created": created,
        "views_dropped": dropped,
        "combinations": 0 if compiled is None else compiled.combinations,
        "subjects_over_limit": 0 if compiled is None else compiled.subjects_over_limit,
    }
