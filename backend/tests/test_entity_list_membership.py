"""List membership matches definition visibility and does not compile views."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.admin.roles import create_role, seed_roles
from backend.admin.role_store import get_role_store
from backend.admin.security import hash_password
from backend.admin.subjects.service import add_member, create_group
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.entity.access import enforce as access_enforce
from backend.entity.access import membership as access_membership
from backend.entity.access import plan as access_plan
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.access.records import GrantRecord, ProfileRecord, RestrictionRecord
from backend.entity.access.store import get_access_store
from backend.entity.ids import (
    new_access_grant_id,
    new_access_profile_id,
    new_access_restriction_id,
)
from backend.entity.service import _definition
from backend.main import app

SKU = {
    "name": "sku",
    "type": "string",
    "required": True,
    "unique": True,
    "indexed": False,
    "business_key": True,
    "description": "SKU code",
    "config": {"max_length": 32},
}


@pytest.fixture()
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(admin.id,),
        status="active",
    )
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "admin", "password": "secret"}
        )
        assert login.status_code == 200, login.text
        yield test_client


def _publish(client: TestClient, table_name: str, name: str) -> tuple[str, str]:
    created = client.post(
        "/entities",
        json={
            "table_name": table_name,
            "name": name,
            "description": "A listed entity.",
            "attributes": [SKU],
        },
    )
    assert created.status_code == 201, created.text
    entity = created.json()["entity"]
    version_id = entity["current_version"]["id"]
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    detail = client.get(f"/entities/{entity['id']}/versions/{version_id}")
    assert detail.status_code == 200, detail.text
    print("VERSION", detail.json()["version"])
    attribute_id = detail.json()["version"]["attributes"][0]["attribute_id"]
    assert isinstance(attribute_id, str) and attribute_id
    return entity["id"], attribute_id


def _profile(entity_id: str, key: str, attribute_id: str, now: datetime) -> str:
    profile_id = new_access_profile_id()
    get_access_store().insert_profile(
        ProfileRecord(
            id=profile_id,
            entity_id=entity_id,
            key=key,
            name=key,
            description=None,
            columns=[{"attribute_id": attribute_id, "level": "clear"}],
            created_at=now,
            updated_at=now,
        )
    )
    return profile_id


def _grant(
    entity_id: str,
    profile_id: str,
    subject_type: str,
    subject_id: str,
    now: datetime,
    *,
    valid_until: datetime | None = None,
) -> None:
    get_access_store().insert_grant(
        GrantRecord(
            id=new_access_grant_id(),
            entity_id=entity_id,
            subject_type=subject_type,
            subject_id=subject_id,
            profile_id=profile_id,
            row_rule=None,
            actions=["read"],
            status="active",
            valid_until=valid_until,
            created_at=now,
            updated_at=now,
        )
    )


def test_readable_entity_ids_matches_definition(client: TestClient) -> None:
    roles = get_role_store()
    reader_role = create_role(
        roles,
        key="membership_reader",
        name="Membership reader",
        permissions=["console:access", "entity:read"],
    )
    reader = get_user_store().create_user(
        account="membership-reader",
        display_name="Membership reader",
        password_hash=hash_password("secret"),
        role_ids=(reader_role.id,),
        status="active",
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    group = create_group(
        key="membership_east",
        name="Membership East",
        description=None,
        actor_user_id=admin.id,
        actor_token_id=None,
    )
    add_member(group.id, reader.id, actor_user_id=admin.id, actor_token_id=None)
    now = utc_now()
    past = datetime(2020, 1, 1, tzinfo=timezone.utc)

    cases: dict[str, str] = {}
    for table_name in (
        "mem_user",
        "mem_role",
        "mem_group",
        "mem_none",
        "mem_expired",
        "mem_broken",
        "mem_hidden",
        "mem_two",
    ):
        entity_id, attribute_id = _publish(client, table_name, table_name)
        cases[table_name] = entity_id
        if table_name == "mem_none":
            continue
        if table_name == "mem_broken":
            profile_id = _profile(entity_id, "broken", "att_missing", now)
            _grant(entity_id, profile_id, "user", reader.id, now)
            continue
        if table_name == "mem_two":
            first = _profile(entity_id, "sales", attribute_id, now)
            second = _profile(entity_id, "finance", attribute_id, now)
            _grant(entity_id, first, "user", reader.id, now)
            _grant(entity_id, second, "user", reader.id, now)
            continue
        profile_id = _profile(entity_id, "clear", attribute_id, now)
        if table_name == "mem_user":
            _grant(entity_id, profile_id, "user", reader.id, now)
        elif table_name == "mem_role":
            _grant(entity_id, profile_id, "role", reader_role.id, now)
        elif table_name == "mem_group":
            _grant(entity_id, profile_id, "group", group.id, now)
        elif table_name == "mem_expired":
            _grant(entity_id, profile_id, "user", reader.id, now, valid_until=past)
        elif table_name == "mem_hidden":
            _grant(entity_id, profile_id, "user", reader.id, now)
            get_access_store().insert_restriction(
                RestrictionRecord(
                    id=new_access_restriction_id(),
                    entity_id=entity_id,
                    applies_to={"mode": "all", "subjects": []},
                    row_rule=None,
                    deny_columns=["att_missing"],
                    ceilings=[],
                    actions=["read"],
                    created_at=now,
                    updated_at=now,
                )
            )

    ids = list(cases.values())
    readable = readable_entity_ids(ids, ReadScope(person=person_of(reader), narrow=None))
    for entity_id in ids:
        assert (entity_id in readable) == _definition(reader, entity_id)[0]
    assert readable == {
        cases["mem_user"],
        cases["mem_role"],
        cases["mem_group"],
        cases["mem_two"],
    }


def test_narrow_list_does_not_compile_views(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    roles = get_role_store()
    reader_role = create_role(
        roles,
        key="list_reader",
        name="List reader",
        permissions=["console:access", "entity:read"],
    )
    reader = get_user_store().create_user(
        account="list-reader",
        display_name="List reader",
        password_hash=hash_password("secret"),
        role_ids=(reader_role.id,),
        status="active",
    )
    now = utc_now()
    for index in range(3):
        entity_id, attribute_id = _publish(client, f"page_{index}", f"Page {index}")
        profile_id = _profile(entity_id, "clear", attribute_id, now)
        _grant(entity_id, profile_id, "user", reader.id, now)

    client.post("/auth/logout")
    logged_in = client.post(
        "/auth/login", json={"account": "list-reader", "password": "secret"}
    )
    assert logged_in.status_code == 200, logged_in.text

    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("view compilation is not list membership")

    monkeypatch.setattr(access_plan, "load_policy", _forbidden)
    monkeypatch.setattr(access_plan, "_population", _forbidden)
    monkeypatch.setattr(access_enforce, "load_policy", _forbidden)

    first = client.get("/entities", params={"limit": 1, "offset": 0})
    second = client.get("/entities", params={"limit": 1, "offset": 1})
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    first_body = first.json()
    second_body = second.json()
    assert first_body["total"] == 3
    assert second_body["total"] == 3
    assert first_body["items"][0]["id"] != second_body["items"][0]["id"]
    assert first_body["items"][0]["current_version"]["table_name"] is None
    assert second_body["items"][0]["current_version"]["table_name"] is None


def test_entity_detail_and_versions_compile_once_without_population(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    roles = get_role_store()
    reader_role = create_role(
        roles,
        key="detail_reader",
        name="Detail reader",
        permissions=["console:access", "entity:read"],
    )
    reader = get_user_store().create_user(
        account="detail-reader",
        display_name="Detail reader",
        password_hash=hash_password("secret"),
        role_ids=(reader_role.id,),
        status="active",
    )
    now = utc_now()
    target_id, target_attr_id = _publish(client, "detail_target", "Detail target")
    target_profile = _profile(target_id, "clear", target_attr_id, now)
    _grant(target_id, target_profile, "user", reader.id, now)

    opened = client.post(f"/entities/{target_id}/versions", json={})
    assert opened.status_code == 201, opened.text

    for table_name, grant_read in (
        ("inbound_vis_a", True),
        ("inbound_vis_b", True),
        ("inbound_hidden", False),
    ):
        created = client.post(
            "/entities",
            json={
                "table_name": table_name,
                "name": table_name,
                "description": "Inbound referrer.",
                "attributes": [
                    {**SKU, "business_key": True},
                    {
                        "name": "target_ref",
                        "type": "reference",
                        "required": False,
                        "unique": False,
                        "indexed": False,
                        "description": "Reference to target",
                        "config": {"target_entity_id": target_id},
                    },
                ],
            },
        )
        assert created.status_code == 201, created.text
        ref_entity = created.json()["entity"]
        ref_entity_id = ref_entity["id"]
        ref_version_id = ref_entity["current_version"]["id"]
        published = client.post(
            f"/entities/{ref_entity_id}/versions/{ref_version_id}/publish"
        )
        assert published.status_code == 201, published.text
        detail = client.get(f"/entities/{ref_entity_id}/versions/{ref_version_id}")
        assert detail.status_code == 200, detail.text
        ref_attr_id = detail.json()["version"]["attributes"][0]["attribute_id"]
        assert isinstance(ref_attr_id, str) and ref_attr_id
        if grant_read:
            ref_profile = _profile(ref_entity_id, "clear", ref_attr_id, now)
            _grant(ref_entity_id, ref_profile, "user", reader.id, now)

    client.post("/auth/logout")
    logged_in = client.post(
        "/auth/login", json={"account": "detail-reader", "password": "secret"}
    )
    assert logged_in.status_code == 200, logged_in.text

    def _forbid_population(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("_population must not be called for single-user reads")

    calls: list[tuple[str, int | None]] = []
    original_load_policy = access_membership.load_policy

    def _spy_load_policy(head, revision, *, people=None):
        calls.append((head.entity_id, None if people is None else len(people)))
        return original_load_policy(head, revision, people=people)

    monkeypatch.setattr(access_plan, "_population", _forbid_population)
    monkeypatch.setattr(access_membership, "load_policy", _spy_load_policy)

    detail = client.get(f"/entities/{target_id}")
    assert detail.status_code == 200, detail.text
    inbound = detail.json()["entity"]["inbound_references"]
    assert [row["table_name"] for row in inbound] == [
        "inbound_vis_a",
        "inbound_vis_b",
    ]
    assert calls == [(target_id, 1)]

    calls.clear()
    versions = client.get(f"/entities/{target_id}/versions")
    assert versions.status_code == 200, versions.text
    assert versions.json()["total"] == 2
    assert calls == [(target_id, 1)]


def test_subject_can_read_matches_compile_decisions_and_skips_ungranted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta
    from backend.entity.access import compiler, membership as mem_mod
    from backend.entity.access.facts import (
        AttrFact,
        GrantSpec,
        Level,
        Narrow,
        Person,
        ProfileSpec,
        RestrictionSpec,
    )

    now = utc_now()
    person = Person(user_id="u1", role_ids=("r1",), group_ids=("g1",))
    attrs = (AttrFact(attribute_id="a1", name="sku", type="string"),)
    ladders = {"a1": (Level("clear", "clear"),)}
    profiles = (
        ProfileSpec(id="p_ok", key="ok", columns=(("a1", "clear"),)),
        ProfileSpec(id="p_broken", key="broken", columns=(("a_missing", "clear"),)),
    )
    cases = [
        # (grants, restrictions, narrow)
        ((), (), None),
        (
            (GrantSpec("g_user", "user", "u1", "p_ok", None, frozenset({"read"}), "active", None),),
            (),
            None,
        ),
        (
            (GrantSpec("g_role", "role", "r1", "p_ok", None, frozenset({"read"}), "active", None),),
            (),
            Narrow("user"),
        ),
        (
            (GrantSpec("g_exp", "user", "u1", "p_ok", None, frozenset({"read"}), "active", now - timedelta(seconds=1)),),
            (),
            None,
        ),
        (
            (GrantSpec("g_brk", "user", "u1", "p_broken", None, frozenset({"read"}), "active", None),),
            (),
            None,
        ),
        (
            (GrantSpec("g_ok", "user", "u1", "p_ok", None, frozenset({"read"}), "active", None),),
            (RestrictionSpec("res_brk", "all", (), None, ("a_missing",), (), frozenset({"read"})),),
            None,
        ),
        (
            (
                GrantSpec("g_1", "user", "u1", "p_ok", None, frozenset({"read"}), "active", None),
                GrantSpec("g_2", "group", "g1", "p_ok", None, frozenset({"read"}), "active", None),
            ),
            (),
            None,
        ),
    ]
    for grants, restrictions, narrow in cases:
        policy = compiler.Policy(
            entity_id="ent_1",
            table_name="t1",
            revision=1,
            source_sql='entity_data."t1"',
            head_version_id="ver_1",
            attributes=attrs,
            ladders=ladders,
            profiles=profiles,
            grants=grants,
            restrictions=restrictions,
            people=(),
            subject_attrs={},
            subject_values={},
            cap=1,
            existing_combos=frozenset(),
            now=now,
        )
        compiled = compiler.compile_decisions(policy)
        expected = bool(
            compiler.subject_outcome(
                compiled, policy, person, action="read", narrow=narrow
            ).grant_ids
        )
        assert compiler.subject_can_read(policy, person, narrow=narrow) is expected

    # Verify readable_entity_ids skips compile_decisions and skips loading
    # membership_sources/membership_facts when no grants match.
    def _forbid_compile(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("readable_entity_ids must not call compile_decisions")

    monkeypatch.setattr(mem_mod, "compile_decisions", _forbid_compile)
    assert (
        readable_entity_ids(["ent_missing_1", "ent_missing_2"], ReadScope(person=person, narrow=None))
        == frozenset()
    )

