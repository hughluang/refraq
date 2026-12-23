"""ReadScope is the only narrow parser, and it rejects unheld identities."""

from __future__ import annotations

import pytest

from backend.entity.access.facts import Narrow, Person
from backend.entity.access.scope import resolve_scope
from backend.entity.errors import EntityRequestInvalid


def _person() -> Person:
    return Person(user_id="user_1", role_ids=("role_1",), group_ids=("grp_1",))


def test_omitted_narrow_is_unrestricted() -> None:
    scope = resolve_scope(_person(), None)
    assert scope.narrow is None
    assert scope.person.user_id == "user_1"


def test_held_identities() -> None:
    person = _person()
    assert resolve_scope(person, {"type": "user"}).narrow == Narrow("user")
    assert resolve_scope(person, {"type": "role", "id": "role_1"}).narrow == Narrow(
        "role", "role_1"
    )
    assert resolve_scope(person, {"type": "group", "id": "grp_1"}).narrow == Narrow(
        "group", "grp_1"
    )


@pytest.mark.parametrize(
    "raw",
    [
        "role",
        {"type": "team"},
        {"type": "role", "id": "role_other"},
        {"type": "group", "id": "grp_other"},
        {"type": "user", "id": "user_other"},
        {"type": "role", "id": "role_1", "extra": True},
    ],
)
def test_unheld_or_malformed_narrow_is_request_invalid(raw: object) -> None:
    with pytest.raises(EntityRequestInvalid) as caught:
        resolve_scope(_person(), raw)
    assert caught.value.code == "REQUEST_INVALID"
    assert caught.value.http_status == 422
