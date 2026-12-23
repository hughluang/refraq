"""Role and permission catalog schemas for the Management Foundation."""

from __future__ import annotations

from pydantic import BaseModel, Field

from backend.admin.permissions import PermissionDefinition
from backend.core.pagination import OffsetPage


class PermissionCatalogResponse(BaseModel):
    catalog_revision: str
    items: list[PermissionDefinition]


class RoleSummary(BaseModel):
    id: str
    key: str
    name: str
    permissions: list[str]
    locked: bool
    user_count: int
    revision: int


class RoleListResponse(OffsetPage[RoleSummary]):
    pass


class RoleResponse(BaseModel):
    role: RoleSummary


class CreateRoleRequest(BaseModel):
    catalog_revision: str
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    permissions: list[str] = Field(default_factory=list)


class UpdateRoleRequest(BaseModel):
    base_revision: int = Field(ge=1, strict=True)
    catalog_revision: str
    name: str | None = Field(default=None, min_length=1, max_length=64)
    permissions: list[str] | None = None


class PreviewRoleRequest(BaseModel):
    permissions: list[str] = Field(default_factory=list)
