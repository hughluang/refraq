"""Entity Data API HTTP routers (POST verbs by table_name)."""

from __future__ import annotations

from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.admin.deps import (
    bind_resource_surface,
    get_actor_token_id,
    get_current_user,
    require_permission,
)
from backend.admin.principal import ResourceSurface
from backend.admin.user_store import UserRecord
from backend.core.admission import await_cancellable
from backend.core.read_gate import bind_reader_actor, reset_reader_actor
from backend.entity.data.deadline import begin_request_deadline, end_request_deadline
from backend.entity.parameters import entity_request_budget_ms
from backend.entity.access.actor_token import actor_token
from backend.entity.data import service as data_service
from backend.entity.errors import EntityRequestInvalid
from backend.entity.schemas.data import (
    DictionaryCodesRequest,
    DictionaryCodesResponse,
    EntityDataDomainsRequest,
    EntityDataDomainsResponse,
    EntityDataEntitiesRequest,
    EntityDataEntitiesResponse,
    EntityDataGetRequest,
    EntityDataQueryRequest,
    EntityDataSchemaRequest,
    EntityDataSchemaResponse,
)


def _request_body_openapi(model: type[BaseModel]) -> dict[str, Any]:
    """Expose request body schema in OpenAPI while keeping auth-first validation."""
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": model.model_json_schema(),
                }
            },
        }
    }


async def _bind_actor_token(
    request: Request,
    _user: UserRecord = Depends(get_current_user),
) -> AsyncIterator[None]:
    """Carry the request PAT id into data-plane access-log writers."""
    with actor_token(get_actor_token_id(request)):
        yield


router = APIRouter(
    prefix="/data/v1",
    tags=["entity-data"],
    dependencies=[
        Depends(bind_resource_surface(ResourceSurface.DATA_API)),
        Depends(_bind_actor_token),
    ],
)


async def _run(user: UserRecord, fn: Any, *args: Any) -> Any:
    """Interactive entity work: deadline, caller share, cancel on disconnect."""
    deadline = begin_request_deadline(entity_request_budget_ms())
    actor = bind_reader_actor(user.id)
    try:
        return await await_cancellable(lambda: fn(*args))
    finally:
        reset_reader_actor(actor)
        end_request_deadline(deadline)


async def _json_object(request: Request) -> dict[str, Any]:
    """Parse the body only after the route's auth dependency has succeeded."""
    try:
        body = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise EntityRequestInvalid("Request validation failed") from exc
    if body is None or not isinstance(body, dict):
        raise EntityRequestInvalid("Request body must be a JSON object")
    return body


@router.post(
    "/domains",
    response_model=EntityDataDomainsResponse,
    openapi_extra=_request_body_openapi(EntityDataDomainsRequest),
)
async def http_entity_data_domains(
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.list_readable_domains, body, user)


@router.post(
    "/entities",
    response_model=EntityDataEntitiesResponse,
    openapi_extra=_request_body_openapi(EntityDataEntitiesRequest),
)
async def http_entity_data_entities(
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.list_readable_entities, body, user)


@router.post(
    "/entities/{table_name}/schema",
    response_model=EntityDataSchemaResponse,
    response_model_exclude_unset=True,
    openapi_extra=_request_body_openapi(EntityDataSchemaRequest),
)
async def http_schema(
    table_name: str,
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.schema_for, table_name, body, user)


@router.post(
    "/entities/{table_name}/dictionary-codes",
    response_model=DictionaryCodesResponse,
    openapi_extra=_request_body_openapi(DictionaryCodesRequest),
)
async def http_dictionary_codes(
    table_name: str,
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(
        user, data_service.dictionary_codes_for, table_name, body, user
    )


@router.post(
    "/entities/{table_name}/create",
    status_code=status.HTTP_201_CREATED,
)
async def http_create(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> dict[str, Any]:
    body = await _json_object(request)
    row = await _run(user, data_service.create_row, table_name, body, user)
    return {"row": row}


@router.post(
    "/entities/{table_name}/create-many",
    status_code=status.HTTP_201_CREATED,
)
async def http_create_many(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> dict[str, Any]:
    body = await _json_object(request)
    rows = await _run(user, data_service.create_many_rows, table_name, body, user)
    return {"rows": rows}


@router.post(
    "/entities/{table_name}/get",
    openapi_extra=_request_body_openapi(EntityDataGetRequest),
)
async def http_get(
    table_name: str,
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.get_row_response, table_name, body, user)


@router.post("/entities/{table_name}/update")
async def http_update(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> dict[str, Any]:
    body = await _json_object(request)
    row = await _run(user, data_service.update_row, table_name, body, user)
    return {"row": row}


@router.post(
    "/entities/{table_name}/delete",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def http_delete(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> Response:
    body = await _json_object(request)
    await _run(user, data_service.delete_row, table_name, body, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/entities/{table_name}/query",
    openapi_extra=_request_body_openapi(EntityDataQueryRequest),
)
async def http_query(
    table_name: str,
    request: Request,
    user: UserRecord = Depends(require_permission("entity:data_read")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.query_rows, table_name, body, user)


@router.post("/entities/{table_name}/update-where")
async def http_update_where(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.update_where_rows, table_name, body, user)


@router.post("/entities/{table_name}/delete-where")
async def http_delete_where(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> dict[str, Any]:
    body = await _json_object(request)
    return await _run(user, data_service.delete_where_rows, table_name, body, user)


@router.post("/entities/{table_name}/upsert")
async def http_upsert(
    table_name: str,
    request: Request,
    _read: UserRecord = Depends(require_permission("entity:data_read")),
    user: UserRecord = Depends(require_permission("entity:data_write")),
) -> JSONResponse:
    body = await _json_object(request)
    row, created = await _run(user, data_service.upsert_one, table_name, body, user)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content={"row": row},
    )
