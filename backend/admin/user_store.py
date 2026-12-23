"""User repository ports and adapters for the Management Foundation."""

from __future__ import annotations

from backend.core.time import utc_now
import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Literal, Protocol

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.admin.errors import UserAccountDuplicate, UserRolesInvalid
from backend.admin.locales import DEFAULT_LOCALE
from backend.admin.models import UserRoleRow, UserRow
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page


UserStatus = Literal["active", "disabled"]
IdentitySource = Literal["local", "oidc", "system"]


def normalize_role_ids(role_ids: Iterable[str] = ()) -> tuple[str, ...]:
    if isinstance(role_ids, str):
        raise TypeError("role_ids must be a collection of Role ids")
    items = tuple(role_ids)
    if any(not item for item in items):
        raise UserRolesInvalid("Role ids cannot be empty")
    return tuple(sorted(set(items)))


@dataclass
class UserRecord:
    id: str
    account: str
    display_name: str
    password_hash: str | None
    role_ids: tuple[str, ...]
    status: UserStatus
    identity_source: IdentitySource = "local"
    email: str | None = None
    locale: str = DEFAULT_LOCALE
    display_timezone: str | None = None
    last_login_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    roles_revision: int = 1

    def __post_init__(self) -> None:
        self.role_ids = normalize_role_ids(self.role_ids)


class UserStore(Protocol):
    def count(self) -> int: ...
    def get_by_id(self, user_id: str, session: Session | None = None) -> UserRecord | None: ...
    def get_by_ids(self, user_ids: Iterable[str]) -> dict[str, UserRecord]: ...

    def get_by_account(self, account: str) -> UserRecord | None: ...
    def list_users(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_system: bool = False,
        q: str | None = None,
        identity_source: IdentitySource | None = None,
        status: UserStatus | None = None,
        display_name_only: bool = False,
    ) -> tuple[list[UserRecord], int]: ...

    def count_by_role_id(self, role_id: str) -> int: ...
    def count_local_active_with_role(self, role_id: str) -> int: ...
    def list_user_ids_for_role(self, role_id: str) -> tuple[str, ...]: ...
    def facets(self) -> tuple[int, int, int]: ...
    def create_user(
        self,
        *,
        account: str,
        display_name: str,
        password_hash: str | None,
        role_ids: Iterable[str] = (),
        assigned_by: str | None = None,
        status: UserStatus = "active",
        identity_source: IdentitySource = "local",
        email: str | None = None,
        locale: str = DEFAULT_LOCALE,
        session: Session | None = None,
        user_id: str | None = None,
    ) -> UserRecord: ...

    def update_status(self, user_id: str, status: UserStatus) -> UserRecord | None: ...
    def replace_roles(
        self,
        user_id: str,
        role_ids: Iterable[str],
        *,
        assigned_by: str | None = None,
        session: Session | None = None,
    ) -> UserRecord | None: ...
    def lock_users(self, user_ids: Iterable[str], session: Session) -> None: ...
    def update_last_login(
        self, user_id: str, when: datetime, *, session: Session | None = None
    ) -> None: ...

    def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
        set_email: bool = False,
        locale: str | None = None,
        display_timezone: str | None = None,
        set_display_timezone: bool = False,
    ) -> UserRecord | None: ...

    def update_password_hash(
        self, user_id: str, password_hash: str | None, *, session: Session | None = None
    ) -> UserRecord | None: ...
    def update_identity_source(
        self,
        user_id: str,
        identity_source: IdentitySource,
        *,
        session: Session | None = None,
    ) -> UserRecord | None: ...


def _query_needle(q: str | None) -> str:
    return (q or "").strip()


def _user_matches_query(record: UserRecord, needle: str) -> bool:
    if not needle:
        return True
    email = record.email or ""
    return (
        needle in record.account.lower()
        or needle in record.display_name.lower()
        or needle in email.lower()
    )


def _user_query_sql(q: str | None, *, display_name_only: bool):
    needle = _query_needle(q)
    if not needle:
        return None
    if display_name_only:
        return UserRow.display_name.icontains(needle, autoescape=True)
    return or_(
        UserRow.account.icontains(needle, autoescape=True),
        UserRow.display_name.icontains(needle, autoescape=True),
        UserRow.email.icontains(needle, autoescape=True),
    )


