"""One caller's read scope: the person and the identity they are viewing as.

Every read path that can narrow takes a ``ReadScope``. Paths that are not
allowed to narrow pass ``narrow=None`` so a missing argument cannot silently
fall back to the caller's full read shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from backend.entity.access.facts import Narrow, Person
from backend.entity.errors import EntityRequestInvalid
from backend.entity.schemas.access import NarrowIn

__all__ = ["ReadScope", "resolve_scope"]


@dataclass(frozen=True, slots=True)
class ReadScope:
    person: Person
    narrow: Narrow | None


def resolve_scope(person: Person, raw_narrow: Any) -> ReadScope:
    """Validate ``narrow`` and return the scope it names.

    ``None`` is the unrestricted scope. A value that is not an object, carries
    unknown fields, names a type other than user, role, or group, or names an
    identity ``person`` does not hold is ``422 REQUEST_INVALID``.
    """
    if raw_narrow is None:
        return ReadScope(person=person, narrow=None)
    if not isinstance(raw_narrow, dict):
        raise EntityRequestInvalid("narrow must be an object")
    try:
        parsed = NarrowIn.model_validate(raw_narrow)
    except ValidationError as exc:
        raise EntityRequestInvalid(_structure_message(exc)) from exc
    return ReadScope(person=person, narrow=_held_identity(person, parsed))


def _held_identity(person: Person, parsed: NarrowIn) -> Narrow:
    if parsed.type == "user":
        if parsed.id not in (None, person.user_id):
            raise EntityRequestInvalid("narrow user id must be the subject")
        return Narrow("user")
    if parsed.type == "role":
        if not isinstance(parsed.id, str) or parsed.id not in person.role_ids:
            raise EntityRequestInvalid("narrow role is not an identity of the subject")
        return Narrow("role", parsed.id)
    if not isinstance(parsed.id, str) or parsed.id not in person.group_ids:
        raise EntityRequestInvalid("narrow group is not an identity of the subject")
    return Narrow("group", parsed.id)


def _structure_message(exc: ValidationError) -> str:
    extras: list[str] = []
    for err in exc.errors():
        loc = err.get("loc") or ()
        if err.get("type") == "extra_forbidden" and loc:
            extras.append(str(loc[-1]))
            continue
        if loc == ("type",):
            return "narrow type must be user, role, or group"
    if extras:
        return f"Unknown narrow field(s): {', '.join(sorted(extras))}"
    return "narrow is invalid"
