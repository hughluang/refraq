"""Display-name and description rules for a Business Domain."""

from __future__ import annotations

import unicodedata

from precis_i18n import get_profile

from backend.domains.errors import DomainDescriptionInvalid, DomainNameInvalid

_PRESERVED = get_profile("NicknameCasePreserved")
_MAPPED = get_profile("NicknameCaseMapped")

_RAW_MAX = 256
_NAME_MAX = 64
_DESCRIPTION_RAW_MAX = 8192
_DESCRIPTION_MAX = 2000


def enforce_domain_name(value: str) -> tuple[str, str]:
    """Return ``(display name, comparison form)`` or raise ``DomainNameInvalid``."""

    if len(value) > _RAW_MAX:
        raise DomainNameInvalid()
    try:
        display = _PRESERVED.enforce(value)
        comparison = _MAPPED.enforce(value)
    except UnicodeError as exc:
        raise DomainNameInvalid() from exc
    if len(display) > _NAME_MAX:
        raise DomainNameInvalid()
    return display, comparison


def enforce_domain_description(value: str | None) -> str | None:
    """Trim a description. Empty means absent. Raise ``DomainDescriptionInvalid``."""

    if value is None:
        return None
    if len(value) > _DESCRIPTION_RAW_MAX:
        raise DomainDescriptionInvalid()
    trimmed = value.strip()
    if trimmed == "":
        return None
    if len(trimmed) > _DESCRIPTION_MAX or _has_control(trimmed):
        raise DomainDescriptionInvalid()
    return trimmed


def _has_control(value: str) -> bool:
    return any(unicodedata.category(char) == "Cc" for char in value)
