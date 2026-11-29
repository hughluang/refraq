"""Closed Normalized Type vocabulary."""

from __future__ import annotations

__all__ = [
    "CLOSED_NORMALIZED_TYPES",
    "PATCHABLE_NORMALIZED_TYPES",
]

CLOSED_NORMALIZED_TYPES: frozenset[str] = frozenset(
    {
        "string",
        "integer",
        "number",
        "decimal",
        "boolean",
        "date",
        "timestamp",
        "time",
        "interval",
        "binary",
        "json",
        "array",
        "unknown",
    }
)
PATCHABLE_NORMALIZED_TYPES: frozenset[str] = CLOSED_NORMALIZED_TYPES - {"unknown"}
