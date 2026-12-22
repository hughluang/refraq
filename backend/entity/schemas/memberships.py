"""HTTP shapes for Entity Membership."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from backend.core.time import Instant


class MembershipSubjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    id: str = Field(min_length=1, max_length=64)


class MembershipCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: MembershipSubjectIn
    capabilities: list[str]


class MembershipPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: list[str]


class MembershipSubjectOut(BaseModel):
    type: str
    id: str
    display_name: str | None
    missing: bool
    account: str | None = None


class MembershipOut(BaseModel):
    id: str
    entity_id: str
    subject: MembershipSubjectOut
    capabilities: list[str]
    created_at: Instant
    updated_at: Instant


class MembershipListResponse(BaseModel):
    items: list[MembershipOut]


class MembershipResponse(BaseModel):
    membership: MembershipOut
