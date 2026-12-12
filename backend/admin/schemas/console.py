"""Console navigation and module-identity response schemas."""

from __future__ import annotations

from typing import Any, List, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.admin.console.catalog import ModuleIdentity
from backend.core.time import Instant


class NavigationModuleResponse(BaseModel):
    id: str
    label_key: str
    route: str


class NavigationWorkspaceResponse(BaseModel):
    id: str
    label_key: str
    icon: str
    route: str
    modules: list[NavigationModuleResponse]


class NavigationSectionResponse(BaseModel):
    id: str
    label_key: str | None
    workspaces: list[NavigationWorkspaceResponse]


class NavigationResponse(BaseModel):
    sections: list[NavigationSectionResponse]
    utilities: list[NavigationModuleResponse]


class RouteAliasResponse(BaseModel):
    path: str
    action: str


class ModuleRoutesResponse(BaseModel):
    list: str | None = None
    create: str | None = None
    edit: str | None = None
    show: str | None = None
    aliases: List[RouteAliasResponse] = Field(default_factory=list)


class ModuleActionsResponse(BaseModel):
    list: str | list[str]
    create: str | list[str] | None = None
    edit: str | list[str] | None = None
    delete: str | list[str] | None = None
    show: str | list[str] | None = None
    sample: str | list[str] | None = None


class ModuleIdentityResponse(BaseModel):
    id: str
    label_key: str
    icon: str | None = None
    routes: ModuleRoutesResponse
    actions: ModuleActionsResponse


class ModuleIdentitiesResponse(BaseModel):
    modules: list[ModuleIdentityResponse] = Field(default_factory=list)

    @classmethod
    def from_catalog(cls, modules: tuple[ModuleIdentity, ...]) -> ModuleIdentitiesResponse:
        return cls.model_validate({"modules": modules}, from_attributes=True)


class DashboardWindowSpecOut(BaseModel):
    kind: str
    category: Literal["health", "signals", "business", "operations"]
    title_key: str
    description_key: str
    allow_multiple: bool
    default_w: int
    default_h: int
    min_w: int
    min_h: int
    max_w: int
    max_h: int


class DashboardLayoutItemOut(BaseModel):
    id: str
    kind: str
    x: int
    y: int
    w: int
    h: int
    config: dict[str, Any] = Field(default_factory=dict)


class DashboardLayoutResponse(BaseModel):
    is_customized: bool
    schema_version: int
    updated_at: Instant | None = None
    items: list[DashboardLayoutItemOut] = Field(default_factory=list)
    catalog: list[DashboardWindowSpecOut] = Field(default_factory=list)


class DashboardLayoutItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    x: int
    y: int
    w: int
    h: int
    config: dict[str, Any] = Field(default_factory=dict)


class DashboardLayoutUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    items: list[DashboardLayoutItemIn] = Field(default_factory=list)


class DashboardSignalItemOut(BaseModel):
    id: str
    domain: str
    severity: Literal["danger", "warning", "info"]
    code: str
    title: str
    meta: str | None = None
    href: str
    occurred_at: Instant | None = None


class DashboardSignalsResponse(BaseModel):
    total: int
    items: list[DashboardSignalItemOut] = Field(default_factory=list)
