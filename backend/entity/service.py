"""Business Entity definition, save, and deprecate orchestration."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, TypeVar

from backend.admin.audit import persist_audit_event
from backend.core.time import utc_now
from backend.entity.change_log import (
    ChangeLogTable,
    read_effective,
)
from backend.entity.classify import Classification, classify_shapes
from backend.entity.dictionary_binding import require_attribute_dictionaries
from backend.entity.entity_db import get_entity_engine
from backend.entity.errors import (
    EntityAlreadyDeprecated,
    EntityAlreadyPublished,
    EntityAttributeInvalid,
    EntityDeprecated,
    EntityNeverPublished,
    EntityNotFound,
    EntityNotPublished,
    EntityNotUnpublished,
    EntityPublishing,
    EntityReferenced,
    EntityRequestInvalid,
    EntityTableInService,
    EntityVersionIdConflict,
    EntityVersionNotFound,
    EntityVersionSuperseded,
)
from backend.entity.ids import new_entity_id, new_version_id
from backend.entity import jobs as entity_jobs
from backend.entity.kinds import KIND_DROP
from backend.admin.errors import AuthForbidden
from backend.admin.user_store import UserRecord, get_user_store
from backend.entity.management.authorization import (
    can_create_entity,
    request_permissions,
    require_definition_management,
    resolve_management_capabilities,
    resolve_management_capabilities_batch,
    sees_every_definition,
)
from backend.entity.management.service import (
    delete_for_entity,
    ensure_creator_membership,
)
from backend.entity.access.membership import (
    definition_read_names,
    person_of,
    readable_entity_ids,
)
from backend.entity.access.scope import ReadScope
from backend.entity.inbound import inbound_references_for
from backend.entity.reference_binding import (
    business_key_attr,
    require_business_key_stable,
)
from backend.entity.channel_links import (
    EntityChannelLinkSummary,
    guard_entity_disposal,
    read_channel_links,
)
from backend.entity.ddl import ENTITY_DATA_SCHEMA, qualified_table
from backend.entity.state import derive_entity_state
from backend.entity.lifecycle import (
    PUBLISHED,
    UNPUBLISHED,
    EntityListStatus,
    any_publishing,
    current_version_of,
    entity_list_status,
    ever_published,
    is_deprecated,
    latest_published_of,
    status_filter_selection,
)
from backend.entity.present import entity_out, version_out
from backend.entity.projection import drop_entity_projection
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.entity.store import get_entity_store
from backend.domains.api import (
    DomainRef,
    expand_domain_ids,
    read_domain_refs_batch,
    require_domain_exists,
)
from backend.entity.table_port import RecordingEntityTablePort, get_entity_table_port
from backend.tags.api import (
    KIND_ENTITY,
    BulkAssignment,
    SubjectTags,
    bulk_add_tags,
    bulk_remove_tags,
    clear_assignment,
    list_assigned_subject_ids,
    list_subject_ids,
    read_assignments_batch,
    replace_assignment,
)
from backend.entity.table_name import (
    compose_physical_table_name,
    occupies_live_table,
    physical_table_name,
    published_attributes,
    table_present,
)
from backend.entity.validate import (
    TITLE_ATTRIBUTE_TYPES,
    bind_reference_self,
    require_reference_targets,
    require_table_name,
    validate_shape,
    validate_title_attribute,
)
from backend.jobs.store import (
    JobRecord,
    create_queued_job,
    format_job_log_line,
    get_job_store,
)

__all__ = [
    "alignment_state",
    "bulk_set_entity_domain",
    "classify_entity",
    "create_entity",
    "EnqueueResult",
    "delete_entity",
    "deprecate_entity",
    "enqueue_drop",
    "entity_facets",
    "get_entity",
    "get_version",
    "list_entities",
    "list_versions",
    "open_version",
    "patch_entity",
    "patch_version",
    "add_entity_tags",
    "remove_entity_tags",
    "replace_entity_tags",
    "require_entity",
    "require_version",
    "set_entity_domain",
    "set_entity_title_attribute",
]

_VERSION_ID_ATTEMPTS = 5
_T = TypeVar("_T")


def _with_fresh_version_id(insert: Callable[[str], _T]) -> _T:
    for _attempt in range(_VERSION_ID_ATTEMPTS - 1):
        try:
            return insert(new_version_id())
        except EntityVersionIdConflict:
            pass
    return insert(new_version_id())


def require_entity(entity_id: str) -> BusinessEntityRecord:
    record = get_entity_store().get_entity(entity_id)
    if record is None:
        raise EntityNotFound()
    return record


def require_version(entity_id: str, version_id: str) -> EntityVersionRecord:
    require_entity(entity_id)
    version = get_entity_store().get_version(version_id)
    if version is None or version.entity_id != entity_id:
        raise EntityVersionNotFound()
    return version


def _reconcile_statuses(versions: Sequence[EntityVersionRecord]) -> dict[str, str]:
    store = get_job_store()
    statuses: dict[str, str] = {}
    for version in versions:
        job_id = version.latest_reconcile_job_id
        if not job_id or job_id in statuses:
            continue
        job = store.get(job_id)
        if job is not None:
            statuses[job_id] = job.status
    return statuses


def alignment_state(
    version: EntityVersionRecord, *, entity: BusinessEntityRecord | None = None
) -> dict[str, Any]:
    owner = entity or get_entity_store().get_entity(version.entity_id)
    if owner is None:
        raise EntityNotFound()
    loaded = get_entity_store().list_all_versions(owner.id)
    row = derive_entity_state(
        owner, loaded, reconcile_jobs=_reconcile_statuses(loaded)
    ).alignments[version.id]
    return row.as_http()


@dataclass(frozen=True, slots=True)
class EnqueueResult:
    job: JobRecord | None
    version: dict[str, Any] | None
    minted: bool


def enqueue_drop(
    *,
    entity_id: str,
    version_id: str,
    actor_user_id: str,
    actor_token_id: str | None,
) -> EnqueueResult:
    entity = require_entity(entity_id)
    version = require_version(entity_id, version_id)
    versions = get_entity_store().list_all_versions(entity_id)
    latest = latest_published_of(versions)
    if occupies_live_table(version, latest) and not is_deprecated(entity):
        raise EntityTableInService()
    guard_entity_disposal(entity, versions, mode="drop", version_id=version.id)
    physical = physical_table_name(version, entity.table_name)
    presented = version_out(
        version,
        entity=entity,
        include_attributes=True,
        physical_table=physical,
        alignment=alignment_state(version),
    )
    if not table_present(version):
        return EnqueueResult(job=None, version=presented, minted=False)
    inflight = entity_jobs.find_inflight_entity_table_job(version.id)
    if inflight is not None:
        return EnqueueResult(job=inflight, version=None, minted=False)
    job = create_queued_job(
        kind=KIND_DROP,
        input={"entity_version_id": version.id},
        created_by=actor_user_id,
        summary=f"entity_table_drop · {physical or entity.table_name}",
        trigger_kind="user",
        trigger_ref=actor_user_id,
        log_body=format_job_log_line(level="info", message="queued entity table drop"),
    )
    entity_jobs.dispatch_entity_job(job)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.drop_table_enqueue",
        result="success",
        detail={"job_id": job.id, "version_id": version.id},
    )
    return EnqueueResult(job=job, version=None, minted=True)


def _project_entity(
    entity: BusinessEntityRecord,
    current: EntityVersionRecord | None,
    *,
    include_inbound: bool,
    user: UserRecord | None = None,
    see_physical: bool | None = None,
    visible_names: set[str] | None = None,
    assignment: SubjectTags | None = None,
    domain_ref: DomainRef | None = None,
    domain_loaded: bool = False,
    channel_links: EntityChannelLinkSummary | None = None,
) -> dict[str, Any]:
    if channel_links is None:
        channel_links = read_channel_links([entity.id], user=user).get(
            entity.id, EntityChannelLinkSummary()
        )
    if see_physical is None:
        _visible, see_physical, visible_names = _definition(user, entity.id)
    physical = None
    alignment = None
    if current is not None:
        if see_physical:
            physical = physical_table_name(current, entity.table_name)
        alignment = alignment_state(current, entity=entity)
    inbound = None
    if include_inbound:
        inbound = _visible_inbound(entity.id, user)
    payload = entity_out(
        entity,
        current=current,
        physical_table=physical,
        alignment=alignment,
        inbound_references=inbound,
        assignment=assignment,
        domain_ref=domain_ref,
        domain_loaded=domain_loaded,
        channel_links=channel_links,
        visible_attribute_names=visible_names,
    )
    payload["management_capabilities"] = resolve_management_capabilities(
        user, entity.id
    ).as_dict()
    return payload


def _tag_subject_ids(
    tag_ids: list[str] | None, *, match: Literal["any", "all"] = "any"
) -> frozenset[str] | None:
    """None omits the Tag predicate. A present list matches subjects carrying any/all live id."""

    if tag_ids is None:
        return None
    return frozenset(list_subject_ids(kind=KIND_ENTITY, tag_ids=tag_ids, match=match))


def _definition(
    user: UserRecord | None, entity_id: str
) -> tuple[bool, bool, set[str] | None]:
    if user is None:
        return True, True, None
    caps = resolve_management_capabilities(user, entity_id)
    if caps.definition or caps.access_policy:
        return True, caps.definition, None
    names = definition_read_names(entity_id, user)
    if names is None:
        return False, False, set()
    return True, False, names


def _require_visible(
    user: UserRecord | None, entity_id: str
) -> tuple[bool, set[str] | None]:
    if user is None:
        return True, None
    visible, see_physical, names = _definition(user, entity_id)
    if not visible:
        raise EntityNotFound()
    return see_physical, names


def _visible_inbound(entity_id: str, user: UserRecord | None) -> list[dict[str, str]]:
    rows = inbound_references_for(get_entity_store(), entity_id)
    if not rows or sees_every_definition(user):
        return rows
    visible = _visible_ids(user, [row["entity_id"] for row in rows])
    return [row for row in rows if row["entity_id"] in visible]


def _project_version(
    version: EntityVersionRecord,
    *,
    entity: BusinessEntityRecord,
    include_attributes: bool,
    user: UserRecord | None = None,
    see_physical: bool | None = None,
    visible_names: set[str] | None = None,
) -> dict[str, Any]:
    if see_physical is None:
        _visible, see_physical, visible_names = _definition(user, entity.id)
    return version_out(
        version,
        entity=entity,
        include_attributes=include_attributes,
        physical_table=(
            physical_table_name(version, entity.table_name) if see_physical else None
        ),
        alignment=alignment_state(version, entity=entity),
        attribute_names=None if visible_names is None else frozenset(visible_names),
    )


def get_entity(entity_id: str, *, user: UserRecord | None = None) -> dict[str, Any]:
    entity = require_entity(entity_id)
    see_physical, visible_names = _require_visible(user, entity.id)
    current = get_entity_store().current_version(entity.id)
    payload = _project_entity(
        entity,
        current,
        include_inbound=True,
        user=user,
        see_physical=see_physical,
        visible_names=visible_names,
    )
    enabled, days = live_change_log(entity.id)
    payload["change_log_recording"] = enabled
    if current is not None and current.publish_status == UNPUBLISHED:
        payload["effective_change_log"] = {
            "enabled": enabled,
            "retention_days": days,
        }
    return payload


def _entity_summary(
    entity: BusinessEntityRecord, *, user: UserRecord | None = None
) -> dict[str, Any]:
    store = get_entity_store()
    versions = store.list_all_versions(entity.id)
    current = store.current_version(entity.id)
    assert current is not None
    return {
        "id": entity.id,
        "name": entity.name,
        "table_name": entity.table_name,
        "status": entity_list_status(entity, versions),
        "change_log_enabled": bool(current.change_log_enabled),
        "management_capabilities": resolve_management_capabilities(
            user, entity.id
        ).as_dict(),
    }


def get_entity_summary(
    entity_id: str, *, user: UserRecord, purpose: str | None = None
) -> dict[str, Any]:
    """One entity's shell. A caller who does not see every definition is checked
    for this id only.
    """
    entity = get_entity_store().get_entity(entity_id)
    if entity is None:
        raise EntityNotFound()
    if not _summary_visible(user, entity.id, purpose=purpose):
        raise EntityNotFound()
    return _entity_summary(entity, user=user)


def list_entity_summaries(
    *,
    user: UserRecord,
    limit: int,
    offset: int,
    q: str | None = None,
    purpose: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Paged shells. Definition managers page in SQL. A data reader sees serving
    entities they can read, in one membership pass and without shape names.
    """
    store = get_entity_store()
    perms = request_permissions(user)
    if purpose == "membership":
        if "entity:membership_manage" not in perms:
            raise AuthForbidden()
        records, total = store.list_entities(
            q=q,
            statuses=None,
            subject_ids=None,
            sort="name_asc",
            limit=limit,
            offset=offset,
        )
        return [_entity_summary(item, user=user) for item in records], total
    if purpose == "access_policy":
        if "entity:access_manage" not in perms and "entity:access_manage_assigned" not in perms:
            raise AuthForbidden()
        candidates = store.list_entity_candidates(q=q, statuses=None, sort="name_asc")
        managed = [
            item
            for item in candidates
            if resolve_management_capabilities(user, item.id).access_policy
        ]
        page = managed[offset : offset + limit]
        return [_entity_summary(item, user=user) for item in page], len(managed)
    if (
        sees_every_definition(user)
        or "entity:read" in perms
        or "entity:write_assigned" in perms
        or "entity:access_manage_assigned" in perms
        or purpose == "browse"
    ):
        subject_ids = None
        if not sees_every_definition(user):
            subject_ids = _visible_ids(user, store.list_entity_ids())
        records, total = store.list_entities(
            q=q,
            statuses=None,
            subject_ids=subject_ids,
            sort="name_asc",
            limit=limit,
            offset=offset,
        )
        return [_entity_summary(item, user=user) for item in records], total
    candidates = store.list_entity_candidates(
        q=q,
        statuses=frozenset({"serving"}),
        sort="name_asc",
    )
    readable = set(
        readable_entity_ids(
            [item.id for item in candidates],
            ReadScope(person=person_of(user), narrow=None),
        )
    )
    matched = [item for item in candidates if item.id in readable]
    page = matched[offset : offset + limit]
    return [_entity_summary(item, user=user) for item in page], len(matched)


