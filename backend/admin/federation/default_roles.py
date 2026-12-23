"""Identity Provider default Role eligibility and its PostgreSQL projection."""

from sqlalchemy import Text, and_
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.sql.elements import ColumnElement

from backend.admin.models import RoleRow
from backend.admin.permissions import GRANTING_PERMISSIONS
from backend.admin.role_store import RoleRecord
from backend.admin.roles import SUPER_ADMIN_KEY, effective_permissions


def eligible(role: RoleRecord) -> bool:
    return GRANTING_PERMISSIONS.isdisjoint(effective_permissions(role))


def eligible_sql() -> ColumnElement[bool]:
    # The System Role effectively holds the entire catalog even when stored empty.
    return and_(
        RoleRow.key != SUPER_ADMIN_KEY,
        ~RoleRow.permissions.has_any(array(sorted(GRANTING_PERMISSIONS), type_=Text)),
    )
