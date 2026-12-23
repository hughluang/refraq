"""Dictionary HTTP router."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status

from backend.admin.deps import (
    bind_request_principal,
    get_actor_token_id,
    get_current_principal,
    require_permission,
)
from backend.admin.errors import AuthForbidden
from backend.admin.principal import Principal
from backend.admin.user_store import UserRecord
from backend.core.pagination import ENTITY_LIST, PageParams, page_params
from backend.entity.dictionaries.service import (
    create_dictionary,
    delete_dictionary,
    dictionary_option,
    get_dictionary,
    list_dictionaries,
    update_dictionary,
)
from backend.entity.management.authorization import can_create_entity
from backend.entity.schemas.dictionaries import (
    DictionaryCreateRequest,
    DictionaryListResponse,
    DictionaryOption,
    DictionaryOptions,
    DictionaryOut,
    DictionaryPatchRequest,
    DictionaryReceipt,
    DictionaryResponse,
    DictionaryWriteResponse,
)
from backend.entity.service import require_definition_on

router = APIRouter(
    tags=["dictionaries"], dependencies=[Depends(bind_request_principal)]
)


@router.get("/dictionary-options", response_model=DictionaryOptions)
def dictionary_options(
    purpose: Literal["entity", "subject"],
    entity_id: str | None = None,
    dictionary_id: str | None = None,
    q: str | None = Query(default=None),
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    principal: Principal = Depends(get_current_principal),
) -> DictionaryOptions:
    if purpose == "subject":
        principal.require("users:write")
    elif entity_id:
        require_definition_on(principal.user, entity_id)
    elif not can_create_entity(principal.user):
        raise AuthForbidden()
    if dictionary_id:
        # Resolve an existing binding even after the dictionary is deprecated.
        items, total = [dictionary_option(dictionary_id)], 1
    else:
        items, total = list_dictionaries(
            q=q, statuses=["available"], limit=page.limit, offset=page.offset
        )
    return DictionaryOptions(
        items=[DictionaryOption.model_validate(item) for item in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


def _write_response(payload: dict, principal: Principal) -> DictionaryWriteResponse:
    if "dictionary:read" not in principal.effective_permissions:
        return DictionaryWriteResponse(dictionary=DictionaryReceipt(id=payload["id"]))
    return DictionaryWriteResponse(dictionary=DictionaryOut.model_validate(payload))


@router.get("/dictionaries", response_model=DictionaryListResponse)
def http_list_dictionaries(
    q: str | None = Query(default=None),
    status: list[Literal["available", "deprecated"]] | None = Query(default=None),
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    _: UserRecord = Depends(require_permission("dictionary:read")),
) -> DictionaryListResponse:
    items, total = list_dictionaries(
        q=q, statuses=status, limit=page.limit, offset=page.offset
    )
    return DictionaryListResponse(
        items=[DictionaryOut.model_validate(item) for item in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/dictionaries",
    response_model=DictionaryWriteResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_create_dictionary(
    body: DictionaryCreateRequest,
    user: UserRecord = Depends(require_permission("dictionary:write")),
    principal: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DictionaryWriteResponse:
    payload = create_dictionary(
        name=body.name,
        display_name=body.display_name,
        description=body.description,
        entries=[item.model_dump() for item in body.entries],
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        viewer=principal,
    )
    return _write_response(payload, principal)


@router.get("/dictionaries/{dictionary_id}", response_model=DictionaryResponse)
def http_get_dictionary(
    dictionary_id: str,
    _: UserRecord = Depends(require_permission("dictionary:read")),
    principal: Principal = Depends(get_current_principal),
) -> DictionaryResponse:
    payload = get_dictionary(dictionary_id, principal)
    return DictionaryResponse(dictionary=DictionaryOut.model_validate(payload))


@router.patch("/dictionaries/{dictionary_id}", response_model=DictionaryWriteResponse)
def http_patch_dictionary(
    dictionary_id: str,
    body: DictionaryPatchRequest,
    user: UserRecord = Depends(require_permission("dictionary:write")),
    principal: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DictionaryWriteResponse:
    entries = (
        [item.model_dump() for item in body.entries]
        if body.entries is not None
        else None
    )
    payload = update_dictionary(
        dictionary_id,
        display_name=body.display_name,
        description=body.description,
        description_set="description" in body.model_fields_set,
        deprecated=body.deprecated,
        entries=entries,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        viewer=principal,
    )
    return _write_response(payload, principal)


@router.delete(
    "/dictionaries/{dictionary_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def http_delete_dictionary(
    dictionary_id: str,
    user: UserRecord = Depends(require_permission("dictionary:write")),
    principal: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response:
    delete_dictionary(
        dictionary_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        viewer=principal,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
