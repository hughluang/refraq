"""Subject resolution for Entity access (published through ``backend.admin.subjects``)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, NotRequired, TypedDict

from backend.admin.principal import Principal
from backend.admin.role_store import get_role_store
from backend.admin.subjects.records import SubjectAttributeRecord, SubjectValue, UserLabel
from backend.admin.subjects.service import effective_values_of, user_groups_of
from backend.admin.subjects.store import get_subject_store
from backend.admin.user_store import get_user_store

__all__ = [
    "all_user_group_ids",
    "effective_subject_values",
    "existing_group_ids",
    "existing_user_ids",
    "group_labels",
    "project_subjects",
    "search_subjects",
    "SubjectLabel",
    "subject_attributes",
    "user_group_ids",
    "user_labels",
]


def user_group_ids(user_id: str) -> tuple[str, ...]:
    """Ids of the User Groups the User belongs to, by group key."""
    return tuple(group.id for group in user_groups_of(user_id))


def all_user_group_ids() -> dict[str, tuple[str, ...]]:
    """Ids of the User Groups each User belongs to, ordered by group key."""
    return get_subject_store().list_all_user_group_ids()


def effective_subject_values(user_id: str) -> dict[str, tuple[SubjectValue, ...]]:
    """Per Subject Attribute key: the User's own values united with its groups' values."""
    return {key: tuple(items) for key, items in effective_values_of(user_id).items()}


def existing_user_ids(user_ids: Iterable[str]) -> frozenset[str]:
    users = get_user_store()
    return frozenset(
        user_id for user_id in set(user_ids) if users.get_by_id(user_id) is not None
    )


def existing_group_ids(group_ids: Iterable[str]) -> frozenset[str]:
    return get_subject_store().existing_group_ids(group_ids)


def subject_attributes() -> tuple[SubjectAttributeRecord, ...]:
    """Every Subject Attribute definition, in catalog order."""
    records, _total = get_subject_store().list_definitions(limit=None)
    return tuple(records)


def group_labels(group_ids: Iterable[str]) -> dict[str, str]:
    """Group name per existing User Group id; unknown ids are omitted."""
    groups = get_subject_store().get_groups_by_ids(group_ids)
    return {group_id: group.name for group_id, group in groups.items()}


def user_labels(user_ids: Iterable[str]) -> dict[str, UserLabel]:
    """Account and display name per existing User id; unknown ids are omitted."""
    users = get_user_store().get_by_ids(user_ids)
    return {
        user_id: UserLabel(account=user.account, display_name=user.display_name)
        for user_id, user in users.items()
    }


class SubjectLabel(TypedDict):
    type: str
    id: str
    display_name: str | None
    missing: bool
    account: NotRequired[str]


def project_subjects(
    refs: Iterable[tuple[str, str]], *, viewer: Principal | None
) -> dict[tuple[str, str], SubjectLabel]:
    """Project management subjects once for this response, after resource authorization."""
    keys = set(refs)
    users = user_labels(key for kind, key in keys if kind == "user")
    groups = group_labels(key for kind, key in keys if kind == "group")
    roles = get_role_store().get_by_ids(key for kind, key in keys if kind == "role")
    include_accounts = viewer is not None and viewer.has("users:read")
    result: dict[tuple[str, str], SubjectLabel] = {}
    for kind, key in keys:
        user = users.get(key) if kind == "user" else None
        name = None
        if user is not None:
            name = user.display_name
        elif kind == "group":
            name = groups.get(key)
        elif kind == "role" and key in roles:
            name = roles[key].name
        label = SubjectLabel(type=kind, id=key, display_name=name, missing=name is None)
        if user is not None and include_accounts:
            label["account"] = user.account
        result[kind, key] = label
    return result


def search_subjects(
    kind: Literal["user", "role", "group"],
    *,
    viewer: Principal,
    q: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, str]], int]:
    """Return a page of eligible policy targets with directory-aware labels."""
    if kind == "user":
        accounts = viewer.has("users:read")
        users, total = get_user_store().list_users(
            status="active", display_name_only=not accounts,
            q=q, limit=limit, offset=offset,
        )
        return [
            {
                "type": kind, "id": user.id, "display_name": user.display_name,
                **({"account": user.account} if accounts else {}),
            }
            for user in users
        ], total
    fetch = get_role_store().list_roles if kind == "role" else get_subject_store().list_groups
    records, total = fetch(q=q, limit=limit, offset=offset)
    return [
        {"type": kind, "id": record.id, "display_name": record.name}
        for record in records
    ], total