def change_log_tables(entity_id: str) -> list[ChangeLogTable]:
    """Decode targets for every published version, including a dropped table.

    The physical name is composed from the version. An empty snapshot still
    yields the version's attributes, so an entry stored before the drop
    decodes. A missing entity is not found. Visibility is the caller's job.
    """
    entity = get_entity_store().get_entity(entity_id)
    if entity is None:
        raise EntityNotFound()
    tables: list[ChangeLogTable] = []
    for version in get_entity_store().list_all_versions(entity_id):
        if version.publish_status != PUBLISHED:
            continue
        name, _comment = compose_physical_table_name(
            entity.table_name, version.version, version.id
        )
        attributes = tuple(published_attributes(version))
        key = business_key_attr(attributes)
        tables.append(
            ChangeLogTable(
                physical_table=qualified_table(ENTITY_DATA_SCHEMA, name),
                attributes=attributes,
                reference_snapshots=dict(version.reference_snapshots),
                business_key=None if key is None else key.name,
                version_id=version.id,
                version_number=version.version,
            )
        )
    return tables


def change_log_on_entity_database() -> bool:
    """True when the bound table port can run change-log policy.

    The recording port has no entity database. Callers must not open a
    connection in that case, even if a URL is set.
    """
    return not isinstance(get_entity_table_port(), RecordingEntityTablePort)


