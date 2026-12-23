"""Preview Access Grant and Restriction matches for a simulated Role set."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.admin.errors import UserNotFound
from backend.admin.user_store import UserStore
from backend.entity.access.compiler import _applies
from backend.entity.access.facts import Person
from backend.entity.access.plan import _restriction_spec
from backend.entity.access.store import AccessStore
from backend.entity.store import EntityStore


def preview_user_access_policies(
    user_id: str,
    *,
    role_ids: tuple[str, ...],
    users: UserStore,
    access: AccessStore,
    entities: EntityStore,
    group_ids_of: Callable[[str], tuple[str, ...]],
) -> dict[str, Any]:
    """Return grants and restrictions that match the User under ``role_ids``."""
    user = users.get_by_id(user_id)
    if user is None:
        raise UserNotFound()
    held_roles = tuple(sorted(role_ids))
    person = Person(
        user_id=user.id,
        role_ids=held_roles,
        group_ids=group_ids_of(user.id),
    )
    grants: list[dict[str, Any]] = []
    restrictions: list[dict[str, Any]] = []
    for entity in entities.list_all_entities():
        for grant in access.grants(entity.id):
            if grant.status != "active":
                continue
            if not _grant_hits(grant.subject_type, grant.subject_id, person):
                continue
            grants.append(
                {
                    "entity_id": entity.id,
                    "grant_id": grant.id,
                    "subject_type": grant.subject_type,
                    "subject_id": grant.subject_id,
                    "profile_id": grant.profile_id,
                    "actions": list(grant.actions),
                }
            )
        for record in access.restrictions(entity.id):
            spec = _restriction_spec(record)
            applies = spec.mode == "all" or _applies(spec, person)
            if not applies:
                continue
            restrictions.append(
                {
                    "entity_id": entity.id,
                    "restriction_id": record.id,
                    "mode": spec.mode,
                    "actions": list(record.actions),
                    "exemption": spec.mode == "except",
                }
            )
    grants.sort(key=lambda item: (item["entity_id"], item["grant_id"]))
    restrictions.sort(key=lambda item: (item["entity_id"], item["restriction_id"]))
    return {"grants": grants, "restrictions": restrictions}


def _grant_hits(subject_type: str, subject_id: str, person: Person) -> bool:
    if subject_type == "user":
        return subject_id == person.user_id
    if subject_type == "role":
        return subject_id in person.role_ids
    return subject_id in person.group_ids
