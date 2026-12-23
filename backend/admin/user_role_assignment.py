"""Atomic User Role assignment, preview, and last-admin protection."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy.orm import Session

from backend.admin.audit import persist_audit_event
from backend.admin.errors import (
    RoleNotFound,
    UserInvalidRole,
    UserLastLocalSuperAdmin,
    UserNotFound,
    UserRolesInvalid,
    UserRolesRevisionConflict,
    UserSystemImmutable,
)
from backend.admin.permissions import ALL_PERMISSIONS, BY_KEY, GRANTING_PERMISSIONS
from backend.admin.role_store import RoleStore
from backend.admin.roles import SUPER_ADMIN_KEY, effective_permissions, is_last_local_active_super_admin
from backend.admin.user_permissions import (
    permission_sources,
    user_effective_permissions,
)
from backend.admin.user_store import UserRecord, UserStore, normalize_role_ids
from backend.core.config import get_settings
from backend.core.db import session_scope

EntityManagementRead = Callable[..., dict[str, Any]]
SourceAccessRead = Callable[..., list[dict[str, Any]]]
AccessPolicyRead = Callable[..., dict[str, Any]]


@dataclass(frozen=True, slots=True)
class AssignmentPreviewReaders:
    entity_management: EntityManagementRead
    source_access: SourceAccessRead
    access_policy: AccessPolicyRead


@dataclass(frozen=True, slots=True)
class AssignmentTarget:
    user_id: str
    base_revision: int
    role_ids: tuple[str, ...]


def require_roles_exist(role_ids: Iterable[str], roles: RoleStore) -> tuple[str, ...]:
    wanted = normalize_role_ids(role_ids)
    found = roles.get_by_ids(wanted)
    missing = [role_id for role_id in wanted if role_id not in found]
    if missing:
        raise UserInvalidRole()
    return wanted


def _system_guard(user: UserRecord) -> None:
    if user.identity_source == "system":
        raise UserSystemImmutable()


def _validate_target(
    user: UserRecord,
    target: AssignmentTarget,
    users: UserStore,
    roles: RoleStore,
) -> None:
    _system_guard(user)
    if user.roles_revision != target.base_revision:
        raise UserRolesRevisionConflict()
    wanted = require_roles_exist(target.role_ids, roles)
    if _would_drop_last_super_admin(user, wanted, users, roles):
        raise UserLastLocalSuperAdmin()


def _would_drop_last_super_admin(
    user: UserRecord,
    next_role_ids: tuple[str, ...],
    users: UserStore,
    roles: RoleStore,
) -> bool:
    if not is_last_local_active_super_admin(user, users, roles):
        return False
    assigned = roles.get_by_ids(next_role_ids)
    return not any(role.key == SUPER_ADMIN_KEY for role in assigned.values())


def _high_impact(permissions: Iterable[str]) -> list[str]:
    held = set(permissions)
    flags = [
        key
        for key in held
        if (item := BY_KEY.get(key)) is not None and (item.privileged or item.data_access)
    ]
    combos: list[str] = []
    if "entity:membership_manage" in held and "entity:write_assigned" in held:
        combos.append("entity:membership_manage+entity:write_assigned")
    if "entity:membership_manage" in held and "entity:access_manage_assigned" in held:
        combos.append("entity:membership_manage+entity:access_manage_assigned")
    if "users:write" in held and "roles:write" in held:
        combos.append("users:write+roles:write")
    if GRANTING_PERMISSIONS.intersection(held):
        combos.extend(sorted(GRANTING_PERMISSIONS.intersection(held)))
    return sorted(set(flags) | set(combos))


def _entity_capability_combos(snapshot: dict[str, Any] | None) -> list[str]:
    if not snapshot:
        return []
    found: list[str] = []
    for item in snapshot.get("items") or []:
        caps = set(item.get("effective_capabilities") or [])
        if "definition" in caps and "access_policy" in caps:
            found.append(f"entity:{item.get('entity_id')}:definition+access_policy")
    return found


def _audit_assignment(
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
    user: UserRecord,
    before: tuple[str, ...],
    after: tuple[str, ...],
    previous_revision: int,
    revision: int,
    action: str,
    batch_id: str | None,
    session: Session | None,
) -> None:
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="user",
        resource_id=user.id,
        action=action,
        result="success",
        detail={
            "previous_role_ids": list(before),
            "role_ids": list(after),
            "added": [role_id for role_id in after if role_id not in before],
            "removed": [role_id for role_id in before if role_id not in after],
            "previous_revision": previous_revision,
            "roles_revision": revision,
            "batch_id": batch_id,
        },
        session=session,
    )


def _apply_one(
    *,
    users: UserStore,
    roles: RoleStore,
    target: AssignmentTarget,
    assigned_by: str | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
    action: str,
    batch_id: str | None,
    session: Session | None,
) -> UserRecord:
    user = users.get_by_id(target.user_id, session=session)
    if user is None:
        raise UserNotFound()
    _validate_target(user, target, users, roles)
    wanted = require_roles_exist(target.role_ids, roles)
    before = normalize_role_ids(user.role_ids)
    if before == wanted:
        return user
    previous_revision = user.roles_revision
    updated = users.replace_roles(
        user.id, wanted, assigned_by=assigned_by, session=session
    )
    if updated is None:
        raise UserNotFound()
    _audit_assignment(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        user=updated,
        before=before,
        after=normalize_role_ids(updated.role_ids),
        previous_revision=previous_revision,
        revision=updated.roles_revision,
        action=action,
        batch_id=batch_id,
        session=session,
    )
    return updated


def replace_user_roles(
    user_id: str,
    role_ids: Iterable[str],
    *,
    base_revision: int,
    actor_user_id: str | None,
    actor_token_id: str | None,
    users: UserStore,
    roles: RoleStore,
) -> UserRecord:
    user_store = users
    role_store = roles
    target = AssignmentTarget(
        user_id=user_id,
        base_revision=base_revision,
        role_ids=normalize_role_ids(role_ids),
    )
    if get_settings().store_backend == "memory":
        return _apply_one(
            users=user_store,
            roles=role_store,
            target=target,
            assigned_by=actor_user_id,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            action="user.roles_replace",
            batch_id=None,
            session=None,
        )
    with session_scope() as session:
        user_store.lock_users([user_id], session)
        return _apply_one(
            users=user_store,
            roles=role_store,
            target=target,
            assigned_by=actor_user_id,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            action="user.roles_replace",
            batch_id=None,
            session=session,
        )


def patch_user_roles(
    targets: Sequence[tuple[str, int]],
    *,
    add_role_ids: Iterable[str],
    remove_role_ids: Iterable[str],
    actor_user_id: str | None,
    actor_token_id: str | None,
    users: UserStore,
    roles: RoleStore,
) -> list[UserRecord]:
    add = set(normalize_role_ids(add_role_ids))
    remove = set(normalize_role_ids(remove_role_ids))
    if add & remove:
        raise UserRolesInvalid("A Role cannot be added and removed in the same request")
    if not targets:
        raise UserRolesInvalid("At least one User is required")
    if len(targets) > 200:
        raise UserRolesInvalid("At most 200 Users can be updated")
    user_store = users
    role_store = roles
    require_roles_exist(add | remove, role_store)
    planned: list[AssignmentTarget] = []
    seen: set[str] = set()
    for user_id, base_revision in targets:
        if user_id in seen:
            raise UserRolesInvalid("Duplicate User in assignment batch")
        seen.add(user_id)
        user = user_store.get_by_id(user_id)
        if user is None:
            raise UserNotFound()
        next_ids = tuple(sorted((set(user.role_ids) | add) - remove))
        target = AssignmentTarget(
            user_id=user_id,
            base_revision=base_revision,
            role_ids=next_ids,
        )
        _validate_target(user, target, user_store, role_store)
        planned.append(target)
    batch_id = f"batch_{uuid.uuid4().hex[:12]}"

    def apply_all(session: Session | None) -> list[UserRecord]:
        if session is not None:
            user_store.lock_users([item.user_id for item in planned], session)
        return [
            _apply_one(
                users=user_store,
                roles=role_store,
                target=item,
                assigned_by=actor_user_id,
                actor_user_id=actor_user_id,
                actor_token_id=actor_token_id,
                action="user.roles_patch",
                batch_id=batch_id,
                session=session,
            )
            for item in planned
        ]

    if get_settings().store_backend == "memory":
        snapshot = {
            item.user_id: (
                replace(record) if (record := user_store.get_by_id(item.user_id)) else None
            )
            for item in planned
        }
        try:
            return apply_all(None)
        except Exception:
            for user_id, record in snapshot.items():
                if record is not None:
                    current = user_store.get_by_id(user_id)
                    if current is not None:
                        user_store.replace_roles(user_id, record.role_ids)
                        restored = user_store.get_by_id(user_id)
                        if restored is not None:
                            restored.roles_revision = record.roles_revision
            raise
    with session_scope() as session:
        return apply_all(session)


def _range_snapshot(
    user_id: str,
    role_ids: tuple[str, ...],
    *,
    actor_permissions: set[str],
    readers: AssignmentPreviewReaders,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if "entity:membership_manage" in actor_permissions:
        payload["entity_management"] = readers.entity_management(
            user_id, role_ids=role_ids
        )
    else:
        payload["entity_management"] = {"hidden": True}
    payload["source_access"] = readers.source_access(user_id, role_ids=role_ids)
    if actor_permissions.intersection(
        {"entity:access_manage", "entity:access_manage_assigned"}
    ):
        payload["access_policy"] = readers.access_policy(user_id, role_ids=role_ids)
    else:
        payload["access_policy"] = {"hidden": True}
    return payload


def _id_set(items: Iterable[dict[str, Any]], key: str) -> set[str]:
    return {str(item[key]) for item in items if key in item}


def preview_assignments(
    planned: Sequence[AssignmentTarget],
    *,
    actor: UserRecord,
    users: UserStore,
    roles: RoleStore,
    readers: AssignmentPreviewReaders,
) -> dict[str, Any]:
    user_store = users
    role_store = roles
    items: list[dict[str, Any]] = []
    for target in planned:
        user = user_store.get_by_id(target.user_id)
        if user is None:
            raise UserNotFound()
        _system_guard(user)
        wanted = require_roles_exist(target.role_ids, role_store)
        before_perms = set(user_effective_permissions(user, role_store))
        simulated = replace(user, role_ids=wanted)
        after_perms = set(user_effective_permissions(simulated, role_store))
        gained = [key for key in after_perms - before_perms]
        lost = [key for key in before_perms - after_perms]
        remaining = {
            item["permission"]: item["role_ids"]
            for item in permission_sources(simulated, role_store)
        }
        actor_perms = set(user_effective_permissions(actor, role_store))
        before_roles = normalize_role_ids(user.role_ids)
        range_before = _range_snapshot(
            user.id, before_roles, actor_permissions=actor_perms, readers=readers
        )
        range_after = _range_snapshot(
            user.id, wanted, actor_permissions=actor_perms, readers=readers
        )
        access_before = range_before.get("access_policy") or {}
        access_after = range_after.get("access_policy") or {}
        grants_before = access_before.get("grants") or []
        grants_after = access_after.get("grants") or []
        restrictions_before = access_before.get("restrictions") or []
        restrictions_after = access_after.get("restrictions") or []
        hidden_access = bool(access_before.get("hidden") or access_after.get("hidden"))
        actor_risk = actor.id == user.id and (
            ("console:access" in before_perms and "console:access" not in after_perms)
            or ("users:write" in before_perms and "users:write" not in after_perms)
            or ("roles:write" in before_perms and "roles:write" not in after_perms)
        )
        high_impact = _high_impact(after_perms)
        high_impact.extend(
            _entity_capability_combos(range_after.get("entity_management"))
        )
        assigned_after = role_store.get_by_ids(wanted)
        if any(role.key == SUPER_ADMIN_KEY for role in assigned_after.values()):
            high_impact.append("super_admin")
        items.append(
            {
                "user_id": user.id,
                "roles_before": list(before_roles),
                "roles_after": list(wanted),
                "permissions_gained": sorted(gained),
                "permissions_lost": sorted(lost),
                "remaining_sources": remaining,
                "high_impact": sorted(set(high_impact)),
                "console_access_before": "console:access" in before_perms,
                "console_access_after": "console:access" in after_perms,
                "pat_may_gain": bool(gained),
                "actor_self_risk": actor_risk,
                "range_before": range_before,
                "range_after": range_after,
                "grants_gained": []
                if hidden_access
                else sorted(_id_set(grants_after, "grant_id") - _id_set(grants_before, "grant_id")),
                "grants_lost": []
                if hidden_access
                else sorted(_id_set(grants_before, "grant_id") - _id_set(grants_after, "grant_id")),
                "restrictions_gained": []
                if hidden_access
                else sorted(
                    _id_set(restrictions_after, "restriction_id")
                    - _id_set(restrictions_before, "restriction_id")
                ),
                "restrictions_lost": []
                if hidden_access
                else sorted(
                    _id_set(restrictions_before, "restriction_id")
                    - _id_set(restrictions_after, "restriction_id")
                ),
                "restriction_exemptions": []
                if hidden_access
                else [
                    item["restriction_id"]
                    for item in restrictions_before
                    if item.get("exemption")
                    and item["restriction_id"]
                    not in _id_set(restrictions_after, "restriction_id")
                ],
            }
        )
    return {"items": items}


def preview_role_definition(
    role_id: str,
    permissions: Sequence[str],
    *,
    actor: UserRecord,
    users: UserStore,
    roles: RoleStore,
) -> dict[str, Any]:
    """Analyze holder unions after a Role permission change without writing."""
    user_store = users
    role_store = roles
    role = role_store.get_by_id(role_id)
    if role is None:
        raise RoleNotFound()
    holder_ids = user_store.list_user_ids_for_role(role_id)
    high_impact: set[str] = set()
    actor_self_risk = False
    for user_id in holder_ids:
        user = user_store.get_by_id(user_id)
        if user is None:
            raise UserNotFound()
        held: set[str] = set()
        assigned = role_store.get_by_ids(user.role_ids)
        super_admin = False
        for assigned_role in assigned.values():
            if assigned_role.id == role_id:
                if assigned_role.key == SUPER_ADMIN_KEY:
                    super_admin = True
                else:
                    held.update(permissions)
            elif assigned_role.key == SUPER_ADMIN_KEY:
                super_admin = True
            else:
                held.update(effective_permissions(assigned_role))
        if super_admin:
            held = set(ALL_PERMISSIONS)
        high_impact.update(_high_impact(held))
        if actor.id == user.id:
            before = set(user_effective_permissions(user, role_store))
            actor_self_risk = (
                ("console:access" in before and "console:access" not in held)
                or ("roles:read" in before and "roles:read" not in held)
                or ("roles:write" in before and "roles:write" not in held)
            )
    return {
        "user_count": len(holder_ids),
        "high_impact": sorted(high_impact),
        "actor_self_risk": actor_self_risk,
    }


def plan_patch(
    targets: Sequence[tuple[str, int]],
    *,
    add_role_ids: Iterable[str],
    remove_role_ids: Iterable[str],
    users: UserStore,
) -> list[AssignmentTarget]:
    user_store = users
    add = set(normalize_role_ids(add_role_ids))
    remove = set(normalize_role_ids(remove_role_ids))
    if add & remove:
        raise UserRolesInvalid("A Role cannot be added and removed in the same request")
    planned: list[AssignmentTarget] = []
    for user_id, base_revision in targets:
        user = user_store.get_by_id(user_id)
        if user is None:
            raise UserNotFound()
        planned.append(
            AssignmentTarget(
                user_id=user_id,
                base_revision=base_revision,
                role_ids=tuple(sorted((set(user.role_ids) | add) - remove)),
            )
        )
    return planned
