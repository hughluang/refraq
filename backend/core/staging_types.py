"""PostgreSQL staging column types for external SQL values.

This module is pure. It does not persist Type Mapping and it does not choose
an Entity Attribute Type's physical SQL. Callers pass an already resolved
Normalized Type when the native name needs one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_PAREN_GROUP = re.compile(r"\([^()]*\)")
_SPACE = re.compile(r"\s+")
_TRAILING_ARGS = re.compile(r"\(([^()]*)\)\s*$")
_FIRST_PRECISION = re.compile(r"\((\d+)")
_SECOND_PRECISION = re.compile(r"second\s*\(\s*(\d+)", re.IGNORECASE)
_INTERVAL_TYPE_PRECISION = re.compile(r"^interval\s*\(\s*(\d+)", re.IGNORECASE)
_FORMAT_PRECISION = re.compile(r"\((\d+)\)")
_NUMERIC_ARGS = re.compile(r"^numeric\((\d+)(?:,(\d+))?\)$")
_FRACTION_DIGITS = re.compile(r"\.(\d+)")
_VARYING_PHYSICAL_RE = re.compile(r"^(?:character varying(?:\(\d+\))?|varchar\(\d+\))$")
_NUMERIC_PHYSICAL_RE = re.compile(r"^numeric(?:\(\d+(?:,\d+)?\))?$")
_TEMPORAL_PHYSICAL_RE = re.compile(
    r"^(?:timestamp|time)\(\d+\) (?:with|without) time zone$"
)

_ZONE_NAMES = frozenset({"timestamptz", "timetz", "datetimeoffset"})
_OFFSET_KINDS = frozenset({"timestamp_with_time_zone", "time_with_offset"})
_LOCAL_DATETIME_NAMES = frozenset(
    {
        "timestamp",
        "timestamp without time zone",
        "datetime",
        "datetime2",
        "smalldatetime",
    }
)
_FORMAT_KINDS = {
    "date": "date",
    "timestamp without time zone": "local_datetime",
    "timestamp with time zone": "timestamp_with_time_zone",
    "time without time zone": "time",
    "time with time zone": "time_with_offset",
    "interval": "interval",
    "interval year to month": "interval_calendar",
    "interval day to second": "interval_fixed",
}
_PRECISION_KINDS = frozenset(
    {
        "local_datetime",
        "timestamp_with_time_zone",
        "time",
        "time_with_offset",
        "interval_fixed",
    }
)
_CLOCK_KINDS = frozenset(
    {
        "local_datetime",
        "timestamp_with_time_zone",
        "timestamp_with_local_time_zone",
        "time",
        "time_with_offset",
    }
)
_PHYSICAL_TO_NORMALIZED = {
    "text": "string",
    "smallint": "integer",
    "integer": "integer",
    "bigint": "integer",
    "real": "number",
    "double precision": "number",
    "boolean": "boolean",
    "date": "date",
    "timestamp with time zone": "timestamp",
    "timestamp without time zone": "timestamp",
    "time with time zone": "time",
    "time without time zone": "time",
    "interval": "interval",
    "bytea": "binary",
    "json": "json",
    "jsonb": "json",
}
_BASE_TYPES = {
    "string": "text",
    "integer": "bigint",
    "number": "double precision",
    "boolean": "boolean",
    "date": "date",
    "interval": "interval",
    "binary": "bytea",
    "json": "jsonb",
    "array": "jsonb",
    "unknown": "text",
}
_NUMERIC_MAX_PRECISION = 1000
_POSTGRES_FRACTIONAL_LIMIT = 6
_LTZ_TARGET_LIMIT = (
    "PostgreSQL has no type that preserves TIMESTAMP WITH LOCAL TIME ZONE"
)

__all__ = [
    "StagingColumnType",
    "canonicalize_native_type",
    "classify_temporal_native",
    "format_type_declaration",
    "normalized_type_of",
]


def canonicalize_native_type(data_type: str) -> str:
    """Lowercase, fold whitespace, and drop every parenthetical group and its contents."""
    text = str(data_type).strip().lower()
    if not text:
        return ""
    previous = None
    while previous != text:
        previous = text
        text = _PAREN_GROUP.sub("", text)
    return _SPACE.sub(" ", text).strip()


def classify_temporal_native(
    engine: str, native_type: str | None
) -> tuple[str | None, int | None]:
    """Temporal kind and fractional-second precision of one native type name.

    ``interval(p)`` and ``second(p)`` are fractional seconds. ``day(n)`` and
    ``year(n)`` are field widths and are ignored. A blank name has no kind.
    """
    if native_type is None or not str(native_type).strip():
        return None, None
    raw = str(native_type).strip()
    kind = _temporal_kind(engine, canonicalize_native_type(raw))
    if kind is None or kind in {"date", "interval_calendar"}:
        return kind, None
    return kind, _fractional_precision(raw, kind)


def format_type_declaration(physical_type: str) -> tuple[str | None, int | None]:
    """Temporal kind and fractional precision of a PostgreSQL ``format_type`` string.

    The string is the type after materialization. It is not an Oracle declaration,
    so TIMESTAMP WITH LOCAL TIME ZONE is not recognized here.
    """
    text = " ".join(str(physical_type).strip().lower().split())
    match = _FORMAT_PRECISION.search(text)
    precision = int(match.group(1)) if match is not None else None
    base = " ".join(_FORMAT_PRECISION.sub("", text).split())
    kind = _FORMAT_KINDS.get(base)
    if kind is None:
        return None, None
    if kind not in _PRECISION_KINDS:
        return kind, None
    return kind, precision


def normalized_type_of(physical_type: str) -> str:
    """Fold a ``format_type`` string back to a Normalized Type.

    Precision and time zone are dropped. ``jsonb`` lands on ``json`` because
    the physical type does not say whether the value was an array. Anything
    this table does not list is ``unknown``.
    """
    mapped = _PHYSICAL_TO_NORMALIZED.get(physical_type)
    if mapped is not None:
        return mapped
    if _VARYING_PHYSICAL_RE.fullmatch(physical_type):
        return "string"
    if _NUMERIC_PHYSICAL_RE.fullmatch(physical_type):
        return "decimal"
    if _TEMPORAL_PHYSICAL_RE.fullmatch(physical_type):
        if physical_type.startswith("timestamp"):
            return "timestamp"
        return "time"
    return "unknown"


@dataclass(frozen=True, slots=True)
class StagingColumnType:
    """One driver-independent staging column and its PostgreSQL declaration."""

    normalized_type: str
    precision: int | None = None
    scale: int | None = None
    with_time_zone: bool = False
    temporal_kind: str | None = None

    @classmethod
    def from_native_type(
        cls,
        engine: str,
        native_type: str,
        *,
        normalized_type: str,
    ) -> StagingColumnType:
        """Build from a native type name and its already resolved Normalized Type."""
        precision, scale, with_time_zone = _type_facts(native_type, normalized_type)
        temporal_kind, fractional = classify_temporal_native(engine, native_type)
        if temporal_kind is not None:
            precision = fractional
            scale = None
            with_time_zone = temporal_kind in _OFFSET_KINDS
        return cls(
            normalized_type=normalized_type,
            precision=precision,
            scale=scale,
            with_time_zone=with_time_zone,
            temporal_kind=temporal_kind,
        )

    @classmethod
    def from_postgres_format_type(cls, physical_type: str) -> StagingColumnType:
        """Fold one PostgreSQL ``format_type`` string back into a staging column."""
        normalized = normalized_type_of(physical_type)
        temporal_kind, temporal_precision = format_type_declaration(physical_type)
        precision: int | None = temporal_precision
        scale: int | None = None
        with_time_zone = temporal_kind in _OFFSET_KINDS
        if temporal_kind is None and normalized == "decimal":
            precision, scale = _decimal_format_facts(physical_type)
        return cls(
            normalized_type=normalized,
            precision=precision,
            scale=scale,
            with_time_zone=with_time_zone,
            temporal_kind=temporal_kind,
        )

    def postgres_type(self) -> str:
        """PostgreSQL type for this column.

        Fractional precision 0–6 is a typmod. ``timestamp_with_local_time_zone``
        has no PostgreSQL type; callers reject that declaration before SQL.
        """
        if self.temporal_kind == "timestamp_with_local_time_zone":
            raise ValueError(
                "postgresql cannot preserve timestamp with local time zone"
            )
        if self.normalized_type == "decimal":
            return _numeric(self.precision, self.scale)
        if self.normalized_type == "timestamp" or self.temporal_kind in {
            "local_datetime",
            "timestamp_with_time_zone",
        }:
            zoned = _zoned(
                self.temporal_kind,
                self.with_time_zone,
                zoned_kind="timestamp_with_time_zone",
            )
            base = "timestamp with time zone" if zoned else "timestamp without time zone"
            return _temporal_typmod(base, self.precision)
        if self.normalized_type == "time" or self.temporal_kind in {
            "time",
            "time_with_offset",
        }:
            zoned = _zoned(
                self.temporal_kind,
                self.with_time_zone,
                zoned_kind="time_with_offset",
            )
            base = "time with time zone" if zoned else "time without time zone"
            return _temporal_typmod(base, self.precision)
        physical = _BASE_TYPES.get(self.normalized_type)
        if physical is None:
            raise ValueError(f"unknown normalized type: {self.normalized_type!r}")
        return physical

    def target_conflict(self) -> dict[str, Any] | None:
        """Problem Details members when PostgreSQL cannot store this declaration."""
        if self.temporal_kind is None:
            return None
        declaration = {
            "temporal_kind": self.temporal_kind,
            "precision": self.precision,
        }
        if self.temporal_kind == "timestamp_with_local_time_zone":
            return {
                "declaration": declaration,
                "value": None,
                "target_limit": _LTZ_TARGET_LIMIT,
            }
        if (
            self.precision is not None
            and isinstance(self.precision, int)
            and not isinstance(self.precision, bool)
            and self.precision > _POSTGRES_FRACTIONAL_LIMIT
        ):
            return {
                "declaration": declaration,
                "value": None,
                "target_limit": _POSTGRES_FRACTIONAL_LIMIT,
            }
        return None

    def value_conflict(self, value: Any) -> dict[str, Any] | None:
        """Problem Details members when ``value`` is finer than this declaration.

        Trailing zeros do not count. An unknown precision, or a value this
        method cannot read, is not a conflict.
        """
        if self.temporal_kind is None or value is None:
            return None
        if isinstance(self.precision, bool) or not isinstance(self.precision, int):
            return None
        text = _fraction_text(value)
        if text is None:
            return None
        digits = _fraction_digits(value, text).rstrip("0")
        if len(digits) <= self.precision:
            return None
        return {
            "declaration": {
                "temporal_kind": self.temporal_kind,
                "precision": self.precision,
            },
            "value": text,
            "target_limit": self.precision,
        }


def _temporal_kind(engine: str, folded: str) -> str | None:
    if folded == "timestamp with local time zone":
        return "timestamp_with_local_time_zone"
    if folded in {"timestamp with time zone", "timestamptz", "datetimeoffset"}:
        return "timestamp_with_time_zone"
    if folded in {"time with time zone", "timetz"}:
        return "time_with_offset"
    if folded == "interval year to month":
        return "interval_calendar"
    if folded == "interval day to second":
        return "interval_fixed"
    if folded == "interval":
        return "interval"
    if folded in {"time", "time without time zone"}:
        return "time"
    if engine == "oracle" and folded == "date":
        return "local_datetime"
    if folded == "date":
        return "date"
    if engine == "mssql" and folded == "timestamp":
        return None
    if folded in _LOCAL_DATETIME_NAMES:
        return "local_datetime"
    return None


def _fractional_precision(native_type: str, kind: str) -> int | None:
    if kind in {"interval", "interval_fixed"}:
        second = _SECOND_PRECISION.search(native_type)
        if second is not None:
            return int(second.group(1))
        # day(2) and year(2) are field widths, not fractional seconds.
        own = _INTERVAL_TYPE_PRECISION.match(native_type.strip())
        if own is not None:
            return int(own.group(1))
        return None
    if kind not in _CLOCK_KINDS:
        return None
    groups = _FIRST_PRECISION.findall(native_type)
    if not groups:
        return None
    return int(groups[0])


def _type_facts(
    native_type: str, normalized: str
) -> tuple[int | None, int | None, bool]:
    folded = canonicalize_native_type(native_type)
    with_time_zone = "without time zone" not in folded and (
        "with time zone" in folded or folded in _ZONE_NAMES
    )
    if normalized != "decimal":
        return None, None, with_time_zone
    match = _TRAILING_ARGS.search(str(native_type).strip())
    if match is None:
        return None, None, with_time_zone
    numbers: list[int] = []
    for part in match.group(1).split(","):
        text = part.strip()
        if not text.isdigit():
            return None, None, with_time_zone
        numbers.append(int(text))
    if len(numbers) == 1:
        return numbers[0], None, with_time_zone
    if len(numbers) == 2:
        return numbers[0], numbers[1], with_time_zone
    return None, None, with_time_zone


def _decimal_format_facts(physical_type: str) -> tuple[int | None, int | None]:
    match = _NUMERIC_ARGS.fullmatch(physical_type)
    if match is None:
        return None, None
    precision = int(match.group(1))
    scale = int(match.group(2)) if match.group(2) is not None else None
    return precision, scale


def _zoned(temporal_kind: str | None, with_time_zone: bool, *, zoned_kind: str) -> bool:
    if temporal_kind == zoned_kind:
        return True
    if temporal_kind is None:
        return with_time_zone
    return False


def _temporal_typmod(base: str, precision: int | None) -> str:
    if precision is None:
        return base
    if isinstance(precision, bool) or not isinstance(precision, int):
        raise ValueError("temporal precision must be an integer")
    if precision < 0 or precision > _POSTGRES_FRACTIONAL_LIMIT:
        raise ValueError("temporal precision is out of range")
    name, _, rest = base.partition(" ")
    return f"{name}({precision}) {rest}"


def _numeric(precision: int | None, scale: int | None) -> str:
    if precision is None and scale is None:
        return "numeric"
    if precision is None or isinstance(precision, bool) or not isinstance(precision, int):
        raise ValueError("decimal precision is required when scale is set")
    if precision < 1 or precision > _NUMERIC_MAX_PRECISION:
        raise ValueError("decimal precision is out of range")
    if scale is None:
        scale = 0
    if isinstance(scale, bool) or not isinstance(scale, int):
        raise ValueError("decimal scale must be an integer")
    if scale < 0 or scale > precision:
        raise ValueError("decimal scale is out of range")
    return f"numeric({precision},{scale})"


def _fraction_text(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return value
    return None


def _fraction_digits(value: Any, text: str) -> str:
    if isinstance(value, datetime):
        return f"{value.microsecond:06d}"
    match = _FRACTION_DIGITS.search(text)
    if match is None:
        return ""
    return match.group(1)