def live_change_log(entity_id: str) -> tuple[bool, int | None]:
    """Effective switch and retention. A missing row is off and never-expire.

    Does not call ``require_entity_capacity``. The recording port returns the
    missing-row default without opening a connection.
    """
    if not change_log_on_entity_database():
        return False, None
    with get_entity_engine().begin() as conn:
        row = read_effective(conn, entity_id)
    if row is None:
        return False, None
    return row.recording, row.retention_days


def list_entities(
    *,
    q: str | None,
    statuses: list[EntityListStatus] | None,
    tag_ids: list[str] | None = None,
    tag_match: Literal["any", "all"] = "any",
    domain_id: str | None = None,
    include_subdomains: bool = True,
    uncategorized: bool = False,
    untagged: bool = False,
    publish_statuses: list[str] | None = None,
    sort: str = "created_desc",
    limit: int,
    offset: int,
    user: UserRecord | None = None,
) -> tuple[list[dict[str, Any]], int]:
    store = get_entity_store()
    subject_ids = _tag_subject_ids(tag_ids, match=tag_match)
    domain_ids = (
        expand_domain_ids(domain_id, include_subdomains=include_subdomains)
        if domain_id is not None and not uncategorized
        else None
    )
    pub_set = frozenset(publish_statuses) if publish_statuses is not None else None
    selected = status_filter_selection(statuses)
    full = sees_every_definition(user)
    if full:
        records, total = store.list_entities(
            q=q,
            statuses=selected,
            subject_ids=subject_ids,
            domain_ids=domain_ids,
            uncategorized=uncategorized,
            publish_statuses=pub_set,
            sort=sort,
            limit=limit if not untagged else 10000,
            offset=0 if untagged else offset,
        )
        if untagged:
            assigned = list_assigned_subject_ids(kind=KIND_ENTITY)
            records = [item for item in records if item.id not in assigned]
            total = len(records)
            records = records[offset : offset + limit]
        see_physical = None
    else:
        assert user is not None
        candidates = store.list_entity_candidates(
            q=q,
            statuses=selected,
            subject_ids=subject_ids,
            domain_ids=domain_ids,
            uncategorized=uncategorized,
            publish_statuses=pub_set,
            sort=sort,
        )
        if untagged and candidates:
            assigned = list_assigned_subject_ids(kind=KIND_ENTITY)
            candidates = [item for item in candidates if item.id not in assigned]
        if candidates:
            visible = _visible_ids(user, [entity.id for entity in candidates])
            candidates = [entity for entity in candidates if entity.id in visible]
        total = len(candidates)
        records = candidates[offset : offset + limit]
        see_physical = None

    record_ids = [entity.id for entity in records]
    assignments = read_assignments_batch(kind=KIND_ENTITY, subject_ids=record_ids)
    domain_refs = read_domain_refs_batch(
        [entity.domain_id for entity in records if entity.domain_id]
    )
    link_counts = read_channel_links(record_ids, user=user)

    items = [
        _project_entity(
            entity,
            store.current_version(entity.id),
            include_inbound=False,
            user=user,
            see_physical=see_physical,
            assignment=assignments.get(entity.id),
            domain_ref=domain_refs.get(entity.domain_id or ""),
            domain_loaded=True,
            channel_links=link_counts.get(entity.id, EntityChannelLinkSummary()),
        )
        for entity in records
    ]
    return items, total


