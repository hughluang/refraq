"""Opaque identifiers for Business Domain records."""

from __future__ import annotations

import uuid

__all__ = ["new_domain_id"]


def new_domain_id() -> str:
    return f"dom_{uuid.uuid4().hex[:12]}"