class MemoryUserStore:
    def __init__(self) -> None:
        self._by_id: dict[str, UserRecord] = {}
        self._by_account: dict[str, str] = {}
        self._lock = threading.Lock()

    def count(self) -> int:
        with self._lock:
            return len(self._by_id)

    def get_by_id(self, user_id: str, session: Session | None = None) -> UserRecord | None:
        del session
        with self._lock:
            return self._by_id.get(user_id)

    def get_by_ids(self, user_ids: Iterable[str]) -> dict[str, UserRecord]:
        wanted = set(user_ids)
        if not wanted:
            return {}
        with self._lock:
            return {
                user_id: record
                for user_id in wanted
                if (record := self._by_id.get(user_id)) is not None
            }

    def get_by_account(self, account: str) -> UserRecord | None:
        with self._lock:
            user_id = self._by_account.get(account)
            if user_id is None:
                return None
            return self._by_id.get(user_id)

    def list_users(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_system: bool = False,
        q: str | None = None,
        identity_source: IdentitySource | None = None,
        status: UserStatus | None = None,
        display_name_only: bool = False,
    ) -> tuple[list[UserRecord], int]:
        needle = _query_needle(q).lower()
        with self._lock:
            items = sorted(
                (
                    record
                    for record in self._by_id.values()
                    if (include_system or record.identity_source != "system")
                    and (
                        identity_source is None
                        or record.identity_source == identity_source
                    )
                    and (status is None or record.status == status)
                    and (
                        needle in record.display_name.lower()
                        if display_name_only else _user_matches_query(record, needle)
                    )
                ),
                key=lambda record: (record.created_at, record.id),
            )
            return apply_offset_page(items, limit=limit, offset=offset)

    def count_by_role_id(self, role_id: str) -> int:
        with self._lock:
            return sum(1 for record in self._by_id.values() if role_id in record.role_ids)

    def count_local_active_with_role(self, role_id: str) -> int:
        with self._lock:
            return sum(
                1
                for record in self._by_id.values()
                if role_id in record.role_ids
                and record.status == "active"
                and record.identity_source == "local"
            )

    def list_user_ids_for_role(self, role_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(
                sorted(
                    record.id
                    for record in self._by_id.values()
                    if role_id in record.role_ids
                )
            )

    def facets(self) -> tuple[int, int, int]:
        with self._lock:
            non_system = [
                record
                for record in self._by_id.values()
                if record.identity_source != "system"
            ]
            total = len(non_system)
            active = sum(1 for record in non_system if record.status == "active")
            disabled = sum(1 for record in non_system if record.status == "disabled")
            return total, active, disabled

    def create_user(
        self,
        *,
        account: str,
        display_name: str,
        password_hash: str | None,
        role_ids: Iterable[str] = (),
        assigned_by: str | None = None,
        status: UserStatus = "active",
        identity_source: IdentitySource = "local",
        email: str | None = None,
        locale: str = DEFAULT_LOCALE,
        session: Session | None = None,
        user_id: str | None = None,
    ) -> UserRecord:
        del session, assigned_by
        with self._lock:
            if account in self._by_account:

                raise UserAccountDuplicate()
            user_id = user_id or f"user_{uuid.uuid4().hex[:12]}"
            record = UserRecord(
                id=user_id,
                account=account,
                display_name=display_name,
                password_hash=password_hash,
                role_ids=normalize_role_ids(role_ids),
                status=status,
                identity_source=identity_source,
                email=email,
                locale=locale,
            )
            self._by_id[user_id] = record
            self._by_account[account] = user_id
            return record

    def update_status(self, user_id: str, status: UserStatus) -> UserRecord | None:
        with self._lock:
            record = self._by_id.get(user_id)
            if record is None:
                return None
            record.status = status
            return record

    def replace_roles(
        self,
        user_id: str,
        role_ids: Iterable[str],
        *,
        assigned_by: str | None = None,
        session: Session | None = None,
    ) -> UserRecord | None:
        del assigned_by, session
        wanted = normalize_role_ids(role_ids)
        with self._lock:
            record = self._by_id.get(user_id)
            if record is None:
                return None
            if record.role_ids != wanted:
                record.role_ids = wanted
                record.roles_revision += 1
            return record

    def lock_users(self, user_ids: Iterable[str], session: Session) -> None:
        del user_ids, session

    def update_last_login(
        self, user_id: str, when: datetime, *, session: Session | None = None
    ) -> None:
        del session
        with self._lock:
            record = self._by_id.get(user_id)
            if record is not None:
                record.last_login_at = when

    def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
        set_email: bool = False,
        locale: str | None = None,
        display_timezone: str | None = None,
        set_display_timezone: bool = False,
    ) -> UserRecord | None:
        with self._lock:
            record = self._by_id.get(user_id)
            if record is None:
                return None
            if display_name is not None:
                record.display_name = display_name
            if set_email:
                record.email = email
            if locale is not None:
                record.locale = locale
            if set_display_timezone:
                record.display_timezone = display_timezone
            return record

    def update_identity_source(
        self,
        user_id: str,
        identity_source: IdentitySource,
        *,
        session: Session | None = None,
    ) -> UserRecord | None:
        del session
        with self._lock:
            record = self._by_id.get(user_id)
            if record is None: return None
            record.identity_source = identity_source
            return record

    def update_password_hash(
        self,
        user_id: str,
        password_hash: str | None,
        *,
        session: Session | None = None,
    ) -> UserRecord | None:
        del session
        with self._lock:
            record = self._by_id.get(user_id)
            if record is None:
                return None
            record.password_hash = password_hash
            return record

