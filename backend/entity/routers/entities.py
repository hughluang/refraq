"""Business Entity HTTP routers."""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import JSONResponse

from backend.admin.deps import (
    bind_request_principal,
    get_actor_token_id,
    get_current_principal,
    require_any_permission,
    require_permission,
)
from backend.admin.user_store import UserRecord, get_user_store
from backend.core.pagination import ENTITY_LIST, PageParams, page_params
from backend.entity.attribute_type import resolve
from backend.entity.change_log import CHANGE_LOG_PAGE_LIMIT, SOURCE_USER
from backend.entity.channel_links import read_channel_links
from backend.admin.errors import AuthForbidden
from backend.admin.principal import Principal
from backend.jobs.schemas.jobs import JobReceipt
from backend.entity.errors import EntityNotFound, EntityRequestInvalid
from backend.entity.management.authorization import (
    can_create_entity,
    require_access_policy_management,
    resolve_management_capabilities,
)
from backend.entity.history.cursor import (
    HistoryQuery,
    issue_history_cursor,
    open_history_cursor,
)
from backend.entity.history.service import HistoryEvent, HistorySide, read_history
from backend.entity.preserve_rows import check_preserve_rows
from backend.entity.publish import accept
from backend.entity.publish_confirmation import (
    all_clear_publish_effect,
    change_log_publish_effect,
    incompatible_write_nodes,
)
from backend.entity.records import AttributeRecord
from backend.entity.schemas.entities import (
    AttributeIn,
    BusinessEntityListResponse,
    BusinessEntityOut,
    BusinessEntityResponse,
    EntitySummaryListResponse,
    EntitySummaryOut,
    ChangeLogEntryOut,
    ChangeFieldCount,
    ChangeFieldCounts,
    ChangeLogPageOut,
    ChangeLogSideOut,
    ClassificationOut,
    EntityBulkDomainRequest,
    EntityBulkDomainResponse,
    EntityBulkTagsRequest,
    EntityBulkTagsResponse,
    EntityCreateRequest,
    EntityDomainAssignRequest,
    EntityFacetsResponse,
    EntityJobEnqueueResponse,
    EntityPatchRequest,
    EntityPublishRequest,
    EntityTagsReplaceRequest,
    EntityTagsReplaceResponse,
    EntityTitleAttributeRequest,
    EntityVersionListResponse,
    EntityVersionOut,
    EntityVersionResponse,
    ShapeWriteRequest,
)
from backend.entity.service import (
    add_entity_tags,
    bulk_set_entity_domain,
    classify_entity,
    create_entity,
    delete_entity,
    deprecate_entity,
    enqueue_drop,
    entity_facets,
    get_entity,
    get_entity_summary,
    get_version,
    live_change_log,
    list_entities,
    list_entity_summaries,
    list_versions,
    open_version,
    patch_entity,
    patch_version,
    remove_entity_tags,
    replace_entity_tags,
    require_definition_on,
    require_entity,
    require_version,
    set_entity_domain,
    set_entity_title_attribute,
)
from backend.jobs.api import get_schedule_name_store, present_jobs
from backend.jobs.store import JobRecord, get_job_store

router = APIRouter(dependencies=[Depends(bind_request_principal)], tags=["entities"])


def _attrs(items: list[AttributeIn] | None) -> list[AttributeRecord] | None:
    if items is None:
        return None

    return [_record(item) for item in items]


def _record(item: AttributeIn) -> AttributeRecord:
    assert item.type is not None and item.config is not None
    fields = resolve(item.type).parse_config(item.name, item.config)
    return AttributeRecord(
        name=item.name,
        type=item.type,
        required=item.required,
        unique=item.unique,
        indexed=item.indexed or "exact" in item.access_patterns or "range" in item.access_patterns,
        access_patterns=tuple(item.access_patterns),
        business_key=item.business_key,
        display_name=item.display_name,
        description=item.description,
        **fields,
    )


def _present_job(record: JobRecord, principal: Principal) -> Any:
    if "jobs:read" not in principal.effective_permissions:
        return JobReceipt(id=record.id)
    return present_jobs(
        [record],
        users=get_user_store(),
        schedules=get_schedule_name_store(),
    )[0]


