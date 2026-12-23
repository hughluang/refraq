"""Role domain: System Role ensure, Site Bootstrap seed, and write invariants."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import replace

from sqlalchemy.orm import Session

from backend.admin.audit import persist_audit_event
from backend.admin.errors import (
    PermissionCatalogChanged,
    RoleInUse,
    RoleInvalidKey,
    RoleKeyDuplicate,
    RoleLocked,
    RoleNotFound,
    RoleRevisionConflict,
)
from backend.admin.permissions import (
    ALL_PERMISSIONS,
    CATALOG_REVISION,
    normalize_permissions,
)
from backend.admin.role_store import RoleAudit, RoleRecord, RoleStore
from backend.admin.user_store import UserRecord, UserStore

RoleUpdateValidator = Callable[[RoleRecord], None]

ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
SUPER_ADMIN_KEY = "super_admin"
SUPER_ADMIN_ID = "role_super_admin"
SUPER_ADMIN_NAME = "Super Admin"
OPERATOR_KEY = "operator"
OPERATOR_ID = "role_operator"
OPERATOR_NAME = "Operator"
OPERATOR_DEFAULT_PERMISSIONS: tuple[str, ...] = ("console:access", "dashboard:read")


def is_last_local_active_super_admin(
    user: UserRecord, users: UserStore, roles: RoleStore
) -> bool:
    """True when this User is the only active local holder of the System Role."""
    if user.identity_source != "local" or user.status != "active":
        return False
    assigned = roles.get_by_ids(user.role_ids)
    super_role = next(
        (role for role in assigned.values() if role.key == SUPER_ADMIN_KEY), None
    )
    if super_role is None:
        return False
    return users.count_local_active_with_role(super_role.id) <= 1


def effective_permissions(role: RoleRecord) -> list[str]:
    """Project authoritative permissions for a Role (ADR 0019).

    System Role `super_admin` is definitional full catalog; stored list is ignored.
    """
    if role.key == SUPER_ADMIN_KEY:
        return list(ALL_PERMISSIONS)
    return list(role.permissions)


def ensure_system_role(roles: RoleStore) -> RoleRecord:
    """Ensure the locked System Role `super_admin` identity row exists.

    Idempotent. Safe to re-run. Does not touch `permissions`, `operator`, or custom roles.
    """
    existing = roles.get_by_key(SUPER_ADMIN_KEY)
    if existing is None:
        record = RoleRecord(
            id=SUPER_ADMIN_ID,
            key=SUPER_ADMIN_KEY,
            name=SUPER_ADMIN_NAME,
            permissions=[],
            locked=True,
        )
        roles.insert(record)
        return record
    existing.name = SUPER_ADMIN_NAME
    existing.locked = True
    roles.save(existing)
    return existing


def seed_roles(roles: RoleStore) -> None:
    """Site Bootstrap: insert seed roles only when the store is empty."""
    if roles.count() > 0:
        return
    roles.insert(
        RoleRecord(
            id=SUPER_ADMIN_ID,
            key=SUPER_ADMIN_KEY,
            name=SUPER_ADMIN_NAME,
            permissions=[],
            locked=True,
        )
    )
    roles.insert(
        RoleRecord(
            id=OPERATOR_ID,
            key=OPERATOR_KEY,
            name=OPERATOR_NAME,
            permissions=list(OPERATOR_DEFAULT_PERMISSIONS),
            locked=False,
        )
    )


def check_catalog(revision: str) -> None:
    if revision != CATALOG_REVISION:
        raise PermissionCatalogChanged()


def _audit(user_id: str | None, token_id: str | None) -> RoleAudit:
    def write(
        before: RoleRecord | None, after: RoleRecord | None, session: Session | None
    ) -> None:
        record = after or before
        assert record is not None
        action = "create" if before is None else "delete" if after is None else "update"
        old = before.permissions if before else []
        new = after.permissions if after else []
        persist_audit_event(
            session=session,
            actor_user_id=user_id,
            actor_token_id=token_id,
            resource_type="role",
            resource_id=record.id,
            action=f"role.{action}",
            result="success",
            detail={
                "key": record.key,
                "catalog_revision": CATALOG_REVISION,
                "previous_revision": before.revision if before else None,
                "revision": after.revision if after else None,
                "previous_name": before.name if before else None,
                "name": after.name if after else None,
                "added": [key for key in new if key not in old],
                "removed": [key for key in old if key not in new],
            },
        )

    return write


def create_role(
    roles: RoleStore,
    *,
    key: str,
    name: str,
    permissions: list[str],
    actor_user_id: str | None = None,
    actor_token_id: str | None = None,
) -> RoleRecord:
    if not ROLE_KEY_RE.match(key):
        raise RoleInvalidKey()
    record = RoleRecord(
        id=f"role_{uuid.uuid4().hex[:12]}",
        key=key,
        name=name,
        permissions=normalize_permissions(permissions),
    )

    def create(existing: RoleRecord | None) -> RoleRecord:
        if existing:
            raise RoleKeyDuplicate()
        return record

    roles.commit_change(record.id, create, _audit(actor_user_id, actor_token_id))
    return record


def _editable(record: RoleRecord | None, base_revision: int) -> RoleRecord:
    if record is None:
        raise RoleNotFound()
    if record.locked:
        raise RoleLocked()
    if base_revision != record.revision:
        raise RoleRevisionConflict()
    return record


def update_role(
    roles: RoleStore,
    role_id: str,
    *,
    base_revision: int,
    name: str | None,
    permissions: list[str] | None,
    validate: RoleUpdateValidator,
    actor_user_id: str,
    actor_token_id: str | None,
) -> RoleRecord:
    def change(existing: RoleRecord | None) -> RoleRecord:
        record = _editable(existing, base_revision)
        candidate = replace(record, name=record.name if name is None else name)
        if permissions is not None:
            normalized = normalize_permissions(permissions)
            if set(normalized) != set(record.permissions):
                candidate.permissions = normalized
        validate(candidate)
        if candidate != record:
            candidate.revision += 1
        return candidate

    saved = roles.commit_change(role_id, change, _audit(actor_user_id, actor_token_id))
    assert saved is not None
    return saved


def delete_role(
    roles: RoleStore,
    role_id: str,
    *,
    base_revision: int,
    users: UserStore,
    actor_user_id: str,
    actor_token_id: str | None,
) -> None:
    def remove(existing: RoleRecord | None) -> None:
        _editable(existing, base_revision)
        if users.count_by_role_id(role_id) > 0:
            raise RoleInUse()

    roles.commit_change(role_id, remove, _audit(actor_user_id, actor_token_id))
