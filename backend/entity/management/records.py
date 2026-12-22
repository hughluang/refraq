"""Entity Membership records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

SUBJECT_TYPES = frozenset({"user", "role", "group"})
CAPABILITIES = ("definition", "access_policy")
CAPABILITY_SET = frozenset(CAPABILITIES)


@dataclass(frozen=True, slots=True)
class MembershipRecord:
    id: str
    entity_id: str
    subject_type: str
    subject_id: str
    definition: bool
    access_policy: bool
    created_at: datetime
    updated_at: datetime

    def capabilities(self) -> tuple[str, ...]:
        items: list[str] = []
        if self.definition:
            items.append("definition")
        if self.access_policy:
            items.append("access_policy")
        return tuple(items)
