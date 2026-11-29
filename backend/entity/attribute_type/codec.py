"""Row encode and decode shared by Attribute Type objects.

Callers pass already-resolved dictionary codes. This module does not import a store.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time
from decimal import Context, Decimal
from typing import Any

from backend.core.time import format_instant, parse_instant
from backend.entity.errors import EntityRowInvalid
from psycopg.types.json import Jsonb

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(
    r"^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.(\d{1,6}))?)?$"
)
_BIGINT_MIN = -(2**63)
_BIGINT_MAX = 2**63 - 1
_BIGINT_DIGIT_LIMIT = 19
USER_ID_MAX_LENGTH = 64
_DECIMAL_TEXT_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


def encode_string(attr: Any, raw: Any, **_unused: Any) -> str:
    if not isinstance(raw, str):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a string")
    assert attr.max_length is not None
    if len(raw) > attr.max_length:
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' exceeds max_length {attr.max_length}"
        )
    return raw


def encode_text(attr: Any, raw: Any, **_unused: Any) -> str:
    if not isinstance(raw, str):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a string")
    return raw


def encode_bigint(
    attr: Any,
    raw: Any,
    *,
    coerce_exact_numeric: bool = False,
    **_unused: Any,
) -> int:
    if isinstance(raw, bool):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be an integer")
    if isinstance(raw, int):
        return _bigint_range(attr, raw)
    if not coerce_exact_numeric:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be an integer")
    dec = _exact_decimal(raw)
    if dec is None or not dec.is_finite():
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be an integer")
    integer_digits, effective_scale = _decimal_bounds(dec)
    if effective_scale != 0:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be an integer")
    if integer_digits > _BIGINT_DIGIT_LIMIT:
        raise EntityRowInvalid(f"Attribute '{attr.name}' is out of BIGINT range")
    return _bigint_range(attr, int(dec))


def encode_decimal(attr: Any, raw: Any, **_unused: Any) -> Decimal:
    assert attr.precision is not None and attr.scale is not None
    if isinstance(raw, bool):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a decimal")
    if isinstance(raw, int):
        # 4 > log2(10), so this never rejects a value that fits the integer budget.
        allowed = attr.precision - attr.scale
        if raw.bit_length() > allowed * 4:
            raise EntityRowInvalid(
                f"Attribute '{attr.name}' exceeds precision/scale"
            )
        value = Decimal(raw)
    elif isinstance(raw, float):
        value = Decimal(str(raw))
    else:
        parsed = _exact_decimal(raw)
        if parsed is None:
            raise EntityRowInvalid(f"Attribute '{attr.name}' must be a decimal")
        value = parsed
    if not value.is_finite():
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be finite")
    integer_digits, effective_scale = _decimal_bounds(value)
    if effective_scale > attr.scale or integer_digits > attr.precision - attr.scale:
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' exceeds precision/scale"
        )
    if value.is_zero():
        return Decimal((0, (0,), -attr.scale))
    return Context(prec=attr.precision).quantize(
        value, Decimal((0, (1,), -attr.scale))
    )


def encode_number(
    attr: Any,
    raw: Any,
    *,
    coerce_exact_numeric: bool = False,
    **_unused: Any,
) -> float:
    if isinstance(raw, bool):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a number")
    if isinstance(raw, (int, float)):
        return _finite_number(attr, raw)
    if not coerce_exact_numeric:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a number")
    dec = _exact_decimal(raw)
    if dec is None:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a number")
    return _finite_number(attr, dec)


def _bigint_range(attr: Any, raw: int) -> int:
    if raw < _BIGINT_MIN or raw > _BIGINT_MAX:
        raise EntityRowInvalid(f"Attribute '{attr.name}' is out of BIGINT range")
    return raw


def _finite_number(attr: Any, raw: Any) -> float:
    try:
        num = float(raw)
    except OverflowError as exc:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be finite") from exc
    if math.isnan(num) or math.isinf(num):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be finite")
    return num


def _exact_decimal(raw: Any) -> Decimal | None:
    """Decimal or canonical decimal text. A float is never exact."""
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, str) and _DECIMAL_TEXT_RE.fullmatch(raw):
        return Decimal(raw)
    return None


def _decimal_bounds(value: Decimal) -> tuple[int, int]:
    """Integer-digit count and fractional scale after trailing zeros.

    A zero of any exponent is ``(0, 0)``. The coefficient is not expanded.
    """
    if value.is_zero():
        return 0, 0
    _sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)
    trailing = 0
    for digit in reversed(digits):
        if digit != 0:
            break
        trailing += 1
    normalized = exponent + trailing
    scale = -normalized if normalized < 0 else 0
    return max(0, len(digits) + exponent), scale


def encode_boolean(attr: Any, raw: Any, **_unused: Any) -> bool:
    if not isinstance(raw, bool):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a boolean")
    return raw


def encode_date(attr: Any, raw: Any, **_unused: Any) -> date:
    if not isinstance(raw, str) or not _DATE_RE.match(raw):
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' must be YYYY-MM-DD"
        ) from exc


def encode_timestamp(attr: Any, raw: Any, **_unused: Any) -> datetime:
    if not isinstance(raw, str):
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' must be an RFC 3339 timestamp"
        )
    try:
        return parse_instant(raw)
    except ValueError as exc:
        if str(exc).startswith("Instant requires an offset"):
            raise EntityRowInvalid(
                f"Attribute '{attr.name}' timestamp must include an offset"
            ) from exc
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' must be an RFC 3339 timestamp"
        ) from exc


def encode_time(attr: Any, raw: Any, **_unused: Any) -> time:
    if not isinstance(raw, str) or not _TIME_RE.match(raw):
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' must be HH:MM[:SS[.ffffff]]"
        )
    try:
        return time.fromisoformat(raw)
    except ValueError as exc:
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' must be HH:MM[:SS[.ffffff]]"
        ) from exc


def encode_json(attr: Any, raw: Any, **_unused: Any) -> Jsonb:
    del attr
    return Jsonb(raw)


def encode_dictionary(
    attr: Any,
    raw: Any,
    *,
    codes: Any = None,
    as_filter: bool = False,
    **_unused: Any,
) -> str:
    if not isinstance(raw, str):
        if as_filter:
            raise EntityRowInvalid(
                f"Attribute '{attr.name}' filter value must be a string"
            )
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a string code")
    allowed = frozenset(codes or ())
    if raw not in allowed:
        if as_filter:
            raise EntityRowInvalid(
                f"Attribute '{attr.name}' filter code is not in the head snapshot"
            )
        raise EntityRowInvalid(f"Attribute '{attr.name}' code is not writable")
    return raw


def encode_user(attr: Any, raw: Any, **_unused: Any) -> str:
    """Shape only. Whether the User exists is checked by the write path."""
    if not isinstance(raw, str) or not raw:
        raise EntityRowInvalid(f"Attribute '{attr.name}' must be a User id string")
    if len(raw) > USER_ID_MAX_LENGTH:
        raise EntityRowInvalid(
            f"Attribute '{attr.name}' User id exceeds {USER_ID_MAX_LENGTH} characters"
        )
    return raw


def decode_text(_attr: Any, value: Any) -> str:
    return str(value)


def decode_bigint(_attr: Any, value: Any) -> int:
    return int(value)


def decode_decimal(_attr: Any, value: Any) -> str:
    return format(Decimal(str(value)), "f")


def decode_number(_attr: Any, value: Any) -> float | None:
    num = float(value)
    if math.isnan(num) or math.isinf(num):
        return None
    return num


def decode_boolean(_attr: Any, value: Any) -> bool:
    return bool(value)


def decode_date(_attr: Any, value: Any) -> str:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    return str(value)[:10]


def decode_timestamp(_attr: Any, value: Any) -> str:
    if isinstance(value, datetime):
        return format_instant(value)
    return str(value)


def decode_time(_attr: Any, value: Any) -> str:
    if isinstance(value, time):
        return value.isoformat()
    return str(value)


def decode_json(_attr: Any, value: Any) -> Any:
    return value
