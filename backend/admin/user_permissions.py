"""Unified User Role set and effective Permission resolution."""

from __future__ import annotations

from backend.admin.errors import RoleNotFound
from backend.admin.permissions import ALL_PERMISSIONS
from backend.admin.role_store import RoleRecord, RoleStore
from backend.admin.roles import SUPER_ADMIN_KEY, effective_permissions
from backend.admin.user_store import UserRecord, normalize_role_ids

__all__ = [
    "load_user_roles",
    "permission_sources",
    "user_effective_permissions",
]


def load_user_roles(user: UserRecord, roles: RoleStore) -> tuple[RoleRecord, ...]:
    wanted = normalize_role_ids(user.role_ids)
    found = roles.get_by_ids(wanted)
    missing = [role_id for role_id in wanted if role_id not in found]
    if missing:
        raise RoleNotFound()
    loaded = [found[role_id] for role_id in wanted]
    loaded.sort(key=lambda role: (role.key, role.id))
    return tuple(loaded)


def user_effective_permissions(user: UserRecord, roles: RoleStore) -> list[str]:
    assigned = load_user_roles(user, roles)
    if any(role.key == SUPER_ADMIN_KEY for role in assigned):
        return list(ALL_PERMISSIONS)
    held: set[str] = set()
    for role in assigned:
        held.update(effective_permissions(role))
    return [key for key in ALL_PERMISSIONS if key in held]


def permission_sources(
    user: UserRecord, roles: RoleStore
) -> list[dict[str, object]]:
    assigned = load_user_roles(user, roles)
    sources: dict[str, list[str]] = {key: [] for key in ALL_PERMISSIONS}
    super_ids = [role.id for role in assigned if role.key == SUPER_ADMIN_KEY]
    if super_ids:
        for key in ALL_PERMISSIONS:
            sources[key] = list(super_ids)
    else:
        for role in assigned:
            for key in effective_permissions(role):
                if role.id not in sources[key]:
                    sources[key].append(role.id)
    items: list[dict[str, object]] = []
    for key in ALL_PERMISSIONS:
        role_ids = sources[key]
        if role_ids:
            items.append({"permission": key, "role_ids": role_ids})
    return items
