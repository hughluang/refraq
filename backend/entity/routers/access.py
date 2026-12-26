"""Entity access management HTTP."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from backend.admin.deps import bind_request_principal, get_current_principal
from backend.admin.principal import Principal
from backend.admin.subjects import search_subjects
from backend.core.pagination import ENTITY_LIST, OffsetPage, PageParams, page_params
from backend.entity.management.authorization import require_access_policy_management
from backend.entity.schemas.access import (
    AccessSummaryResponse,
    GrantCreate,
    GrantListResponse,
    GrantPatch,
    GrantResponse,
    LadderPut,
    PreviewIn,
    ProfileCopy,
    ProfileCreate,
    ProfileMatrixPatch,
    ProfilePatch,
    RestrictionCreate,
    RestrictionPatch,
    SubjectOption,
)
from backend.entity.access import service

router = APIRouter(dependencies=[Depends(bind_request_principal)], tags=["entity-access"])


def _access_viewer(
    entity_id: str,
    viewer: Principal = Depends(get_current_principal),
) -> Principal:
    require_access_policy_management(viewer.user, entity_id)
    return viewer


@router.get("/entities/{entity_id}/access", response_model=AccessSummaryResponse)
def http_access_summary(
    entity_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.summary(entity_id, viewer=viewer)


@router.get(
    "/entities/{entity_id}/access/subjects",
    response_model=OffsetPage[SubjectOption],
    response_model_exclude_none=True,
)
def http_search_subjects(
    kind: Literal["user", "group", "role"] = Query(alias="type"),
    q: str | None = None,
    page: PageParams = Depends(page_params(default_limit=20, max_limit=200)),
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    items, total = search_subjects(
        kind, viewer=viewer, q=q, limit=page.limit, offset=page.offset
    )
    return {"items": items, "total": total, "limit": page.limit, "offset": page.offset}


@router.get("/entities/{entity_id}/access/ladders")
def http_list_ladders(
    entity_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.list_ladders(entity_id)


@router.put("/entities/{entity_id}/access/ladders/{attribute_id}")
def http_put_ladder(
    entity_id: str,
    attribute_id: str,
    body: LadderPut,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.put_ladder(
        entity_id,
        attribute_id,
        [item.model_dump() for item in body.levels],
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.get("/entities/{entity_id}/access/profiles")
def http_list_profiles(
    entity_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.list_profiles(entity_id)


@router.post("/entities/{entity_id}/access/profiles", status_code=201)
def http_create_profile(
    entity_id: str,
    body: ProfileCreate,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.create_profile(
        entity_id,
        key=body.key,
        name=body.name,
        description=body.description,
        columns=[item.model_dump() for item in body.columns],
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.patch("/entities/{entity_id}/access/profiles")
def http_update_profile_matrix(
    entity_id: str,
    body: ProfileMatrixPatch,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.update_profile_matrix(
        entity_id,
        changes=[(c.profile_id, c.attribute_id, c.level) for c in body.changes],
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.post("/entities/{entity_id}/access/profiles/copy", status_code=201)
def http_copy_profile(
    entity_id: str,
    body: ProfileCopy,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    require_access_policy_management(viewer.user, body.source_entity_id)
    return service.copy_profile(
        entity_id,
        source_entity_id=body.source_entity_id,
        source_profile_id=body.source_profile_id,
        key=body.key,
        name=body.name,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.get("/entities/{entity_id}/access/profiles/{profile_id}")
def http_get_profile(
    entity_id: str,
    profile_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.get_profile(entity_id, profile_id)


@router.patch("/entities/{entity_id}/access/profiles/{profile_id}")
def http_update_profile(
    entity_id: str,
    profile_id: str,
    body: ProfilePatch,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.update_profile(
        entity_id,
        profile_id,
        fields=set(body.model_fields_set),
        name=body.name,
        description=body.description,
        columns=(
            [item.model_dump() for item in body.columns]
            if body.columns is not None
            else None
        ),
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.delete("/entities/{entity_id}/access/profiles/{profile_id}", status_code=204)
def http_delete_profile(
    entity_id: str,
    profile_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> Response:
    service.delete_profile(
        entity_id,
        profile_id,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )
    return Response(status_code=204)


@router.get("/entities/{entity_id}/access/grants", response_model=GrantListResponse)
def http_list_grants(
    entity_id: str,
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.list_grants(entity_id, limit=page.limit, offset=page.offset, viewer=viewer)


@router.post(
    "/entities/{entity_id}/access/grants",
    status_code=201,
    response_model=GrantResponse,
)
def http_create_grant(
    entity_id: str,
    body: GrantCreate,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.create_grant(
        entity_id,
        viewer=viewer,
        subject=body.subject.model_dump(),
        profile_id=body.profile_id,
        row_rule=body.row_rule,
        actions=body.actions,
        status=body.status,
        valid_until=body.valid_until,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.get(
    "/entities/{entity_id}/access/grants/{grant_id}",
    response_model=GrantResponse,
)
def http_get_grant(
    entity_id: str,
    grant_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.get_grant(entity_id, grant_id, viewer=viewer)


@router.patch(
    "/entities/{entity_id}/access/grants/{grant_id}",
    response_model=GrantResponse,
)
def http_update_grant(
    entity_id: str,
    grant_id: str,
    body: GrantPatch,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.update_grant(
        entity_id,
        grant_id,
        viewer=viewer,
        fields=set(body.model_fields_set),
        profile_id=body.profile_id,
        row_rule=body.row_rule,
        actions=body.actions,
        status=body.status,
        valid_until=body.valid_until,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.delete("/entities/{entity_id}/access/grants/{grant_id}", status_code=204)
def http_delete_grant(
    entity_id: str,
    grant_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> Response:
    service.delete_grant(
        entity_id,
        grant_id,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )
    return Response(status_code=204)


@router.get("/entities/{entity_id}/access/restrictions")
def http_list_restrictions(
    entity_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.list_restrictions(entity_id, viewer=viewer)


@router.post("/entities/{entity_id}/access/restrictions", status_code=201)
def http_create_restriction(
    entity_id: str,
    body: RestrictionCreate,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.create_restriction(
        entity_id,
        viewer=viewer,
        applies_to=body.applies_to.model_dump(),
        row_rule=body.row_rule,
        deny_columns=body.deny_columns,
        ceilings=[item.model_dump() for item in body.ceilings],
        actions=body.actions,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.get("/entities/{entity_id}/access/restrictions/{restriction_id}")
def http_get_restriction(
    entity_id: str,
    restriction_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.get_restriction(entity_id, restriction_id, viewer=viewer)


@router.patch("/entities/{entity_id}/access/restrictions/{restriction_id}")
def http_update_restriction(
    entity_id: str,
    restriction_id: str,
    body: RestrictionPatch,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.update_restriction(
        entity_id,
        restriction_id,
        viewer=viewer,
        fields=set(body.model_fields_set),
        applies_to=body.applies_to.model_dump() if body.applies_to is not None else None,
        row_rule=body.row_rule,
        deny_columns=body.deny_columns,
        ceilings=(
            [item.model_dump() for item in body.ceilings]
            if body.ceilings is not None
            else None
        ),
        actions=body.actions,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )


@router.delete(
    "/entities/{entity_id}/access/restrictions/{restriction_id}", status_code=204
)
def http_delete_restriction(
    entity_id: str,
    restriction_id: str,
    viewer: Principal = Depends(_access_viewer),
) -> Response:
    service.delete_restriction(
        entity_id,
        restriction_id,
        actor_user_id=viewer.user_id,
        actor_token_id=viewer.actor_token_id,
    )
    return Response(status_code=204)


@router.post("/entities/{entity_id}/access/preview")
def http_preview(
    entity_id: str,
    body: PreviewIn,
    viewer: Principal = Depends(_access_viewer),
) -> dict:
    return service.preview(
        entity_id,
        subject=body.subject.model_dump(),
        narrow=body.narrow.model_dump() if body.narrow is not None else None,
        include_rows=body.include_rows,
        resolve_references=body.resolve_references,
        filters=body.filters,
        limit=body.limit,
        offset=body.offset,
        caller_user_id=viewer.user_id,
        caller_permissions=set(viewer.effective_permissions),
        actor_token_id=viewer.actor_token_id,
    )
