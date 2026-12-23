"""Federation HTTP schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.admin.federation.service import ExistingUserTarget, NewUserTarget
from backend.admin.federation.spec import AdmissionMode
from backend.admin.schemas.user import UserSummary
from backend.core.pagination import OffsetPage
from backend.core.time import Instant

ProtocolName = Literal["oidc"]
ScimSubjectSource = Literal["external_id", "user_name"]


class GroupMappingIn(BaseModel):
    external_group: str = Field(min_length=1, max_length=256)
    group_key: str = Field(min_length=1, max_length=63)


class ProviderCreateIn(BaseModel):
    protocol: ProtocolName = "oidc"
    display_name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    issuer: str = Field(min_length=1, max_length=512)
    console_sso_enabled: bool | None = None
    client_id: str | None = Field(default=None, max_length=256)
    client_secret: str | None = Field(default=None, max_length=4096)
    scopes: list[str] | None = None
    admission_mode: AdmissionMode | None = None
    auto_provision: bool = False
    group_claim: str | None = None
    group_allowlist: list[str] | None = None
    group_mappings: list[GroupMappingIn] | None = None
    scim_subject_source: ScimSubjectSource | None = None
    default_role_id: str | None = None

    def config_payload(self) -> dict[str, object]:
        data: dict[str, object] = {
            "issuer": self.issuer,
            "auto_provision": self.auto_provision,
        }
        if self.console_sso_enabled is not None:
            data["console_sso_enabled"] = self.console_sso_enabled
        if self.client_id is not None:
            data["client_id"] = self.client_id
        if self.client_secret is not None:
            data["client_secret"] = self.client_secret
        if self.scopes is not None:
            data["scopes"] = self.scopes
        if self.admission_mode is not None:
            data["admission_mode"] = self.admission_mode
        if self.group_claim is not None:
            data["group_claim"] = self.group_claim
        if self.group_allowlist is not None:
            data["group_allowlist"] = self.group_allowlist
        if self.group_mappings is not None:
            data["group_mappings"] = [item.model_dump() for item in self.group_mappings]
        if self.scim_subject_source is not None:
            data["scim_subject_source"] = self.scim_subject_source
        if self.default_role_id is not None:
            data["default_role_id"] = self.default_role_id
        return data


class ProviderPatchIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    enabled: bool | None = None
    issuer: str | None = Field(default=None, min_length=1, max_length=512)
    console_sso_enabled: bool | None = None
    client_id: str | None = Field(default=None, max_length=256)
    client_secret: str | None = Field(default=None, max_length=4096)
    scopes: list[str] | None = None
    admission_mode: AdmissionMode | None = None
    auto_provision: bool | None = None
    group_claim: str | None = None
    group_allowlist: list[str] | None = None
    group_mappings: list[GroupMappingIn] | None = None
    scim_subject_source: ScimSubjectSource | None = None
    default_role_id: str | None = None

    def config_payload(self) -> dict[str, object]:
        data: dict[str, object] = {}
        mapping = {
            "issuer": self.issuer,
            "console_sso_enabled": self.console_sso_enabled,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scopes": self.scopes,
            "admission_mode": self.admission_mode,
            "auto_provision": self.auto_provision,
            "group_claim": self.group_claim,
            "group_allowlist": self.group_allowlist,
            "group_mappings": (
                [item.model_dump() for item in self.group_mappings]
                if self.group_mappings is not None
                else None
            ),
            "scim_subject_source": self.scim_subject_source,
        }
        if "default_role_id" in self.model_fields_set:
            data["default_role_id"] = self.default_role_id
        for key, value in mapping.items():
            if value is not None:
                data[key] = value
        return data


class ProviderOut(BaseModel):
    id: str
    protocol: ProtocolName
    display_name: str
    issuer: str
    enabled: bool
    console_sso_enabled: bool = True
    admission_mode: AdmissionMode = "manual"
    auto_provision: bool
    group_claim: str
    group_allowlist: list[str]
    group_mappings: list[GroupMappingIn] = Field(default_factory=list)
    scim_subject_source: ScimSubjectSource = "external_id"
    default_role_id: str | None
    scopes: list[str]
    client_id: str
    client_secret_configured: bool
    bound_user_count: int = 0
    oauth_client_count: int = 0
    active_scim_token_count: int = 0
    callback_url: str | None = None
    created_at: Instant | None = None
    updated_at: Instant | None = None


class ProviderDiscoverPreviewIn(BaseModel):
    issuer: str = Field(min_length=1, max_length=512)


class ProviderResponse(BaseModel):
    provider: ProviderOut


class ProviderList(OffsetPage[ProviderOut]):
    pass


class ProviderSpecResponse(BaseModel):
    protocol: ProtocolName
    spec: dict[str, Any]


class ProviderTestResponse(BaseModel):
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    authorization_response_iss_parameter_supported: bool
    group_claim: str


class ProviderDeleteResponse(BaseModel):
    bound_user_count: int


class PublicProviderOut(BaseModel):
    id: str
    display_name: str
    protocol: ProtocolName = "oidc"


class PublicProviderList(BaseModel):
    items: list[PublicProviderOut]


class PendingOut(BaseModel):
    id: str
    issuer: str
    subject: str
    provider_id: str | None
    account_hint: str
    email: str | None
    display_name: str | None
    groups: list[str]
    admission_reason: str
    attempt_count: int
    first_seen_at: Instant
    last_attempt_at: Instant
    expires_at: Instant


class PendingList(OffsetPage[PendingOut]):
    pass


class CreateFederatedUserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=256)
    role_ids: list[str] = Field(min_length=1)


class ClaimPendingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str | None = None
    create_user: CreateFederatedUserIn | None = None

    @model_validator(mode="after")
    def exactly_one_target(self) -> "ClaimPendingIn":
        if (self.user_id is None) == (self.create_user is None):
            raise ValueError("Exactly one of user_id or create_user is required")
        return self

    def target(self) -> ExistingUserTarget | NewUserTarget:
        if self.user_id is not None:
            return ExistingUserTarget(self.user_id)
        created = self.create_user
        assert created is not None
        return NewUserTarget(
            account=created.account,
            display_name=created.display_name,
            email=created.email,
            role_ids=tuple(created.role_ids),
        )


class ClaimPendingResponse(BaseModel):
    user: UserSummary


class UnfederateIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class UnfederateResponse(BaseModel):
    user: UserSummary
