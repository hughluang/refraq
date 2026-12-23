"""Entity Membership HTTP."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from backend.admin.audit import persist_audit_event
from backend.admin.deps import bind_request_principal, get_actor_token_id, get_current_principal
from backend.admin.errors import AuthForbidden
from backend.admin.principal import Principal
from backend.entity.errors import EntityNotFound
from backend.entity.management.authorization import (
    request_permissions,
    resolve_management_capabilities,
)
from backend.entity.management.service import (
    change_membership,
    create_membership,
    delete_membership,
    list_memberships,
)
from backend.entity.management.store import get_entity_membership_store
from backend.entity.schemas.memberships import (
    MembershipCreateIn,
    MembershipListResponse,
    MembershipOut,
    MembershipPatchIn,
    MembershipResponse,
)
from backend.entity.service import _definition, require_entity
from backend.entity.store import get_entity_store

router = APIRouter(dependencies=[Depends(bind_request_principal)], tags=["entity-memberships"])


def _require_view(entity_id: str, viewer: Principal) -> None:
    perms = request_permissions(viewer.user)
    if not (
        "entity:membership_manage" in perms
        or "entity:read" in perms
        or "entity:write" in perms
        or "entity:access_manage" in perms
        or "entity:access_manage_assigned" in perms
        or "entity:write_assigned" in perms
    ):
        raise AuthForbidden()
    entity = get_entity_store().get_entity(entity_id)
    if entity is None:
        raise EntityNotFound()
    caps = resolve_management_capabilities(viewer.user, entity_id)
    if caps.view_memberships:
        return
    visible, _physical, _names = _definition(viewer.user, entity_id)
    if not visible:
        raise EntityNotFound()
    raise AuthForbidden()


def _audit_source(viewer: Principal, subject_type: str, subject_id: str) -> str:
    if subject_type == "user" and subject_id == viewer.user.id:
        return "self"
    if subject_type == "role" and subject_id in viewer.user.role_ids:
        return "self"
    return "assignment"


@router.get("/entities/{entity_id}/memberships", response_model=MembershipListResponse)
def http_list_memberships(
    entity_id: str,
    viewer: Principal = Depends(get_current_principal),
) -> MembershipListResponse:
    _require_view(entity_id, viewer)
    items = list_memberships(entity_id, viewer=viewer)
    return MembershipListResponse(
        items=[MembershipOut.model_validate(item) for item in items]
    )


@router.post(
    "/entities/{entity_id}/memberships",
    response_model=MembershipResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_create_membership(
    entity_id: str,
    body: MembershipCreateIn,
    viewer: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> MembershipResponse:
    viewer.require("entity:membership_manage")
    require_entity(entity_id)
    membership = create_membership(
        entity_id=entity_id,
        subject_type=body.subject.type,
        subject_id=body.subject.id,
        capabilities=list(body.capabilities),
        viewer=viewer,
    )
    persist_audit_event(
        actor_user_id=viewer.user.id,
        actor_token_id=actor_token_id,
        resource_type="entity_membership",
        resource_id=str(membership["id"]),
        action="entity_membership.create",
        result="success",
        detail={
            "entity_id": entity_id,
            "subject": {"type": body.subject.type, "id": body.subject.id},
            "old_capabilities": None,
            "new_capabilities": membership["capabilities"],
            "source": _audit_source(viewer, body.subject.type, body.subject.id),
        },
    )
    return MembershipResponse(membership=MembershipOut.model_validate(membership))


@router.patch(
    "/entities/{entity_id}/memberships/{membership_id}",
    response_model=MembershipResponse,
)
def http_patch_membership(
    entity_id: str,
    membership_id: str,
    body: MembershipPatchIn,
    viewer: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> MembershipResponse:
    viewer.require("entity:membership_manage")
    require_entity(entity_id)
    current = get_entity_membership_store().get(membership_id)
    old = None if current is None else list(current.capabilities())
    membership = change_membership(
        entity_id=entity_id,
        membership_id=membership_id,
        capabilities=list(body.capabilities),
        viewer=viewer,
    )
    persist_audit_event(
        actor_user_id=viewer.user.id,
        actor_token_id=actor_token_id,
        resource_type="entity_membership",
        resource_id=membership_id,
        action="entity_membership.update",
        result="success",
        detail={
            "entity_id": entity_id,
            "subject": {
                "type": membership["subject"]["type"],  # type: ignore[index]
                "id": membership["subject"]["id"],  # type: ignore[index]
            },
            "old_capabilities": old,
            "new_capabilities": membership["capabilities"],
            "source": "assignment",
        },
    )
    return MembershipResponse(membership=MembershipOut.model_validate(membership))


@router.delete(
    "/entities/{entity_id}/memberships/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def http_delete_membership(
    entity_id: str,
    membership_id: str,
    viewer: Principal = Depends(get_current_principal),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response:
    viewer.require("entity:membership_manage")
    require_entity(entity_id)
    deleted = delete_membership(entity_id=entity_id, membership_id=membership_id)
    persist_audit_event(
        actor_user_id=viewer.user.id,
        actor_token_id=actor_token_id,
        resource_type="entity_membership",
        resource_id=membership_id,
        action="entity_membership.delete",
        result="success",
        detail={
            "entity_id": entity_id,
            "subject": {"type": deleted.subject_type, "id": deleted.subject_id},
            "old_capabilities": list(deleted.capabilities()),
            "new_capabilities": None,
            "source": "assignment",
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
