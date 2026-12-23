"""Helpers to build API user payloads from store records."""

from __future__ import annotations

from backend.admin.role_store import RoleStore
from backend.admin.schemas.auth import CurrentUser, RoleRef
from backend.admin.schemas.user import UserSummary
from backend.admin.user_permissions import load_user_roles, user_effective_permissions
from backend.admin.user_store import UserRecord


def _role_refs(user: UserRecord, roles: RoleStore) -> list[RoleRef]:
    assigned = load_user_roles(user, roles)
    return [RoleRef(id=role.id, key=role.key, name=role.name) for role in assigned]


def build_current_user(user: UserRecord, roles: RoleStore) -> CurrentUser:
    return CurrentUser(
        id=user.id,
        account=user.account,
        display_name=user.display_name,
        email=user.email,
        locale=user.locale,
        display_timezone=user.display_timezone,
        roles=_role_refs(user, roles),
        roles_revision=user.roles_revision,
        permissions=user_effective_permissions(user, roles),
        identity_source=user.identity_source,
    )


def build_user_summary(user: UserRecord, roles: RoleStore) -> UserSummary:
    return UserSummary(
        id=user.id,
        account=user.account,
        display_name=user.display_name,
        email=user.email,
        locale=user.locale,
        display_timezone=user.display_timezone,
        roles=_role_refs(user, roles),
        roles_revision=user.roles_revision,
        status=user.status,
        identity_source=user.identity_source,
        last_login_at=user.last_login_at,
    )
