"""Entity Membership writes and creator assignment."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.admin.principal import Principal
from backend.admin.role_store import get_role_store
from backend.admin.subjects import existing_group_ids, existing_user_ids, project_subjects
from backend.core.time import utc_now
from backend.entity.errors import (
    EntityMembershipInvalid,
    EntityMembershipNotFound,
    EntityNotFound,
)
from backend.entity.ids import new_entity_membership_id
from backend.entity.management.authorization import request_permissions
from backend.entity.management.records import (
    CAPABILITY_SET,
    SUBJECT_TYPES,
    MembershipRecord,
)
from backend.entity.management.store import get_entity_membership_store
from backend.entity.store import get_entity_store


def _require_entity(entity_id: str) -> None:
    if get_entity_store().get_entity(entity_id) is None:
        raise EntityNotFound()


def _normalize_capabilities(capabilities: list[str]) -> tuple[bool, bool]:
    if not capabilities:
        raise EntityMembershipInvalid("Capabilities must not be empty")
    unknown = [item for item in capabilities if item not in CAPABILITY_SET]
    if unknown:
        raise EntityMembershipInvalid("Unknown capability")
    chosen = set(capabilities)
    return "definition" in chosen, "access_policy" in chosen


def _require_subject(subject_type: str, subject_id: str) -> None:
    if subject_type not in SUBJECT_TYPES or not subject_id:
        raise EntityMembershipInvalid("Unknown subject")
    if subject_type == "user" and subject_id not in existing_user_ids([subject_id]):
        raise EntityMembershipInvalid("Unknown subject")
    if subject_type == "group" and subject_id not in existing_group_ids([subject_id]):
        raise EntityMembershipInvalid("Unknown subject")
    if subject_type == "role" and get_role_store().get_by_id(subject_id) is None:
        raise EntityMembershipInvalid("Unknown subject")


def _present(
    record: MembershipRecord, *, viewer: Principal | None
) -> dict[str, object]:
    labels = project_subjects(
        [(record.subject_type, record.subject_id)], viewer=viewer
    )
    subject = labels[(record.subject_type, record.subject_id)]
    return {
        "id": record.id,
        "entity_id": record.entity_id,
        "subject": dict(subject),
        "capabilities": list(record.capabilities()),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def list_memberships(
    entity_id: str, *, viewer: Principal | None = None
) -> list[dict[str, object]]:
    _require_entity(entity_id)
    rows = get_entity_membership_store().list_for_entity(entity_id)
    labels = project_subjects(
        ((row.subject_type, row.subject_id) for row in rows), viewer=viewer
    )
    items = []
    for row in rows:
        items.append(
            {
                "id": row.id,
                "entity_id": row.entity_id,
                "subject": dict(labels[(row.subject_type, row.subject_id)]),
                "capabilities": list(row.capabilities()),
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
    items.sort(
        key=lambda item: (
            str(item["subject"]["type"]),  # type: ignore[index]
            str(item["subject"]["id"]),  # type: ignore[index]
            str(item["id"]),
        )
    )
    return items


def create_membership(
    *,
    entity_id: str,
    subject_type: str,
    subject_id: str,
    capabilities: list[str],
    viewer: Principal | None = None,
    session: Session | None = None,
) -> dict[str, object]:
    _require_entity(entity_id)
    _require_subject(subject_type, subject_id)
    definition, access_policy = _normalize_capabilities(capabilities)
    now = utc_now()
    record = MembershipRecord(
        id=new_entity_membership_id(),
        entity_id=entity_id,
        subject_type=subject_type,
        subject_id=subject_id,
        definition=definition,
        access_policy=access_policy,
        created_at=now,
        updated_at=now,
    )
    store = get_entity_membership_store()
    saved = store.insert_on(session, record) if session is not None else store.insert(record)
    return _present(saved, viewer=viewer)


def change_membership(
    *,
    entity_id: str,
    membership_id: str,
    capabilities: list[str],
    viewer: Principal | None = None,
) -> dict[str, object]:
    _require_entity(entity_id)
    current = get_entity_membership_store().get(membership_id)
    if current is None or current.entity_id != entity_id:
        raise EntityMembershipNotFound()
    definition, access_policy = _normalize_capabilities(capabilities)
    updated = get_entity_membership_store().update_capabilities(
        membership_id,
        definition=definition,
        access_policy=access_policy,
        updated_at=utc_now(),
    )
    if updated is None:
        raise EntityMembershipNotFound()
    return _present(updated, viewer=viewer)


def delete_membership(*, entity_id: str, membership_id: str) -> MembershipRecord:
    _require_entity(entity_id)
    current = get_entity_membership_store().get(membership_id)
    if current is None or current.entity_id != entity_id:
        raise EntityMembershipNotFound()
    get_entity_membership_store().delete(membership_id)
    return current


def delete_for_entity(entity_id: str, *, session: Session | None = None) -> None:
    store = get_entity_membership_store()
    if session is not None:
        store.delete_for_entity_on(session, entity_id)
        return
    store.delete_for_entity(entity_id)


def creator_capabilities(user) -> list[str]:
    perms = request_permissions(user)
    caps = ["definition"]
    if "entity:access_manage" in perms or "entity:access_manage_assigned" in perms:
        caps.append("access_policy")
    return caps


def ensure_creator_membership(
    *,
    entity_id: str,
    user,
    session: Session | None = None,
) -> MembershipRecord | None:
    if user is None or not getattr(user, "id", None):
        return None
    definition, access_policy = _normalize_capabilities(creator_capabilities(user))
    now = utc_now()
    record = MembershipRecord(
        id=new_entity_membership_id(),
        entity_id=entity_id,
        subject_type="user",
        subject_id=user.id,
        definition=definition,
        access_policy=access_policy,
        created_at=now,
        updated_at=now,
    )
    store = get_entity_membership_store()
    if session is not None:
        return store.insert_on(session, record)
    return store.insert(record)