class SqlUserStore:
    def count(self) -> int:
        with session_scope() as session:
            return session.query(UserRow).count()

    def get_by_id(self, user_id: str, session: Session | None = None) -> UserRecord | None:
        if session is not None:
            row = session.get(UserRow, user_id)
            return _row_to_user(session, row) if row else None
        with session_scope() as owned:
            row = owned.get(UserRow, user_id)
            return _row_to_user(owned, row) if row else None

    def get_by_ids(self, user_ids: Iterable[str]) -> dict[str, UserRecord]:
        wanted = list(set(user_ids))
        if not wanted:
            return {}
        with session_scope() as session:
            rows = session.scalars(select(UserRow).where(UserRow.id.in_(wanted))).all()
            role_map = _role_ids_for(session, [row.id for row in rows])
            return {row.id: _row_to_user(session, row, role_map.get(row.id, ())) for row in rows}

    def get_by_account(self, account: str) -> UserRecord | None:
        with session_scope() as session:
            row = session.scalar(select(UserRow).where(UserRow.account == account))
            return _row_to_user(session, row) if row else None

    def list_users(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_system: bool = False,
        q: str | None = None,
        identity_source: IdentitySource | None = None,
        status: UserStatus | None = None,
        display_name_only: bool = False,
    ) -> tuple[list[UserRecord], int]:
        with session_scope() as session:
            base = select(UserRow)
            if not include_system:
                base = base.where(UserRow.identity_source != "system")
            if identity_source is not None:
                base = base.where(UserRow.identity_source == identity_source)
            if status is not None:
                base = base.where(UserRow.status == status)
            match = _user_query_sql(q, display_name_only=display_name_only)
            if match is not None:
                base = base.where(match)
            total = int(
                session.scalar(select(func.count()).select_from(base.subquery())) or 0
            )
            stmt = apply_sql_page(
                base.order_by(UserRow.created_at, UserRow.id),
                limit=limit,
                offset=offset,
            )
            rows = list(session.scalars(stmt).all())
            role_map = _role_ids_for(session, [row.id for row in rows])
            return [
                _row_to_user(session, row, role_map.get(row.id, ())) for row in rows
            ], total

    def count_by_role_id(self, role_id: str) -> int:
        with session_scope() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(UserRoleRow)
                    .where(UserRoleRow.role_id == role_id)
                )
                or 0
            )

    def count_local_active_with_role(self, role_id: str) -> int:
        with session_scope() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(UserRow)
                    .join(UserRoleRow, UserRoleRow.user_id == UserRow.id)
                    .where(
                        UserRoleRow.role_id == role_id,
                        UserRow.status == "active",
                        UserRow.identity_source == "local",
                    )
                )
                or 0
            )

    def facets(self) -> tuple[int, int, int]:
        with session_scope() as session:
            base = UserRow.identity_source != "system"
            total = int(
                session.scalar(select(func.count()).select_from(UserRow).where(base))
                or 0
            )
            active = int(
                session.scalar(
                    select(func.count())
                    .select_from(UserRow)
                    .where(base, UserRow.status == "active")
                )
                or 0
            )
            disabled = int(
                session.scalar(
                    select(func.count())
                    .select_from(UserRow)
                    .where(base, UserRow.status == "disabled")
                )
                or 0
            )
            return total, active, disabled

    def list_user_ids_for_role(self, role_id: str) -> tuple[str, ...]:
        with session_scope() as session:
            rows = session.scalars(
                select(UserRoleRow.user_id)
                .where(UserRoleRow.role_id == role_id)
                .order_by(UserRoleRow.user_id)
            ).all()
            return tuple(rows)

    def create_user(
        self,
        *,
        account: str,
        display_name: str,
        password_hash: str | None,
        role_ids: Iterable[str] = (),
        assigned_by: str | None = None,
        status: UserStatus = "active",
        identity_source: IdentitySource = "local",
        email: str | None = None,
        locale: str = DEFAULT_LOCALE,
        session: Session | None = None,
        user_id: str | None = None,
    ) -> UserRecord:

        user_id = user_id or f"user_{uuid.uuid4().hex[:12]}"
        created_at = utc_now()
        try:
            if session is not None:
                return self._create_user_on(
                    session,
                    user_id=user_id,
                    account=account,
                    display_name=display_name,
                    password_hash=password_hash,
                    role_ids=normalize_role_ids(role_ids),
                    assigned_by=assigned_by,
                    status=status,
                    identity_source=identity_source,
                    email=email,
                    locale=locale,
                    created_at=created_at,
                )
            with session_scope() as owned:
                return self._create_user_on(
                    owned,
                    user_id=user_id,
                    account=account,
                    display_name=display_name,
                    password_hash=password_hash,
                    role_ids=normalize_role_ids(role_ids),
                    assigned_by=assigned_by,
                    status=status,
                    identity_source=identity_source,
                    email=email,
                    locale=locale,
                    created_at=created_at,
                )
        except IntegrityError as exc:

            raise UserAccountDuplicate() from exc

    def _create_user_on(
        self,
        session: Session,
        *,
        user_id: str,
        account: str,
        display_name: str,
        password_hash: str | None,
        role_ids: tuple[str, ...],
        assigned_by: str | None,
        status: UserStatus,
        identity_source: IdentitySource,
        email: str | None,
        locale: str,
        created_at: datetime,
    ) -> UserRecord:
        existing = session.scalar(select(UserRow).where(UserRow.account == account))
        if existing is not None:
            raise UserAccountDuplicate()
        row = UserRow(
            id=user_id,
            account=account,
            display_name=display_name,
            email=email,
            locale=locale,
            password_hash=password_hash,
            roles_revision=1,
            status=status,
            identity_source=identity_source,
            created_at=created_at,
        )
        session.add(row)
        session.flush()
        assigned_at = utc_now()
        for assigned_role_id in role_ids:
            session.add(
                UserRoleRow(
                    user_id=user_id,
                    role_id=assigned_role_id,
                    assigned_at=assigned_at,
                    assigned_by=assigned_by,
                )
            )
        session.flush()
        return _row_to_user(session, row, role_ids)

    def update_status(self, user_id: str, status: UserStatus) -> UserRecord | None:
        with session_scope() as session:
            row = session.get(UserRow, user_id)
            if row is None:
                return None
            row.status = status
            session.flush()
            return _row_to_user(session, row)

    def replace_roles(
        self,
        user_id: str,
        role_ids: Iterable[str],
        *,
        assigned_by: str | None = None,
        session: Session | None = None,
    ) -> UserRecord | None:
        wanted = normalize_role_ids(role_ids)
        if session is not None:
            return self._replace_roles_on(session, user_id, wanted, assigned_by)
        with session_scope() as owned:
            return self._replace_roles_on(owned, user_id, wanted, assigned_by)

    def _replace_roles_on(
        self,
        session: Session,
        user_id: str,
        wanted: tuple[str, ...],
        assigned_by: str | None,
    ) -> UserRecord | None:
        row = session.get(UserRow, user_id, with_for_update=True)
        if row is None:
            return None
        current = _role_ids_for(session, [user_id]).get(user_id, ())
        if current != wanted:
            session.execute(delete(UserRoleRow).where(UserRoleRow.user_id == user_id))
            assigned_at = utc_now()
            for role_id in wanted:
                session.add(
                    UserRoleRow(
                        user_id=user_id,
                        role_id=role_id,
                        assigned_at=assigned_at,
                        assigned_by=assigned_by,
                    )
                )
            row.roles_revision += 1
            session.flush()
        return _row_to_user(session, row, wanted)

    def lock_users(self, user_ids: Iterable[str], session: Session) -> None:
        ordered = tuple(sorted(set(user_ids)))
        if not ordered:
            return
        session.scalars(
            select(UserRow)
            .where(UserRow.id.in_(ordered))
            .order_by(UserRow.id)
            .with_for_update()
        ).all()

    def update_last_login(
        self, user_id: str, when: datetime, *, session: Session | None = None
    ) -> None:
        if session is not None:
            self._update_last_login_on(session, user_id, when)
            return
        with session_scope() as owned:
            self._update_last_login_on(owned, user_id, when)

    def _update_last_login_on(
        self, session: Session, user_id: str, when: datetime
    ) -> None:
        row = session.get(UserRow, user_id)
        if row is not None:
            row.last_login_at = when

    def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
        set_email: bool = False,
        locale: str | None = None,
        display_timezone: str | None = None,
        set_display_timezone: bool = False,
    ) -> UserRecord | None:

        with session_scope() as session:
            row = session.get(UserRow, user_id)
            if row is None:
                return None
            if display_name is not None:
                row.display_name = display_name
            if set_email:
                row.email = email
            if locale is not None:
                row.locale = locale
            if set_display_timezone:
                row.display_timezone = display_timezone
            session.flush()
            return _row_to_user(session, row)

    def update_identity_source(
        self,
        user_id: str,
        identity_source: IdentitySource,
        *,
        session: Session | None = None,
    ) -> UserRecord | None:
        if session is not None:
            return self._update_identity_source_on(session, user_id, identity_source)
        with session_scope() as owned:
            return self._update_identity_source_on(owned, user_id, identity_source)

    def _update_identity_source_on(
        self, session: Session, user_id: str, identity_source: IdentitySource
    ) -> UserRecord | None:
        row = session.get(UserRow, user_id)
        if row is None:
            return None
        row.identity_source = identity_source
        session.flush()
        return _row_to_user(session, row)

    def update_password_hash(
        self,
        user_id: str,
        password_hash: str | None,
        *,
        session: Session | None = None,
    ) -> UserRecord | None:
        if session is not None:
            return self._update_password_hash_on(session, user_id, password_hash)
        with session_scope() as owned:
            return self._update_password_hash_on(owned, user_id, password_hash)

    def _update_password_hash_on(
        self, session: Session, user_id: str, password_hash: str | None
    ) -> UserRecord | None:
        row = session.get(UserRow, user_id)
        if row is None:
            return None
        row.password_hash = password_hash
        session.flush()
        return _row_to_user(session, row)


