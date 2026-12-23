"""Source Access resolution. Callers use this module and do not reimplement the ladder."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend.admin.errors import AuthForbidden
from backend.admin.principal import Principal
from backend.admin.role_store import RoleRecord, get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.subjects import (
    SubjectLabel,
    existing_group_ids,
    existing_user_ids,
    project_subjects,
    user_group_ids,
)
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.metadata.errors import SourceNotFound
from backend.metadata.source_access.errors import (
    SourceMembershipLevelUnknown,
    SourceMembershipSubjectUnknown,
)
from backend.metadata.source_access.records import (
    ACCESS_LEVELS,
    EVERY_SOURCE_TARGET,
    AccessContribution,
    ExplainedSource,
    SourceIdSet,
    SourceMembership,
)
from backend.metadata.source_access.store import (
    StoredMembership,
    get_source_access_store,
)
from backend.metadata.sources.store import get_source_store

_VIEWER_KEYS = frozenset(
    {"sources:read", "metadata:read", "catalog:sample", "query:run", "sources:data_read"}
)
_STEWARD_KEYS = _VIEWER_KEYS | frozenset({"metadata:write"})
_MAINTAINER_KEYS = _STEWARD_KEYS | frozenset({"sources:write", "jobs:run", "jobs:read"})
_LEVEL_KEYS: dict[str, frozenset[str]] = {
    "viewer": _VIEWER_KEYS,
    "steward": _STEWARD_KEYS,
    "maintainer": _MAINTAINER_KEYS,
}
_LADDER_KEYS = _MAINTAINER_KEYS
_RANK = {level: index for index, level in enumerate(ACCESS_LEVELS)}
_NO_SOURCES = SourceIdSet(all_sources=False, source_ids=frozenset())
_ALL_SOURCES = SourceIdSet(all_sources=True, source_ids=frozenset())


@dataclass(frozen=True, slots=True)
class _Actor:
    user_id: str | None
    roles: tuple[RoleRecord, ...]
    group_ids: frozenset[str]
    permission_ceiling: frozenset[str] | None = None
    held_permissions: frozenset[str] = frozenset()


_SubjectLabels = dict[tuple[str, str], SubjectLabel]


def _subject_labels(rows: Iterable[StoredMembership], *, viewer: Principal | None) -> _SubjectLabels:
    return project_subjects(
        ((row.subject_type, row.subject_id) for row in rows), viewer=viewer
    )


def create_membership(
    *,
    viewer: Principal | None = None,
    subject_type: str,
    subject_id: str,
    target: str,
    level: str,
) -> SourceMembership:
    record = _new_record(subject_type, subject_id, target, level)
    return _present(get_source_access_store().insert(record), viewer)


def create_membership_on(
    session: Session | None,
    *,
    subject_type: str,
    subject_id: str,
    target: str,
    level: str,
) -> SourceMembership:
    record = _new_record(subject_type, subject_id, target, level)
    return _present(get_source_access_store().insert_on(session, record))


def change_level(
    membership_id: str, level: str, *, viewer: Principal | None = None
) -> SourceMembership | None:
    _require_level(level)
    stored = get_source_access_store().update_level(membership_id, level, utc_now())
    if stored is None:
        return None
    return _present(stored, viewer)


def change_level_on(
    session: Session | None, membership_id: str, level: str
) -> SourceMembership | None:
    _require_level(level)
    stored = get_source_access_store().update_level_on(
        session, membership_id, level, utc_now()
    )
    if stored is None:
        return None
    return _present(stored)


def delete_membership(membership_id: str) -> bool:
    return get_source_access_store().delete(membership_id)


def delete_membership_on(session: Session | None, membership_id: str) -> bool:
    return get_source_access_store().delete_on(session, membership_id)


def delete_for_source(source_id: str) -> None:
    get_source_access_store().delete_for_source(source_id)


def delete_for_source_on(session: Session | None, source_id: str) -> None:
    get_source_access_store().delete_for_source_on(session, source_id)


def list_memberships(
    *, target: str | None = None, viewer: Principal | None = None
) -> tuple[SourceMembership, ...]:
    rows = get_source_access_store().list_memberships()
    if target is not None:
        rows = [row for row in rows if row.target == target]
    subjects = _subject_labels(rows, viewer=viewer)
    listed = [_to_public(row, subjects) for row in rows]
    listed.sort(key=lambda row: (row.target, row.subject_type, row.subject_id, row.id))
    return tuple(listed)


def allows(
    user_id: Principal | str,
    source_id: str,
    permission: str,
    *more_source_ids: str,
) -> bool:
    """Whether ``permission`` is held on every given Source.

    No level on any Source returns False so the caller can answer with that
    resource's existing not-found code. When every Source has a level and one
    lacks the key, raise AuthForbidden. Callers pass Source ids from records
    they already loaded.
    """
    hidden = False
    missing_key = False
    for current in (source_id, *more_source_ids):
        if effective_level(user_id, current) is None:
            hidden = True
            continue
        if permission not in effective_permissions(user_id, current):
            missing_key = True
    if hidden:
        return False
    if missing_key:
        raise AuthForbidden()
    return True


def authorize_source_read_on(*, session: Session, execution_user_id: str, source_id: str | None) -> None:
    """Resolve current identity, Role and Source grants in the caller transaction."""
    actor = session.execute(text(
        "SELECT u.id, u.status, u.identity_source FROM users u WHERE u.id = :user"
    ), {"user": execution_user_id}).mappings().one_or_none()
    if actor is None or actor["status"] != "active" or actor["identity_source"] == "system":
        raise AuthForbidden()
    role_rows = session.execute(text(
        "SELECT r.id, r.key, r.permissions FROM user_roles ur "
        "JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = :user"
    ), {"user": execution_user_id}).mappings().all()
    if not role_rows:
        raise AuthForbidden()
    is_super = any(row["key"] == SUPER_ADMIN_KEY for row in role_rows)
    if not is_super:
        permissions: set[str] = set()
        for row in role_rows:
            raw = row["permissions"]
            if isinstance(raw, str):
                raw = json.loads(raw)
            permissions.update(raw or [])
        if "sources:data_read" not in permissions:
            raise AuthForbidden()
    if source_id is None:
        raise SourceNotFound()
    if is_super:
        return
    role_ids = [row["id"] for row in role_rows]
    granted = session.execute(
        text(
            "SELECT m.level FROM source_memberships m WHERE m.target IN (:source, :every) AND ("
            "(m.subject_type = 'user' AND m.subject_id = :user) OR "
            "(m.subject_type = 'role' AND m.subject_id IN :roles) OR "
            "(m.subject_type = 'group' AND EXISTS (SELECT 1 FROM user_group_members gm "
            "JOIN user_groups g ON g.id = gm.group_id "
            "WHERE gm.user_id = :user AND gm.group_id = m.subject_id)))"
        ).bindparams(bindparam("roles", expanding=True)),
        {
            "source": source_id,
            "every": EVERY_SOURCE_TARGET,
            "user": execution_user_id,
            "roles": role_ids,
        },
    ).scalars().all()
    if not granted:
        raise SourceNotFound()
    if not any("sources:data_read" in _LEVEL_KEYS.get(level, ()) for level in granted):
        raise AuthForbidden()


def effective_level(user_id: Principal | str, source_id: str) -> str | None:
    return _level(_actor(user_id), source_id)


def effective_permissions(user_id: Principal | str, source_id: str) -> frozenset[str]:
    actor = _actor(user_id)
    level = _level(actor, source_id)
    if level is None:
        return frozenset()
    return _LEVEL_KEYS[level] & _held(actor)


def source_ids_for(user_id: Principal | str, permission: str) -> SourceIdSet:
    if permission not in _LADDER_KEYS:
        return _NO_SOURCES
    actor = _actor(user_id)
    if actor.user_id is None or permission not in _held(actor):
        return _NO_SOURCES
    if _is_super(actor):
        return _ALL_SOURCES
    rows = get_source_access_store().list_memberships()
    subjects = _subject_labels(rows, viewer=None)
    ids: set[str] = set()
    for row in rows:
        if _match_name(actor, row, subjects, None) is None:
            continue
        if permission not in _LEVEL_KEYS[row.level]:
            continue
        if row.target == EVERY_SOURCE_TARGET:
            return _ALL_SOURCES
        ids.add(row.target)
    return SourceIdSet(all_sources=False, source_ids=frozenset(ids))


def explain_user(
    user_id: str, *, role_ids: tuple[str, ...] | None = None
) -> tuple[ExplainedSource, ...]:
    actor = _actor(user_id, role_ids=role_ids)
    if actor.user_id is None:
        return ()
    rows = get_source_access_store().list_memberships()
    subjects = _subject_labels(rows, viewer=None)
    sources, _total = get_source_store().list_sources(limit=None)
    explained: list[ExplainedSource] = []
    for source in sources:
        contributions = _contributions(actor, rows, subjects, source.id)
        if not contributions:
            continue
        explained.append(
            ExplainedSource(
                source_id=source.id,
                level=_max_level(item.level for item in contributions),
                contributions=tuple(contributions),
            )
        )
    explained.sort(key=lambda item: item.source_id)
    return tuple(explained)


def _new_record(
    subject_type: str, subject_id: str, target: str, level: str
) -> StoredMembership:
    _require_level(level)
    _require_subject(subject_type, subject_id)
    now = utc_now()
    return StoredMembership(
        id=f"smb_{uuid.uuid4().hex[:12]}",
        subject_type=subject_type,
        subject_id=subject_id,
        target=target,
        level=level,
        created_at=now,
        updated_at=now,
    )


def _require_level(level: str) -> None:
    if level not in _LEVEL_KEYS:
        raise SourceMembershipLevelUnknown()


def _require_subject(subject_type: str, subject_id: str) -> None:
    if subject_type == "user" and subject_id in existing_user_ids([subject_id]):
        return
    if subject_type == "role" and get_role_store().get_by_id(subject_id) is not None:
        return
    if subject_type == "group" and subject_id in existing_group_ids([subject_id]):
        return
    raise SourceMembershipSubjectUnknown()


def _actor(
    user_or_principal: Principal | str,
    *,
    role_ids: tuple[str, ...] | None = None,
) -> _Actor:
    if isinstance(user_or_principal, Principal):
        user_id = user_or_principal.user_id
        ceiling: frozenset[str] | None = user_or_principal.effective_permissions
    else:
        user_id = user_or_principal
        ceiling = None
    user = get_user_store().get_by_id(user_id)
    if user is None:
        return _Actor(
            user_id=None,
            roles=(),
            group_ids=frozenset(),
            permission_ceiling=ceiling,
        )
    assigned_ids = user.role_ids if role_ids is None else tuple(sorted(role_ids))
    assigned = get_role_store().get_by_ids(assigned_ids)
    roles = tuple(
        assigned[role_id] for role_id in sorted(assigned_ids) if role_id in assigned
    )
    simulated = user if role_ids is None else replace(user, role_ids=assigned_ids)
    held = frozenset(user_effective_permissions(simulated, get_role_store()))
    return _Actor(
        user_id=user.id,
        roles=roles,
        group_ids=frozenset(user_group_ids(user.id)),
        permission_ceiling=ceiling,
        held_permissions=held,
    )


def _level(actor: _Actor, source_id: str) -> str | None:
    if actor.user_id is None:
        return None
    if _is_super(actor):
        return "maintainer"
    rows = get_source_access_store().list_memberships()
    subjects = _subject_labels(rows, viewer=None)
    return _highest(
        row.level
        for row in rows
        if _match_name(actor, row, subjects, source_id) is not None
    )


def _is_super(actor: _Actor) -> bool:
    return any(role.key == SUPER_ADMIN_KEY for role in actor.roles)


def _held(actor: _Actor) -> frozenset[str]:
    role_perms = actor.held_permissions
    if actor.permission_ceiling is not None:
        return role_perms & actor.permission_ceiling
    return role_perms


def _subject_matches(actor: _Actor, row: StoredMembership) -> bool:
    if actor.user_id is None:
        return False
    if row.subject_type == "user":
        return row.subject_id == actor.user_id
    if row.subject_type == "role":
        return any(row.subject_id == role.id for role in actor.roles)
    if row.subject_type == "group":
        return row.subject_id in actor.group_ids
    return False


def _match_name(
    actor: _Actor,
    row: StoredMembership,
    subjects: _SubjectLabels,
    source_id: str | None,
) -> str | None:
    if not _subject_matches(actor, row):
        return None
    if source_id is not None and not (
        row.target == source_id or row.target == EVERY_SOURCE_TARGET
    ):
        return None
    return subjects[row.subject_type, row.subject_id]["display_name"]


def _max_level(levels: Iterable[str]) -> str:
    return max(levels, key=_RANK.__getitem__)


def _highest(levels: Iterable[str]) -> str | None:
    found = list(levels)
    if not found:
        return None
    return _max_level(found)


def _kind(row: StoredMembership) -> str:
    if row.target == EVERY_SOURCE_TARGET:
        return "every"
    if row.subject_type == "group":
        return "group"
    if row.subject_type == "role":
        return "role"
    return "direct"


def _contributions(
    actor: _Actor,
    rows: list[StoredMembership],
    subjects: _SubjectLabels,
    source_id: str,
) -> list[AccessContribution]:
    contributions: list[AccessContribution] = []
    if _is_super(actor):
        super_role = next(role for role in actor.roles if role.key == SUPER_ADMIN_KEY)
        contributions.append(
            AccessContribution(
                kind="identity",
                subject_name=super_role.name,
                level="maintainer",
                membership_id=None,
                subject_type="role",
                subject_id=super_role.id,
            )
        )
    for row in rows:
        name = _match_name(actor, row, subjects, source_id)
        if name is None:
            continue
        contributions.append(
            AccessContribution(
                kind=_kind(row),
                subject_name=name,
                level=row.level,
                membership_id=row.id,
                subject_type=row.subject_type,
                subject_id=row.subject_id,
            )
        )
    return contributions


def _present(record: StoredMembership, viewer: Principal | None = None) -> SourceMembership:
    return _to_public(record, _subject_labels([record], viewer=viewer))


def _to_public(record: StoredMembership, subjects: _SubjectLabels) -> SourceMembership:
    subject = subjects[record.subject_type, record.subject_id]
    return SourceMembership(
        id=record.id,
        subject_type=record.subject_type,
        subject_id=record.subject_id,
        target=record.target,
        level=record.level,
        subject_name=subject["display_name"],
        subject_account=subject.get("account"),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