def entity_facets(*, user: UserRecord | None = None) -> dict[str, Any]:
    store = get_entity_store()
    if not sees_every_definition(user):
        all_ids = store.list_entity_ids()
        eids = sorted(_visible_ids(user, all_ids)) if all_ids else []
        domain_counts, uncategorized_count = store.count_by_domain_grouped(
            entity_ids=eids
        )
        total, by_status, by_publish_status = store.facet_summary(entity_ids=eids)
    else:
        eids = store.list_entity_ids()
        domain_counts, uncategorized_count = store.count_by_domain_grouped()
        total, by_status, by_publish_status = store.facet_summary()

    assignments = read_assignments_batch(kind=KIND_ENTITY, subject_ids=eids)
    untagged_count = 0
    tag_counts: dict[str, tuple[str, int]] = {}
    for eid in eids:
        subj = assignments.get(eid)
        if subj is None or not subj.tags:
            untagged_count += 1
            continue
        for tag in subj.tags:
            prev_name, prev_cnt = tag_counts.get(tag.id, (tag.name, 0))
            tag_counts[tag.id] = (prev_name, prev_cnt + 1)

    top_tags = [
        {"id": tid, "name": name, "count": cnt}
        for tid, (name, cnt) in sorted(
            tag_counts.items(), key=lambda kv: (-kv[1][1], kv[1][0].lower(), kv[0])
        )[:30]
    ]
    by_domain = [
        {"domain_id": did, "count": cnt}
        for did, cnt in sorted(domain_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {
        "total": total,
        "by_status": by_status,
        "by_publish_status": by_publish_status,
        "by_domain": by_domain,
        "uncategorized_count": uncategorized_count,
        "untagged_count": untagged_count,
        "top_tags": top_tags,
    }


def list_versions(
    entity_id: str, *, limit: int, offset: int, user: UserRecord | None = None
) -> tuple[list[dict[str, Any]], int]:
    entity = require_entity(entity_id)
    see_physical, visible_names = _require_visible(user, entity.id)
    versions, total = get_entity_store().list_versions(
        entity_id, limit=limit, offset=offset
    )
    return [
        _project_version(
            version,
            entity=entity,
            include_attributes=False,
            user=user,
            see_physical=see_physical,
            visible_names=visible_names,
        )
        for version in versions
    ], total


def get_version(
    entity_id: str, version_id: str, *, user: UserRecord | None = None
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    see_physical, visible_names = _require_visible(user, entity.id)
    version = require_version(entity_id, version_id)
    return _project_version(
        version,
        entity=entity,
        include_attributes=True,
        user=user,
        see_physical=see_physical,
        visible_names=visible_names,
    )


def create_entity(
    *,
    table_name: str,
    name: str,
    description: str,
    title_attribute: str | None = None,
    attributes: list[AttributeRecord],
    actor_user_id: str | None,
    actor_token_id: str | None,
    tag_ids: list[str] | None = None,
    names: list[str] | None = None,
    domain_id: str | None = None,
    change_log_enabled: bool = False,
    change_log_retention_days: int | None = None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    if user is None and actor_user_id:
        user = get_user_store().get_by_id(actor_user_id)
    if user is not None and not can_create_entity(user):
        raise AuthForbidden()
    cleaned_table_name = require_table_name(table_name)
    cleaned_name = _require_text(name, "name")
    cleaned_description = _require_text(description, "description")
    if domain_id is not None:
        require_domain_exists(domain_id)
    entity_id = new_entity_id()
    attrs = _require_writable_shape(
        attributes, entity_id=entity_id, previous=[], user=user
    )
    cleaned_title_attribute = validate_title_attribute(title_attribute, attrs)
    now = utc_now()
    entity = BusinessEntityRecord(
        id=entity_id,
        table_name=cleaned_table_name,
        name=cleaned_name,
        description=cleaned_description,
        deprecated_at=None,
        created_at=now,
        updated_at=now,
        domain_id=domain_id,
        title_attribute=cleaned_title_attribute,
    )

    requested_tag_ids = list(tag_ids or [])
    requested_names = list(names or [])

    def _bind(session: Any) -> None:
        replace_assignment(
            kind=KIND_ENTITY,
            subject_id=entity.id,
            base_revision=1,
            tag_ids=requested_tag_ids,
            names=requested_names,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            session=session,
        )
        membership = ensure_creator_membership(
            entity_id=entity.id, user=user, session=session
        )
        if membership is not None:
            persist_audit_event(
                actor_user_id=actor_user_id,
                actor_token_id=actor_token_id,
                resource_type="entity_membership",
                resource_id=membership.id,
                action="entity_membership.create",
                result="success",
                detail={
                    "entity_id": entity.id,
                    "subject": {"type": "user", "id": membership.subject_id},
                    "old_capabilities": None,
                    "new_capabilities": list(membership.capabilities()),
                    "source": "creator",
                },
                session=session,
            )

    def _insert(version_id: str) -> EntityVersionRecord:
        version = EntityVersionRecord(
            id=version_id,
            entity_id=entity.id,
            version=1,
            attributes=attrs,
            materialized_attributes=[],
            publish_status=UNPUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
            change_log_enabled=change_log_enabled,
            change_log_retention_days=change_log_retention_days,
        )
        _saved_entity, saved_version = get_entity_store().create_entity(
            entity, version, after=_bind
        )
        return saved_version

    try:
        version = _with_fresh_version_id(_insert)
    except Exception:
        if get_entity_store().get_entity(entity.id) is None:
            delete_for_entity(entity.id)
            clear_assignment(kind=KIND_ENTITY, subject_id=entity.id)
        raise
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.create",
        result="success",
        detail={"table_name": entity.table_name, "version_id": version.id},
    )
    return _project_entity(entity, version, include_inbound=True, user=user)


def patch_entity(
    *,
    entity_id: str,
    name: str | None,
    description: str | None,
    title_attribute: str | None = None,
    title_attribute_set: bool = False,
    attributes: list[AttributeRecord] | None = None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    change_log_enabled: bool | None = None,
    change_log_retention_days: int | None = None,
    change_log_retention_set: bool = False,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    require_definition_on(user, entity_id)
    versions = get_entity_store().list_all_versions(entity_id)
    current = current_version_of(versions)
    assert current is not None
    _assert_unpublished_authoring(entity, versions, current)
    now = utc_now()
    new_name = entity.name
    new_description = entity.description
    changed_fields: list[str] = []
    if name is not None:
        cleaned = _require_text(name, "name")
        if cleaned != entity.name:
            changed_fields.append("name")
            new_name = cleaned
    if description is not None:
        cleaned = _require_text(description, "description")
        if cleaned != entity.description:
            changed_fields.append("description")
            new_description = cleaned
    proposed = current
    change_class = "unchanged"
    shape_changed = False
    if attributes is not None:
        proposed = _overlay_shape(
            current,
            attributes=attributes,
            validate_write=True,
            entity_id=entity.id,
            user=user,
        )
        result = classify_shapes(
            current.attributes, proposed.attributes, versions=versions
        )
        change_class = result.change_class
        shape_changed = [attribute_to_dict(item) for item in proposed.attributes] != [
            attribute_to_dict(item) for item in current.attributes
        ]
    new_enabled = current.change_log_enabled
    new_retention = current.change_log_retention_days
    if change_log_enabled is not None:
        new_enabled = change_log_enabled
    if change_log_retention_set:
        new_retention = change_log_retention_days
    log_changed = (
        new_enabled != current.change_log_enabled
        or new_retention != current.change_log_retention_days
    )
    new_title_attribute = entity.title_attribute
    if title_attribute_set:
        cleaned_title = validate_title_attribute(title_attribute, proposed.attributes)
        if cleaned_title != entity.title_attribute:
            changed_fields.append("title_attribute")
            new_title_attribute = cleaned_title
    elif (
        shape_changed
        and entity.title_attribute is not None
        and not any(
            attr.name == entity.title_attribute and attr.type in TITLE_ATTRIBUTE_TYPES
            for attr in proposed.attributes
        )
    ):
        changed_fields.append("title_attribute")
        new_title_attribute = None
    if not changed_fields and not shape_changed and not log_changed:
        return _project_entity(entity, current, include_inbound=True, user=user)
    store = get_entity_store()
    saved_entity = entity
    saved_version = current
    updated_entity = (
        replace(
            entity,
            name=new_name,
            description=new_description,
            title_attribute=new_title_attribute,
            updated_at=now,
        )
        if changed_fields
        else None
    )
    updated_version = (
        replace(
            proposed,
            attributes=list(proposed.attributes),
            change_log_enabled=new_enabled,
            change_log_retention_days=new_retention,
            updated_at=now,
        )
        if shape_changed or log_changed
        else None
    )
    if updated_entity is not None and updated_version is not None:
        saved_entity, saved_version = store.save_entity_and_version(
            updated_entity,
            updated_version,
        )
    elif updated_entity is not None:
        saved_entity = store.save_entity(updated_entity)
    else:
        assert updated_version is not None
        saved_version = store.save_version(updated_version)
    detail: dict[str, Any] = {
        "class": change_class if shape_changed else "unchanged",
    }
    if changed_fields:
        detail["fields"] = changed_fields
    if shape_changed:
        detail["version_id"] = saved_version.id
    if "name" in changed_fields or "description" in changed_fields:
        drop_entity_projection(entity_id)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity_id,
        action="entity.patch",
        result="success",
        detail=detail,
    )
    return _project_entity(saved_entity, saved_version, include_inbound=True, user=user)


def classify_entity(
    entity_id: str,
    *,
    attributes: list[AttributeRecord] | None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    current = get_entity_store().current_version(entity_id)
    assert current is not None
    versions = get_entity_store().list_all_versions(entity_id)
    proposed = _overlay_shape(
        current,
        attributes=attributes,
        validate_write=False,
        entity_id=entity.id,
    )
    result = classify_shapes(current.attributes, proposed.attributes, versions=versions)
    return _classification_out(result)


def patch_version(
    *,
    entity_id: str,
    version_id: str,
    attributes: list[AttributeRecord] | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    require_definition_on(user, entity_id)
    version = require_version(entity_id, version_id)
    versions = get_entity_store().list_all_versions(entity_id)
    current = current_version_of(versions)
    if current is None or current.id != version.id:
        raise EntityVersionSuperseded()
    _assert_unpublished_authoring(entity, versions, current)
    proposed = _overlay_shape(
        version,
        attributes=attributes,
        validate_write=True,
        entity_id=entity.id,
        user=user,
    )
    result = classify_shapes(version.attributes, proposed.attributes, versions=versions)
    now = utc_now()
    updated = replace(
        version,
        attributes=list(proposed.attributes),
        updated_at=now,
    )
    saved = get_entity_store().save_version(updated)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.patch",
        result="success",
        detail={"class": result.change_class, "version_id": saved.id},
    )
    return _project_version(
        saved,
        entity=entity,
        include_attributes=True,
    )


def open_version(
    *,
    entity_id: str,
    attributes: list[AttributeRecord] | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    require_definition_on(user, entity_id)
    versions = get_entity_store().list_all_versions(entity_id)
    current = current_version_of(versions)
    assert current is not None
    _assert_not_deprecated(entity)
    _assert_not_publishing(versions)
    if current.publish_status != PUBLISHED:
        raise EntityNotPublished()
    proposed_attributes = (
        list(current.attributes) if attributes is None else list(attributes)
    )
    result = classify_shapes(current.attributes, proposed_attributes, versions=versions)
    if result.change_class == "unchanged":
        stored_attributes = list(current.attributes)
    else:
        overlaid = _overlay_shape(
            current,
            attributes=proposed_attributes,
            validate_write=True,
            entity_id=entity.id,
            user=user,
        )
        stored_attributes = list(overlaid.attributes)
        result = classify_shapes(
            current.attributes, stored_attributes, versions=versions
        )
    now = utc_now()
    enabled, days = live_change_log(entity.id)

    def _insert(version_id: str) -> EntityVersionRecord:
        version = EntityVersionRecord(
            id=version_id,
            entity_id=entity.id,
            version=current.version + 1,
            attributes=stored_attributes,
            materialized_attributes=[],
            publish_status=UNPUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
            change_log_enabled=enabled,
            change_log_retention_days=days,
        )
        return get_entity_store().create_version(version)

    saved = _with_fresh_version_id(_insert)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.version_open",
        result="success",
        detail={"class": result.change_class, "version_id": saved.id},
    )
    return _project_version(
        saved,
        entity=entity,
        include_attributes=True,
    )


def deprecate_entity(
    *,
    entity_id: str,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    require_definition_on(user, entity_id)
    versions = get_entity_store().list_all_versions(entity_id)
    current = current_version_of(versions)
    assert current is not None
    _assert_not_publishing(versions)
    if is_deprecated(entity):
        raise EntityAlreadyDeprecated()
    if not ever_published(versions):
        raise EntityNeverPublished()
    if inbound_references_for(get_entity_store(), entity.id):
        raise EntityReferenced()
    now = utc_now()
    saved = get_entity_store().save_entity(
        replace(entity, deprecated_at=now, updated_at=now)
    )
    drop_entity_projection(entity.id)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity.id,
        action="entity.deprecate",
        result="success",
        detail={"table_name": entity.table_name},
    )
    return _project_entity(saved, current, include_inbound=True, user=user)


def replace_entity_tags(
    *,
    entity_id: str,
    base_revision: int,
    tag_ids: list[str],
    names: list[str],
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord,
) -> dict[str, Any]:
    """Replace Tags on one Entity. Does not write the Entity or its version."""

    require_entity(entity_id)
    _require_visible(user, entity_id)
    require_definition_on(user, entity_id)
    with get_entity_store().lock_entity(entity_id) as (session, entity):
        if entity is None:
            raise EntityNotFound()
        if is_deprecated(entity):
            raise EntityDeprecated()
        assignment = replace_assignment(
            kind=KIND_ENTITY,
            subject_id=entity.id,
            base_revision=base_revision,
            tag_ids=tag_ids,
            names=names,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            session=session,
        )
    return {
        "tags": [{"id": tag.id, "name": tag.name} for tag in assignment.tags],
        "tag_revision": assignment.tag_revision,
    }


_BULK_SUBJECT_LIMIT = 200
_BULK_TAG_LIMIT = 10


def add_entity_tags(
    *,
    entity_ids: list[str],
    tag_ids: list[str],
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord,
) -> dict[str, Any]:
    """Add Tags to many Entities. A failure writes nothing of the request."""

    subjects, tags = _bulk_ids(entity_ids, tag_ids)
    _require_entity_subjects(user, subjects)
    require_definition_on_all(user, subjects)
    return _bulk_payload(
        bulk_add_tags(
            kind=KIND_ENTITY,
            subject_ids=subjects,
            tag_ids=tags,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
        )
    )


def remove_entity_tags(
    *,
    entity_ids: list[str],
    tag_ids: list[str],
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord,
) -> dict[str, Any]:
    """Remove Tags from many Entities. A failure writes nothing of the request."""

    subjects, tags = _bulk_ids(entity_ids, tag_ids)
    _require_entity_subjects(user, subjects)
    require_definition_on_all(user, subjects)
    return _bulk_payload(
        bulk_remove_tags(
            kind=KIND_ENTITY,
            subject_ids=subjects,
            tag_ids=tags,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
        )
    )


def _bulk_ids(
    subject_ids: list[str], tag_ids: list[str]
) -> tuple[list[str], list[str]]:
    subjects = _collapse_ids(subject_ids)
    tags = _collapse_ids(tag_ids)
    if (
        not subjects
        or len(subjects) > _BULK_SUBJECT_LIMIT
        or not tags
        or len(tags) > _BULK_TAG_LIMIT
    ):
        raise EntityRequestInvalid()
    return subjects, tags


def set_entity_domain(
    entity_id: str,
    *,
    domain_id: str | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    if domain_id is not None:
        require_domain_exists(domain_id)
    store = get_entity_store()
    see_physical: bool | None = None
    visible_names: set[str] | None = None
    if user is not None:
        require_definition_on(user, entity_id)
        if not sees_every_definition(user):
            see_physical, visible_names = _require_visible(user, entity_id)

    def _audit_assign(session: Any, changed: list[BusinessEntityRecord]) -> None:
        for ent in changed:
            persist_audit_event(
                actor_user_id=actor_user_id,
                actor_token_id=actor_token_id,
                resource_type="entity",
                resource_id=ent.id,
                action="entity.domain_assign",
                result="success",
                detail={"domain_id": domain_id},
                session=session,
            )

    entity = store.assign_domains(
        [entity_id],
        domain_id=domain_id,
        now=utc_now(),
        bulk=False,
        after=_audit_assign,
    )[0]
    current = store.current_version(entity.id)
    return _project_entity(
        entity,
        current,
        include_inbound=False,
        user=user,
        see_physical=see_physical,
        visible_names=visible_names,
    )


def set_entity_title_attribute(
    entity_id: str,
    *,
    title_attribute: str | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> dict[str, Any]:
    entity = require_entity(entity_id)
    see_physical: bool | None = None
    visible_names: set[str] | None = None
    if user is not None:
        require_definition_on(user, entity_id)
        if not sees_every_definition(user):
            see_physical, visible_names = _require_visible(user, entity_id)
    if is_deprecated(entity):
        raise EntityDeprecated()
    store = get_entity_store()
    versions = store.list_all_versions(entity_id)
    head = (
        latest_published_of(versions)
        if ever_published(versions)
        else current_version_of(versions)
    )
    attrs = head.attributes if head is not None else []
    cleaned = validate_title_attribute(title_attribute, attrs)

    def _audit_title(session: Any, updated: BusinessEntityRecord) -> None:
        persist_audit_event(
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            resource_type="entity",
            resource_id=updated.id,
            action="entity.title_attribute_set",
            result="success",
            detail={"title_attribute": cleaned},
            session=session,
        )

    updated = store.set_title_attribute(
        entity_id,
        title_attribute=cleaned,
        now=utc_now(),
        after=_audit_title,
    )
    current = current_version_of(versions)
    return _project_entity(
        updated,
        current,
        include_inbound=False,
        user=user,
        see_physical=see_physical,
        visible_names=visible_names,
    )


def bulk_set_entity_domain(
    *,
    entity_ids: list[str],
    domain_id: str | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> list[dict[str, Any]]:
    unique_ids = _collapse_ids(entity_ids)
    if not unique_ids or len(unique_ids) > _BULK_SUBJECT_LIMIT:
        raise EntityRequestInvalid(
            f"Select between 1 and {_BULK_SUBJECT_LIMIT} entities per bulk domain update"
        )
    if domain_id is not None:
        require_domain_exists(domain_id)
    store = get_entity_store()
    if user is not None:
        require_definition_on_all(user, unique_ids)

    def _audit_assign(session: Any, changed: list[BusinessEntityRecord]) -> None:
        for ent in changed:
            persist_audit_event(
                actor_user_id=actor_user_id,
                actor_token_id=actor_token_id,
                resource_type="entity",
                resource_id=ent.id,
                action="entity.domain_assign",
                result="success",
                detail={"domain_id": domain_id},
                session=session,
            )

    entities = store.assign_domains(
        unique_ids,
        domain_id=domain_id,
        now=utc_now(),
        bulk=True,
        after=_audit_assign,
    )
    return [
        _project_entity(
            ent,
            store.current_version(ent.id),
            include_inbound=False,
            user=user,
        )
        for ent in entities
    ]


def _collapse_ids(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _visible_ids(user: UserRecord, entity_ids: Sequence[str]) -> frozenset[str]:
    if sees_every_definition(user):
        return frozenset(entity_ids)
    managed = {
        entity_id
        for entity_id, caps in resolve_management_capabilities_batch(
            user, list(entity_ids)
        ).items()
        if caps.definition or caps.access_policy
    }
    readable = readable_entity_ids(
        entity_ids, ReadScope(person=person_of(user), narrow=None)
    )
    return frozenset(managed | set(readable))


def _summary_visible(
    user: UserRecord, entity_id: str, *, purpose: str | None
) -> bool:
    perms = request_permissions(user)
    caps = resolve_management_capabilities(user, entity_id)
    if purpose == "membership":
        return "entity:membership_manage" in perms
    if purpose == "access_policy":
        return caps.access_policy
    if purpose == "browse":
        return entity_id in _visible_ids(user, [entity_id])
    return entity_id in _visible_ids(user, [entity_id])


def require_definition_on(user: UserRecord | None, entity_id: str) -> None:
    if user is None:
        return
    require_entity(entity_id)
    visible, _physical, _names = _definition(user, entity_id)
    if not visible:
        raise EntityNotFound()
    require_definition_management(user, entity_id)


def require_definition_on_all(user: UserRecord | None, entity_ids: Sequence[str]) -> None:
    if user is None:
        return
    hidden: list[dict[str, str]] = []
    denied = False
    for entity_id in entity_ids:
        record = get_entity_store().get_entity(entity_id)
        if record is None:
            hidden.append({"kind": "entity", "id": entity_id})
            continue
        visible, _physical, _names = _definition(user, entity_id)
        if not visible:
            hidden.append({"kind": "entity", "id": entity_id})
            continue
        caps = resolve_management_capabilities(user, entity_id)
        if not caps.definition:
            denied = True
    if hidden:
        raise EntityNotFound(subjects=hidden)
    if denied:
        raise AuthForbidden()


def _require_entity_subjects(user: UserRecord, entity_ids: list[str]) -> None:
    missing: list[dict[str, str]] = []
    deprecated: list[dict[str, str]] = []
    visible = _visible_ids(user, entity_ids)
    for entity_id in entity_ids:
        record = get_entity_store().get_entity(entity_id)
        if record is None or entity_id not in visible:
            missing.append({"kind": "entity", "id": entity_id})
            continue
        if is_deprecated(record):
            deprecated.append({"kind": "entity", "id": entity_id})
    if missing:
        raise EntityNotFound(subjects=missing)
    if deprecated:
        raise EntityDeprecated(subjects=deprecated)


def _bulk_payload(results: list[BulkAssignment]) -> dict[str, Any]:
    return {
        "subjects": [
            {
                "id": item.id,
                "tags": [{"id": tag.id, "name": tag.name} for tag in item.tags],
                "tag_revision": item.tag_revision,
            }
            for item in results
        ]
    }


def delete_entity(
    *,
    entity_id: str,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord | None = None,
) -> None:
    entity = require_entity(entity_id)
    require_definition_on(user, entity_id)
    _assert_never_published(entity_id)
    guard_entity_disposal(
        entity,
        get_entity_store().list_all_versions(entity.id),
        mode="delete",
    )
    if inbound_references_for(get_entity_store(), entity.id):
        raise EntityReferenced()

    def _clear(session: Any) -> None:
        clear_assignment(kind=KIND_ENTITY, subject_id=entity_id, session=session)
        delete_for_entity(entity_id, session=session)

    deleted = get_entity_store().delete_entity(entity_id, after=_clear)
    if not deleted:
        raise EntityNotFound()
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="entity",
        resource_id=entity_id,
        action="entity.delete",
        result="success",
        detail={"table_name": entity.table_name},
    )


def _assert_unpublished_authoring(
    entity: BusinessEntityRecord,
    versions: list[EntityVersionRecord],
    current: EntityVersionRecord,
) -> None:
    _assert_not_deprecated(entity)
    _assert_not_publishing(versions)
    if current.publish_status != UNPUBLISHED:
        raise EntityNotUnpublished()


def _assert_not_deprecated(entity: BusinessEntityRecord) -> None:
    if is_deprecated(entity):
        raise EntityDeprecated()


def _assert_not_publishing(versions: list[EntityVersionRecord]) -> None:
    if any_publishing(versions):
        raise EntityPublishing()


def _assert_never_published(entity_id: str) -> None:
    require_entity(entity_id)
    versions = get_entity_store().list_all_versions(entity_id)
    _assert_not_publishing(versions)
    if ever_published(versions):
        raise EntityAlreadyPublished()


def _require_writable_shape(
    attributes: list[AttributeRecord],
    *,
    entity_id: str,
    previous: list[AttributeRecord],
    user: UserRecord | None = None,
) -> list[AttributeRecord]:
    """Apply write rules. The caller decides whether to store the result."""
    attrs = validate_shape(attributes=attributes)
    attrs = bind_reference_self(attrs, entity_id=entity_id)
    require_reference_targets(
        get_entity_store(),
        attrs,
        entity_id=entity_id,
    )
    _require_visible_reference_targets(attrs, previous=previous, user=user)
    require_attribute_dictionaries(attrs, previous=previous)
    require_business_key_stable(get_entity_store(), entity_id, previous, attrs)
    return attrs


def _require_visible_reference_targets(
    attributes: list[AttributeRecord],
    *,
    previous: list[AttributeRecord],
    user: UserRecord | None,
) -> None:
    if user is None:
        return
    previous_targets = {
        (attr.name, attr.target_entity_id)
        for attr in previous
        if attr.target_entity_id
    }
    for attr in attributes:
        target_id = attr.target_entity_id
        if not target_id:
            continue
        if (attr.name, target_id) in previous_targets:
            continue
        visible, _physical, _names = _definition(user, target_id)
        if not visible:
            raise EntityAttributeInvalid(
                f"Attribute target_entity_id '{target_id}' does not name an existing entity"
            )


def _overlay_shape(
    current: EntityVersionRecord,
    *,
    attributes: list[AttributeRecord] | None,
    validate_write: bool,
    entity_id: str,
    user: UserRecord | None = None,
) -> EntityVersionRecord:
    attrs = current.attributes if attributes is None else attributes
    if validate_write:
        attrs = _require_writable_shape(
            attrs, entity_id=entity_id, previous=current.attributes, user=user
        )
    else:
        attrs = bind_reference_self(attrs, entity_id=entity_id)
    return replace(current, attributes=list(attrs))


def _require_text(value: str, field: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise EntityRequestInvalid(f"{field} is required")
    return cleaned


def _classification_out(result: Classification) -> dict[str, Any]:
    return {
        "class": result.change_class,
        "changes": [
            {
                "field": change.field,
                "old_value": change.old_value,
                "new_value": change.new_value,
                "class": change.change_class,
            }
            for change in result.changes
        ],
    }
