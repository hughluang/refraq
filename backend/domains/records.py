"""In-memory Business Domain record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class DomainRecord:
    id: str
    name: str
    name_key: str
    description: str | None
    parent_id: str | None
    sort_order: int
    created_at: datetime
    updated_at: datetime