def _role_ids_for(
    session: Session, user_ids: Iterable[str]
) -> dict[str, tuple[str, ...]]:
    wanted = [user_id for user_id in user_ids if user_id]
    if not wanted:
        return {}
    rows = session.execute(
        select(UserRoleRow.user_id, UserRoleRow.role_id).where(
            UserRoleRow.user_id.in_(wanted)
        )
    ).all()
    grouped: dict[str, list[str]] = {user_id: [] for user_id in wanted}
    for user_id, role_id in rows:
        grouped.setdefault(user_id, []).append(role_id)
    return {user_id: tuple(sorted(role_ids)) for user_id, role_ids in grouped.items()}


def _row_to_user(
    session: Session, row: object, role_ids: tuple[str, ...] | None = None
) -> UserRecord:
    assert isinstance(row, UserRow)
    assigned = role_ids if role_ids is not None else _role_ids_for(session, [row.id]).get(
        row.id, ()
    )
    return UserRecord(
        id=row.id,
        account=row.account,
        display_name=row.display_name,
        password_hash=row.password_hash,
        role_ids=assigned,
        status=row.status,  # type: ignore[arg-type]
        identity_source=row.identity_source,  # type: ignore[arg-type]
        email=row.email,
        locale=row.locale or DEFAULT_LOCALE,
        display_timezone=row.display_timezone,
        last_login_at=row.last_login_at,
        created_at=row.created_at,
        roles_revision=row.roles_revision,
    )

# Back-compat alias used by tests that construct MemoryUserStore as UserStore historically
UserStoreImpl = MemoryUserStore

SYSTEM_USER_ID = "usr_system"
SYSTEM_ACCOUNT = "system"


def ensure_system_user(users: UserStore) -> UserRecord:
    """Insert the system user when it is missing. Idempotent."""
    existing = users.get_by_id(SYSTEM_USER_ID)
    if existing is not None:
        return existing
    by_account = users.get_by_account(SYSTEM_ACCOUNT)
    if by_account is not None:
        return by_account
    return users.create_user(
        account=SYSTEM_ACCOUNT,
        display_name="System",
        password_hash=None,
        status="active",
        identity_source="system",
        user_id=SYSTEM_USER_ID,
    )

_memory_singleton: MemoryUserStore | None = None
_memory_lock = threading.Lock()

@lru_cache
def get_user_store() -> UserStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryUserStore()
            return _memory_singleton
    return SqlUserStore()

def reset_user_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_user_store.cache_clear()
