"""User management schemas for the Management Foundation."""

from __future__ import annotations

from backend.core.pagination import OffsetPage
from backend.core.time import Instant
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

UserStatus = Literal["active", "disabled"]
IdentitySource = Literal["local", "oidc", "system"]


class RoleRef(BaseModel):
    id: str
    key: str
    name: str


class UserSummary(BaseModel):
    id: str
    account: str
    display_name: str
    email: str | None = None
    locale: str = "en-US"
    display_timezone: str | None = None
    roles: list[RoleRef] = []
    roles_revision: int = 1
    status: UserStatus
    identity_source: IdentitySource
    last_login_at: Instant | None = None


class UserListResponse(OffsetPage[UserSummary]):
    pass


class UserFacetsResponse(BaseModel):
    total: int
    active: int
    disabled: int
    federated_bound_users: int
    pending_identities_active: int


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    role_ids: list[str] | None = None
    email: str | None = Field(default=None, max_length=256)
    locale: str | None = Field(default=None, max_length=16)


class CreateUserResponse(BaseModel):
    user: UserSummary


class GetUserResponse(BaseModel):
    user: UserSummary


class UpdateStatusRequest(BaseModel):
    # Validated against active|disabled in the router for USER_INVALID_STATUS.
    status: str


class UpdateStatusResponse(BaseModel):
    user: UserSummary


class UpdateRoleResponse(BaseModel):
    user: UserSummary


class ReplaceRolesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_ids: list[str]
    base_revision: int = Field(ge=1)


class RoleAssignmentUser(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    base_revision: int = Field(ge=1)


class PatchRoleAssignmentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    users: list[RoleAssignmentUser] = Field(min_length=1, max_length=200)
    add_role_ids: list[str] = Field(default_factory=list)
    remove_role_ids: list[str] = Field(default_factory=list)


class PreviewRoleAssignmentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str | None = None
    role_ids: list[str] | None = None
    base_revision: int | None = Field(default=None, ge=1)
    users: list[RoleAssignmentUser] | None = None
    add_role_ids: list[str] = Field(default_factory=list)
    remove_role_ids: list[str] = Field(default_factory=list)


class EffectivePermissionItem(BaseModel):
    permission: str
    role_ids: list[str]


class EffectivePermissionsResponse(BaseModel):
    items: list[EffectivePermissionItem]


class UserLabelsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=200)


class UserLabelOut(BaseModel):
    id: str
    display_name: str
    account: str


class UserLabelsResponse(BaseModel):
    items: list[UserLabelOut]
