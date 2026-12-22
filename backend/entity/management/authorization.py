"""Per-Entity management rights. HTTP uses Principal.effective_permissions."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from backend.admin.errors import AuthForbidden
from backend.admin.principal import request_permissions
from backend.admin.role_store import get_role_store
from backend.admin.roles import effective_permissions as role_effective_permissions
from backend.admin.subjects import (
    existing_group_ids,
    existing_user_ids,
    group_labels,
    user_group_ids,
)
from backend.entity.access.membership import ReadScope, person_of, readable_entity_ids
from backend.admin.user_store import UserRecord, get_user_store
from backend.entity.errors import EntityNotFound
from backend.entity.management.records import MembershipRecord
from backend.entity.management.store import get_entity_membership_store
from backend.entity.store import get_entity_store


@dataclass(frozen=True, slots=True)
class ManagementCapabilities:
    definition: bool
    access_policy: bool
    view_memberships: bool
    manage_memberships: bool

    def as_dict(self) -> dict[str, bool]:
        return {
            "definition": self.definition,
            "access_policy": self.access_policy,
            "view_memberships": self.view_memberships,
            "manage_memberships": self.manage_memberships,
        }


def can_create_entity(user: UserRecord | None) -> bool:
    perms = request_permissions(user)
    if "entity:write" in perms:
        return True
    return (
        "entity:read" in perms
        and "entity:write_assigned" in perms
        and "entity:create" in perms
    )


def _subject_refs(user: UserRecord) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = [("user", user.id)]
    if user.role_id:
        refs.append(("role", user.role_id))
    for group_id in user_group_ids(user.id):
        refs.append(("group", group_id))
    return refs


def _live_subjects(rows: Sequence[MembershipRecord]) -> set[tuple[str, str]]:
    users = existing_user_ids(row.subject_id for row in rows if row.subject_type == "user")
    groups = existing_group_ids(
        row.subject_id for row in rows if row.subject_type == "group"
    )
    roles = get_role_store().get_by_ids(
        row.subject_id for row in rows if row.subject_type == "role"
    )
    live: set[tuple[str, str]] = set()
    for row in rows:
        if row.subject_type == "user" and row.subject_id in users:
            live.add((row.subject_type, row.subject_id))
        elif row.subject_type == "group" and row.subject_id in groups:
            live.add((row.subject_type, row.subject_id))
        elif row.subject_type == "role" and row.subject_id in roles:
            live.add((row.subject_type, row.subject_id))
    return live


def _membership_caps(
    user: UserRecord, entity_ids: Iterable[str] | None = None
) -> dict[str, set[str]]:
    wanted = None if entity_ids is None else set(entity_ids)
    rows = get_entity_membership_store().list_for_subjects(_subject_refs(user))
    live = _live_subjects(rows)
    caps: dict[str, set[str]] = {}
    for row in rows:
        if wanted is not None and row.entity_id not in wanted:
            continue
        if (row.subject_type, row.subject_id) not in live:
            continue
        bucket = caps.setdefault(row.entity_id, set())
        if row.definition:
            bucket.add("definition")
        if row.access_policy:
            bucket.add("access_policy")
    return caps


def _capabilities_for(
    perms: frozenset[str], membership: set[str]
) -> ManagementCapabilities:
    definition = "entity:write" in perms or (
        "entity:read" in perms
        and "entity:write_assigned" in perms
        and "definition" in membership
    )
    access_policy = "entity:access_manage" in perms or (
        "entity:access_manage_assigned" in perms and "access_policy" in membership
    )
    manage_memberships = "entity:membership_manage" in perms
    return ManagementCapabilities(
        definition=definition,
        access_policy=access_policy,
        view_memberships=manage_memberships or definition or access_policy,
        manage_memberships=manage_memberships,
    )


def managed_entity_ids(
    user: UserRecord, *, policy_only: bool
) -> frozenset[str] | None:
    """Return the assigned range, or None for unrestricted SQL paging."""
    perms = request_permissions(user)

    def matches(membership: set[str]) -> bool:
        caps = _capabilities_for(perms, membership)
        return caps.access_policy or (not policy_only and caps.definition)

    if matches(set()):
        return None
    return frozenset(
        entity_id
        for entity_id, membership in _membership_caps(user).items()
        if matches(membership)
    )


def resolve_management_capabilities(
    user: UserRecord | None, entity_id: str
) -> ManagementCapabilities:
    if user is None:
        return ManagementCapabilities(True, True, True, True)
    perms = request_permissions(user)
    membership = _membership_caps(user, [entity_id]).get(entity_id, set())
    return _capabilities_for(perms, membership)


def resolve_management_capabilities_batch(
    user: UserRecord | None, entity_ids: Sequence[str]
) -> dict[str, ManagementCapabilities]:
    if user is None:
        full = ManagementCapabilities(True, True, True, True)
        return {entity_id: full for entity_id in entity_ids}
    perms = request_permissions(user)
    memberships = _membership_caps(user, entity_ids)
    return {
        entity_id: _capabilities_for(perms, memberships.get(entity_id, set()))
        for entity_id in entity_ids
    }


def require_definition_management(user: UserRecord, entity_id: str) -> ManagementCapabilities:
    caps = resolve_management_capabilities(user, entity_id)
    if not caps.definition:
        if get_entity_store().get_entity(entity_id) is None:
            raise EntityNotFound()
        raise AuthForbidden()
    return caps


def require_access_policy_management(
    user: UserRecord, entity_id: str
) -> ManagementCapabilities:
    perms = request_permissions(user)
    if (
        "entity:access_manage" not in perms
        and "entity:access_manage_assigned" not in perms
    ):
        raise AuthForbidden()
    entity = get_entity_store().get_entity(entity_id)
    if entity is None:
        raise EntityNotFound()
    caps = resolve_management_capabilities(user, entity_id)
    if caps.access_policy:
        return caps
    if not _access_visible(user, entity_id, caps):
        raise EntityNotFound()
    raise AuthForbidden()


def _access_visible(
    user: UserRecord, entity_id: str, caps: ManagementCapabilities
) -> bool:
    if caps.definition or caps.access_policy:
        return True
    return entity_id in readable_entity_ids(
        [entity_id], ReadScope(person=person_of(user), narrow=None)
    )


def sees_every_definition(user: UserRecord | None) -> bool:
    if user is None:
        return True
    perms = request_permissions(user)
    return "entity:write" in perms or "entity:access_manage" in perms


def explain_user_entity_management(user_id: str) -> dict[str, object]:
    user = get_user_store().get_by_id(user_id)
    if user is None:
        return {"global_capabilities": [], "items": []}
    role = get_role_store().get_by_id(user.role_id) if user.role_id else None
    perms = frozenset(role_effective_permissions(role)) if role is not None else frozenset()
    global_caps: list[str] = []
    if "entity:write" in perms:
        global_caps.append("definition")
    if "entity:access_manage" in perms:
        global_caps.append("access_policy")

    rows = get_entity_membership_store().list_all()
    live = _live_subjects(rows)
    group_ids = set(user_group_ids(user.id))
    store = get_entity_store()
    by_entity: dict[str, list[MembershipRecord]] = {}
    for row in rows:
        matches = (
            (row.subject_type == "user" and row.subject_id == user.id)
            or (
                row.subject_type == "role"
                and user.role_id is not None
                and row.subject_id == user.role_id
            )
            or (row.subject_type == "group" and row.subject_id in group_ids)
        )
        if not matches:
            continue
        by_entity.setdefault(row.entity_id, []).append(row)

    items: list[dict[str, object]] = []
    for entity_id, entity_rows in by_entity.items():
        entity = store.get_entity(entity_id)
        if entity is None:
            continue
        contributions: list[dict[str, object]] = []
        effective: set[str] = set()
        suspended: set[str] = set()
        if "definition" in global_caps:
            contributions.append(
                {"kind": "global", "capabilities": ["definition"], "effective": True}
            )
            effective.add("definition")
        if "access_policy" in global_caps:
            contributions.append(
                {"kind": "global", "capabilities": ["access_policy"], "effective": True}
            )
            effective.add("access_policy")
        for row in entity_rows:
            caps = list(row.capabilities())
            missing: list[str] = []
            live_subject = (row.subject_type, row.subject_id) in live
            if "definition" in caps:
                if "entity:write" not in perms and (
                    "entity:read" not in perms or "entity:write_assigned" not in perms
                ):
                    if "entity:read" not in perms:
                        missing.append("entity:read")
                    if "entity:write_assigned" not in perms:
                        missing.append("entity:write_assigned")
            if "access_policy" in caps and "entity:access_manage" not in perms:
                if "entity:access_manage_assigned" not in perms:
                    missing.append("entity:access_manage_assigned")
            kind = {"user": "direct", "role": "role", "group": "group"}[row.subject_type]
            subject_name = None
            if row.subject_type == "group":
                subject_name = group_labels([row.subject_id]).get(row.subject_id)
            elif row.subject_type == "role" and role is not None:
                subject_name = role.name
            elif row.subject_type == "user":
                subject_name = user.display_name
            contribution_effective = live_subject and not missing
            contributions.append(
                {
                    "kind": kind,
                    "subject_name": subject_name,
                    "capabilities": caps,
                    "effective": contribution_effective,
                    **({"missing_permissions": missing} if missing else {}),
                }
            )
            if not live_subject:
                continue
            for cap in caps:
                if cap == "definition":
                    ok = "entity:write" in perms or (
                        "entity:read" in perms and "entity:write_assigned" in perms
                    )
                else:
                    ok = (
                        "entity:access_manage" in perms
                        or "entity:access_manage_assigned" in perms
                    )
                if ok:
                    effective.add(cap)
                else:
                    suspended.add(cap)
        suspended -= effective
        items.append(
            {
                "entity_id": entity.id,
                "name": entity.name,
                "table_name": entity.table_name,
                "effective_capabilities": [
                    cap for cap in ("definition", "access_policy") if cap in effective
                ],
                "suspended_capabilities": [
                    cap for cap in ("definition", "access_policy") if cap in suspended
                ],
                "contributions": contributions,
            }
        )
    items.sort(key=lambda item: (str(item["name"]), str(item["entity_id"])))
    return {"global_capabilities": global_caps, "items": items}