@router.get("/entities", response_model=BusinessEntityListResponse)
def http_list_entities(
    q: str | None = Query(default=None),
    status: list[Literal["not_serving", "serving", "deprecated"]] | None = Query(
        default=None
    ),
    tag_id: list[str] | None = Query(default=None),
    tag_match: Literal["any", "all"] = Query(default="any"),
    domain_id: str | None = Query(default=None),
    include_subdomains: bool = Query(default=True),
    uncategorized: bool = Query(default=False),
    untagged: bool = Query(default=False),
    publish_status: list[Literal["unpublished", "publishing", "published"]] | None = Query(
        default=None
    ),
    sort: Literal["created_desc", "updated_desc", "name_asc"] = Query(
        default="created_desc"
    ),
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    user: UserRecord = Depends(require_permission("entity:read")),
) -> BusinessEntityListResponse:
    items, total = list_entities(
        q=q,
        statuses=status,
        tag_ids=tag_id,
        tag_match=tag_match,
        domain_id=domain_id,
        include_subdomains=include_subdomains,
        uncategorized=uncategorized,
        untagged=untagged,
        publish_statuses=publish_status,
        sort=sort,
        limit=page.limit,
        offset=page.offset,
        user=user,
    )
    return BusinessEntityListResponse(
        items=[BusinessEntityOut.model_validate(item) for item in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/entities/facets", response_model=EntityFacetsResponse)
def http_entity_facets(
    user: UserRecord = Depends(require_permission("entity:read")),
) -> EntityFacetsResponse:
    return EntityFacetsResponse.model_validate(entity_facets(user=user))


@router.post("/entities/domain", response_model=EntityBulkDomainResponse)
def http_bulk_set_entity_domain(
    body: EntityBulkDomainRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityBulkDomainResponse:
    items = bulk_set_entity_domain(
        entity_ids=body.entity_ids,
        domain_id=body.domain_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityBulkDomainResponse(
        items=[BusinessEntityOut.model_validate(item) for item in items]
    )


@router.post(
    "/entities",
    response_model=BusinessEntityResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_create_entity(
    body: EntityCreateRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:create")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> BusinessEntityResponse:
    if not can_create_entity(user):
        raise AuthForbidden()
    attrs = _attrs(body.attributes)
    assert attrs is not None
    tags = body.tags
    payload = create_entity(
        table_name=body.table_name,
        name=body.name,
        description=body.description,
        title_attribute=body.title_attribute,
        attributes=attrs,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        tag_ids=list(tags.tag_ids) if tags is not None else [],
        names=list(tags.names) if tags is not None else [],
        domain_id=body.domain_id,
        change_log_enabled=body.change_log_enabled,
        change_log_retention_days=body.change_log_retention_days,
        user=user,
    )
    return BusinessEntityResponse(entity=BusinessEntityOut.model_validate(payload))


@router.put("/entities/{entity_id}/domain", response_model=BusinessEntityResponse)
def http_set_entity_domain(
    entity_id: str,
    body: EntityDomainAssignRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> BusinessEntityResponse:
    payload = set_entity_domain(
        entity_id,
        domain_id=body.domain_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return BusinessEntityResponse(entity=BusinessEntityOut.model_validate(payload))


@router.put("/entities/{entity_id}/title-attribute", response_model=BusinessEntityResponse)
def http_set_entity_title_attribute(
    entity_id: str,
    body: EntityTitleAttributeRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> BusinessEntityResponse:
    payload = set_entity_title_attribute(
        entity_id,
        title_attribute=body.title_attribute,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return BusinessEntityResponse(entity=BusinessEntityOut.model_validate(payload))


@router.get("/entities/summaries", response_model=EntitySummaryListResponse)
def http_list_entity_summaries(
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    q: str | None = Query(default=None),
    purpose: Literal["browse", "membership", "access_policy", "management"] | None = Query(
        default=None
    ),
    user: UserRecord = Depends(
        require_any_permission(
            "entity:read",
            "entity:data_read",
            "entity:access_manage",
            "entity:access_manage_assigned",
            "entity:membership_manage",
            "entity:write",
        )
    ),
) -> EntitySummaryListResponse:
    items, total = list_entity_summaries(
        user=user,
        limit=page.limit,
        offset=page.offset,
        q=q,
        purpose=purpose,
    )
    return EntitySummaryListResponse(
        items=[EntitySummaryOut.model_validate(item) for item in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/entities/{entity_id}/summary", response_model=EntitySummaryOut)
def http_get_entity_summary(
    entity_id: str,
    purpose: Literal["browse", "membership", "access_policy", "management"] | None = Query(
        default=None
    ),
    user: UserRecord = Depends(
        require_any_permission(
            "entity:read",
            "entity:data_read",
            "entity:access_manage",
            "entity:access_manage_assigned",
            "entity:membership_manage",
            "entity:write",
        )
    ),
) -> EntitySummaryOut:
    return EntitySummaryOut.model_validate(
        get_entity_summary(entity_id, user=user, purpose=purpose)
    )


@router.get("/entities/{entity_id}", response_model=BusinessEntityResponse)
def http_get_entity(
    entity_id: str,
    user: UserRecord = Depends(require_permission("entity:read")),
) -> BusinessEntityResponse:
    return BusinessEntityResponse(
        entity=BusinessEntityOut.model_validate(get_entity(entity_id, user=user))
    )


@router.get("/entities/{entity_id}/change-log", response_model=ChangeLogPageOut)
def http_list_change_log(
    entity_id: str,
    cursor: str | None = None,
    operation: Literal["insert", "update", "delete"] | None = None,
    source: Literal["user", "channel_run", "unattributed"] | None = None,
    subject: str | None = None,
    row_identity: str | None = None,
    version_id: str | None = None,
    row_id: str | None = None,
    occurred_from: str | None = None,
    occurred_to: str | None = None,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> ChangeLogPageOut:
    query = HistoryQuery(
        operation=operation,
        source=source,
        subject=subject,
        row_identity=row_identity,
        version_id=version_id,
        row_id=row_id,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )
    # The continuation is checked against the declared query before
    # read_history rejects a lookup the list cannot run.
    before = (
        None
        if cursor is None
        else open_history_cursor(
            cursor, subject_id=user.id, entity_id=entity_id, query=query
        )
    )
    page = read_history(
        entity_id,
        user,
        before_sequence=before,
        operation=operation,
        source=source,
        subject=subject,
        row_identity=query.row_identity,
        version_id=query.version_id,
        row_id=query.row_id,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )
    next_cursor = None
    if page.continuation is not None:
        next_cursor = issue_history_cursor(
            subject_id=user.id,
            entity_id=entity_id,
            query=query,
            position=page.continuation,
        )
    return ChangeLogPageOut(
        items=[_history_event(event) for event in page.events],
        limit=CHANGE_LOG_PAGE_LIMIT,
        next_cursor=next_cursor,
    )


@router.get("/entities/{entity_id}/change-log/field-counts")
def http_change_field_counts(
    entity_id: str,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> ChangeFieldCounts:
    page = read_history(entity_id, user)
    counts: Counter[str] = Counter()
    sampled = 0
    for event in page.events:
        if event.operation != "update":
            continue
        before, after = event.before.values, event.after.values
        if before is None or after is None:
            continue
        changed = sorted(
            key for key in before.keys() & after.keys()
            if key != "row_id" and before[key] != after[key]
        )
        if changed:
            sampled += 1
            counts.update(changed)
    return ChangeFieldCounts(
        sampled_updates=sampled,
        fields=[ChangeFieldCount(name=k, count=v) for k, v in counts.most_common()],
    )


@router.get(
    "/entities/{entity_id}/change-log/{sequence}",
    response_model=ChangeLogEntryOut,
)
def http_get_change_log_entry(
    entity_id: str,
    sequence: int,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> ChangeLogEntryOut:
    if sequence < 1:
        raise EntityRequestInvalid("sequence must be at least 1")
    page = read_history(entity_id, user, before_sequence=sequence + 1)
    for event in page.events:
        if event.sequence == sequence:
            return _history_event(event)
    raise EntityNotFound()


def _history_event(event: HistoryEvent) -> ChangeLogEntryOut:
    return ChangeLogEntryOut(
        sequence=event.sequence,
        occurred_at=event.occurred_at,
        operation=event.operation,
        version_id=event.version_id,
        version_number=event.version_number,
        source=event.source,
        subject=event.subject,
        subject_label=_subject_label(event.source, event.subject),
        before=_history_side(event.before),
        after=_history_side(event.after),
    )


def _history_side(side: HistorySide) -> ChangeLogSideOut:
    if side.state != "visible":
        return ChangeLogSideOut(state=side.state)
    return ChangeLogSideOut(state="visible", values=dict(side.values or {}))


def _subject_label(source: str | None, subject: str | None) -> str | None:
    if source is None or subject is None:
        return None
    if source == SOURCE_USER:
        found = get_user_store().get_by_id(subject)
        if found is None:
            return subject
        return found.display_name
    return subject


@router.put(
    "/entities/{entity_id}/tags",
    response_model=EntityTagsReplaceResponse,
)
def http_replace_entity_tags(
    entity_id: str,
    body: EntityTagsReplaceRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityTagsReplaceResponse:
    payload = replace_entity_tags(
        entity_id=entity_id,
        base_revision=body.base_revision,
        tag_ids=list(body.tag_ids),
        names=list(body.names),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityTagsReplaceResponse.model_validate(payload)


@router.post("/entities/tags/add", response_model=EntityBulkTagsResponse)
def http_add_entity_tags(
    body: EntityBulkTagsRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityBulkTagsResponse:
    payload = add_entity_tags(
        entity_ids=list(body.entity_ids),
        tag_ids=list(body.tag_ids),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityBulkTagsResponse.model_validate(payload)


@router.post("/entities/tags/remove", response_model=EntityBulkTagsResponse)
def http_remove_entity_tags(
    body: EntityBulkTagsRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityBulkTagsResponse:
    payload = remove_entity_tags(
        entity_ids=list(body.entity_ids),
        tag_ids=list(body.tag_ids),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityBulkTagsResponse.model_validate(payload)


@router.patch("/entities/{entity_id}", response_model=BusinessEntityResponse)
def http_patch_entity(
    entity_id: str,
    body: EntityPatchRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> BusinessEntityResponse:
    provided = body.model_dump(exclude_unset=True)
    payload = patch_entity(
        entity_id=entity_id,
        name=body.name if "name" in provided else None,
        description=body.description if "description" in provided else None,
        title_attribute=body.title_attribute if "title_attribute" in provided else None,
        title_attribute_set="title_attribute" in provided,
        attributes=_attrs(body.attributes) if "attributes" in provided else None,
        change_log_enabled=body.change_log_enabled,
        change_log_retention_days=body.change_log_retention_days,
        change_log_retention_set="change_log_retention_days" in provided,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return BusinessEntityResponse(entity=BusinessEntityOut.model_validate(payload))


@router.delete(
    "/entities/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def http_delete_entity(
    entity_id: str,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response:
    delete_entity(
        entity_id=entity_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/entities/{entity_id}/deprecate", response_model=BusinessEntityResponse)
def http_deprecate_entity(
    entity_id: str,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> BusinessEntityResponse:
    payload = deprecate_entity(
        entity_id=entity_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return BusinessEntityResponse(entity=BusinessEntityOut.model_validate(payload))


@router.post("/entities/{entity_id}/classify", response_model=ClassificationOut)
def http_classify_entity(
    entity_id: str,
    body: ShapeWriteRequest,
    user: UserRecord = Depends(require_permission("entity:read")),
    principal: Principal = Depends(get_current_principal),
) -> ClassificationOut:
    payload = classify_entity(
        entity_id,
        attributes=_attrs(body.attributes),
        user=user,
    )
    if "dictionary:read" not in principal.effective_permissions:
        for change in payload["changes"]:
            for side in ("old_value", "new_value"):
                value = change[side]
                if isinstance(value, dict) and "dictionary_id" in value:
                    change[side] = {"dictionary_id": value["dictionary_id"]}
    return ClassificationOut.model_validate(payload)


@router.get("/entities/{entity_id}/versions", response_model=EntityVersionListResponse)
def http_list_versions(
    entity_id: str,
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    user: UserRecord = Depends(require_permission("entity:read")),
) -> EntityVersionListResponse:
    items, total = list_versions(
        entity_id, limit=page.limit, offset=page.offset, user=user
    )
    return EntityVersionListResponse(
        items=[EntityVersionOut.model_validate(item) for item in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/entities/{entity_id}/versions",
    response_model=EntityVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_open_version(
    entity_id: str,
    body: ShapeWriteRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityVersionResponse:
    payload = open_version(
        entity_id=entity_id,
        attributes=_attrs(body.attributes),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityVersionResponse(version=EntityVersionOut.model_validate(payload))


@router.get(
    "/entities/{entity_id}/versions/{version_id}",
    response_model=EntityVersionResponse,
)
def http_get_version(
    entity_id: str,
    version_id: str,
    user: UserRecord = Depends(require_permission("entity:read")),
) -> EntityVersionResponse:
    return EntityVersionResponse(
        version=EntityVersionOut.model_validate(
            get_version(entity_id, version_id, user=user)
        )
    )


@router.patch(
    "/entities/{entity_id}/versions/{version_id}",
    response_model=EntityVersionResponse,
)
def http_patch_version(
    entity_id: str,
    version_id: str,
    body: ShapeWriteRequest,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> EntityVersionResponse:
    payload = patch_version(
        entity_id=entity_id,
        version_id=version_id,
        attributes=_attrs(body.attributes),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        user=user,
    )
    return EntityVersionResponse(version=EntityVersionOut.model_validate(payload))


@router.post(
    "/entities/{entity_id}/versions/{version_id}/publish",
    response_model=EntityJobEnqueueResponse,
)
def http_publish(
    entity_id: str,
    version_id: str,
    body: EntityPublishRequest | None = None,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
    principal: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response | EntityJobEnqueueResponse:
    require_definition_on(user, entity_id)
    preserve_rows = body is not None and body.preserve_rows
    if body is None:
        version = require_version(entity_id, version_id)
        if version.publish_status == "publishing" and version.latest_reconcile_job_id:
            prior = get_job_store().get(version.latest_reconcile_job_id)
            preserve_rows = bool(prior and prior.input.get("preserve_rows"))
    if preserve_rows:
        require_access_policy_management(user, entity_id)
    job, minted = accept(
        entity_id=entity_id,
        version_id=version_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        preserve_rows=preserve_rows,
    )
    payload = EntityJobEnqueueResponse(job=_present_job(job, principal), version=None)
    if minted:
        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content=payload.model_dump(mode="json"),
        )
    return payload


@router.post("/entities/{entity_id}/versions/{version_id}/publish/preview")
def http_publish_preview(
    entity_id: str,
    version_id: str,
    user: UserRecord = Depends(
        require_any_permission("entity:write", "entity:write_assigned")
    ),
) -> dict[str, Any]:
    require_definition_on(user, entity_id)
    version = get_version(entity_id, version_id, user=user)
    effective_enabled, effective_days = live_change_log(entity_id)
    check = check_preserve_rows(
        require_entity(entity_id),
        require_version(entity_id, version_id),
        effective=(effective_enabled, effective_days),
    )
    can_manage = resolve_management_capabilities(user, entity_id).access_policy
    if not can_manage:
        check.blockers.append("permission_required")
    affected_channels = []
    if check.removed_attributes:
        links = read_channel_links([entity_id], user=user)[entity_id]
        affected_channels = [
            {
                "channel_id": None if link.inaccessible else link.channel_id,
                "name": link.name if not link.inaccessible else None,
                "role": role,
                "sql_only": link.sql_only,
            }
            for role, targets in (("read", links.reads), ("write", links.writes))
            for link in targets
        ]
    return {
        "preserve_rows": {
            "eligible": not check.blockers,
            "blockers": check.blockers,
            "removed_attributes": check.removed_attributes,
            "affected_policies": check.affected_policies if can_manage else {},
            "affected_channels": affected_channels,
        },
        "incompatible_write_nodes": incompatible_write_nodes(
            entity_id, version.get("attributes") or []
        ),
        "change_log_effect": change_log_publish_effect(
            effective_recording=effective_enabled,
            effective_retention_days=effective_days,
            draft_recording=bool(version.get("change_log_enabled")),
            draft_retention_days=version.get("change_log_retention_days"),
        ),
        "all_clear_effect": all_clear_publish_effect(
            entity_id, version.get("attributes") or []
        ),
    }


@router.post(
    "/entities/{entity_id}/versions/{version_id}/drop-table",
    response_model=EntityJobEnqueueResponse,
)
def http_drop_table(
    entity_id: str,
    version_id: str,
    user: UserRecord = Depends(require_permission("entity:drop_table")),
    principal: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response | EntityJobEnqueueResponse:
    result = enqueue_drop(
        entity_id=entity_id,
        version_id=version_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    job_out = _present_job(result.job, principal) if result.job is not None else None
    version_out = (
        EntityVersionOut.model_validate(result.version)
        if result.version is not None
        else None
    )
    payload = EntityJobEnqueueResponse(job=job_out, version=version_out)
    if result.minted:
        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content=payload.model_dump(mode="json"),
        )
    return payload
