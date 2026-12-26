"""Access management HTTP: permission, shape preview, and the preview access log."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.admin.role_store import RoleRecord, get_role_store
from backend.admin.roles import seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.entity.access.records import RestrictionRecord
from backend.entity.access.store import get_access_store
from backend.entity.ids import new_entity_id, new_version_id
from backend.entity.lifecycle import PUBLISHED
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.entity.store import get_entity_store
from backend.main import app


@pytest.fixture()
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    operator = roles.get_by_key("operator")
    assert admin is not None and operator is not None
    roles.insert(
        RoleRecord(
            id="role_access",
            key="access_manager",
            name="Access manager",
            permissions=["console:access", "entity:access_manage"],
        )
    )
    users = get_user_store()
    users.create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(admin.id,),
        status="active",
    )
    users.create_user(
        account="manager",
        display_name="Manager",
        password_hash=hash_password("secret"),
        role_ids=("role_access",),
        status="active",
    )
    users.create_user(
        account="op",
        display_name="Op",
        password_hash=hash_password("secret"),
        role_ids=(operator.id,),
        status="active",
    )
    with TestClient(app) as test_client:
        yield test_client


def _login(client: TestClient, account: str) -> None:
    response = client.post(
        "/auth/login", json={"account": account, "password": "secret"}
    )
    assert response.status_code == 200, response.text


def _entity() -> str:
    now = datetime.now(timezone.utc)
    attr = AttributeRecord(
        name="name",
        type="string",
        max_length=32,
        attribute_id="att_name",
    )
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="customer",
        name="Customer",
        description="Customers",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[attr],
        materialized_attributes=[{**attribute_to_dict(attr), "attribute_id": attr.attribute_id}],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    return entity.id


@pytest.mark.parametrize("include_rows", [False, True])
def test_preview_dynamic_limit_precedes_empty_results(
    client: TestClient, include_rows: bool,
) -> None:
    from backend.admin.system_parameters import set_parameter

    _login(client, "admin")
    entity_id = _entity()
    subject = get_user_store().get_by_account("op")
    assert subject is not None
    body = {"subject": {"type": "user", "id": subject.id},
            "include_rows": include_rows, "limit": 201}
    url = f"/entities/{entity_id}/access/preview"
    refused = client.post(url, json=body)
    assert refused.status_code == 422
    assert refused.json()["code"] == "REQUEST_INVALID"
    assert refused.json()["detail"] == "limit must be <= 200"
    set_parameter("entity_page_limit_max", 1000, actor_user_id=None)
    for value in (201, 1000):
        body["limit"] = value
        accepted = client.post(url, json=body)
        assert accepted.status_code == 200, accepted.text
        if include_rows:
            assert accepted.json()["rows"] == {"items": [], "total": 0, "limit": value, "offset": 0}
    body["limit"] = 1001
    assert client.post(url, json=body).json()["detail"] == "limit must be <= 1000"
    assert client.get(f"/entities/{entity_id}/access/grants?limit=201").status_code == 422
    assert client.get(f"/entities/{entity_id}/access/grants").json()["limit"] == 50
    set_parameter("entity_page_limit_max", 50, actor_user_id=None)
    body["limit"] = 201
    assert client.post(url, json=body).json()["detail"] == "limit must be <= 50"


@pytest.mark.parametrize("include_rows", [False, True])
def test_preview_resolves_page_limit_once_for_validation_and_schema(
    client: TestClient, monkeypatch, include_rows: bool,
) -> None:
    from unittest.mock import Mock

    from backend.admin.system_parameters import resolve_int, set_parameter
    from backend.entity.access import service
    from backend.tests.entity_access_oracle import prepare_legacy_entity

    _login(client, "admin")
    entity_id = _entity()
    prepare_legacy_entity(entity_id)
    subject = get_user_store().get_by_account("admin")
    assert subject is not None
    set_parameter("entity_page_limit_max", 1000, actor_user_id=None)
    resolver = Mock(wraps=resolve_int)
    schema_builder = Mock(wraps=service.build_schema)
    read_rows = Mock(return_value=([{"row_id": 1}], 1))
    monkeypatch.setattr(service, "resolve_int", resolver)
    monkeypatch.setattr(service, "build_schema", schema_builder)
    monkeypatch.setattr(service, "_ensure_generated", lambda *args, **kwargs: None)
    monkeypatch.setattr(service, "_read_rows", read_rows)

    response = client.post(
        f"/entities/{entity_id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id},
              "include_rows": include_rows, "limit": 1000},
    )

    assert response.status_code == 200, response.text
    resolver.assert_called_once_with("entity_page_limit_max")
    schema_builder.assert_called_once()
    assert schema_builder.call_args.kwargs["page_limit_max"] == 1000
    if include_rows:
        assert response.json()["rows"]["limit"] == 1000
        assert read_rows.call_args.args[-2] == 1000
    else:
        assert response.json()["rows"] is None
        read_rows.assert_not_called()


def test_access_manage_is_required_before_entity_lookup(client: TestClient) -> None:
    _login(client, "op")
    denied = client.get("/entities/ent_missing/access")
    assert denied.status_code == 403
    assert denied.json()["code"] == "AUTH_FORBIDDEN"


def test_profile_grant_preview_shape_and_row_log(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "backend.entity.access.jobs.dispatch_entity_job", lambda job: job.id
    )
    entity_id = _entity()
    subject = get_user_store().get_by_account("manager")
    assert subject is not None
    _login(client, "manager")
    ladder = client.put(
        f"/entities/{entity_id}/access/ladders/att_name",
        json={"levels": [{"key": "clear", "mode": "clear"}]},
    )
    assert ladder.status_code == 200, ladder.text
    assert ladder.json()["policy_revision"] == 1
    created = client.post(
        f"/entities/{entity_id}/access/profiles",
        json={
            "key": "sales",
            "name": "Sales",
            "columns": [{"attribute_id": "att_name", "level": "clear"}],
        },
    )
    assert created.status_code == 201, created.text
    profile_id = created.json()["profile"]["id"]
    grant = client.post(
        f"/entities/{entity_id}/access/grants",
        json={
            "subject": {"type": "user", "id": subject.id},
            "profile_id": profile_id,
            "actions": ["read"],
        },
    )
    assert grant.status_code == 201, grant.text
    assert grant.json()["grant"]["warnings"] == []
    preview = client.post(
        f"/entities/{entity_id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id}, "include_rows": False},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["rows"] is None
    assert body["schema"]["attributes"][0]["name"] == "name"
    assert body["schema"]["withheld_field"] is None
    refused = client.post(
        f"/entities/{entity_id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id}, "include_rows": True},
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "AUTH_FORBIDDEN"
    assert get_access_store().logs_for_entity(entity_id) == []

    _login(client, "admin")
    pending = client.post(
        f"/entities/{entity_id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id}, "include_rows": True},
    )
    assert pending.status_code == 503, pending.text
    assert pending.json()["code"] == "ENTITY_ACCESS_PENDING"
    assert pending.headers["retry-after"] == "1"
    from backend.entity.tasks import run_job
    from backend.jobs.store import get_job_store

    queued, _total = get_job_store().list(kind="entity_access_views")
    assert queued
    assert run_job(queued[0].id)["status"] == "succeeded"
    monkeypatch.setattr(
        "backend.entity.access.service._read_rows",
        lambda *args, **kwargs: ([{"row_id": 1, "name": "Ada", "__sources": {}}], 1),
    )
    viewed = client.post(
        f"/entities/{entity_id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id}, "include_rows": True},
    )
    assert viewed.status_code == 200, viewed.text
    assert viewed.json()["rows"]["total"] == 1
    logs = get_access_store().logs_for_entity(entity_id)
    assert [item.outcome_code for item in logs] == ["ENTITY_ACCESS_PENDING", "ok"]
    assert logs[-1].user_id != subject.id
    assert logs[-1].preview_subject_user_id == subject.id
    assert logs[-1].verb == "preview"


def test_summary_and_preview_project_capabilities_and_identities(
    client: TestClient,
) -> None:
    from backend.admin.subjects.records import SubjectAttributeRecord, UserGroupRecord
    from backend.admin.subjects.store import get_subject_store
    from backend.entity.dictionaries.records import DictionaryEntryRecord, DictionaryRecord
    from backend.entity.dictionaries.store import get_dictionary_store

    now = datetime.now(timezone.utc)
    get_dictionary_store().create(
        DictionaryRecord(
            id="dct_regions",
            name="regions",
            display_name="Regions",
            description=None,
            revision=1,
            deprecated_at=None,
            entries=(
                DictionaryEntryRecord(code="EAST", label="East", active=True, position=0),
                DictionaryEntryRecord(code="WEST", label="West", active=False, position=1),
            ),
            created_at=now,
            updated_at=now,
        )
    )
    subjects = get_subject_store()
    subjects.create_definition(
        SubjectAttributeRecord(
            id="sat_region",
            key="region_scope",
            name="Region Scope",
            description=None,
            value_type="dictionary",
            dictionary_id="dct_regions",
            multi_value=False,
            created_at=now,
            updated_at=now,
        )
    )
    subjects.create_definition(
        SubjectAttributeRecord(
            id="sat_team",
            key="team_code",
            name="Team Code",
            description=None,
            value_type="string",
            dictionary_id=None,
            multi_value=False,
            created_at=now,
            updated_at=now,
        )
    )

    attrs = [
        AttributeRecord(
            name="region",
            type="dictionary",
            dictionary_id="dct_regions",
            attribute_id="att_region",
        ),
        AttributeRecord(
            name="age",
            type="integer",
            attribute_id="att_age",
        ),
        AttributeRecord(
            name="hired_on",
            type="date",
            attribute_id="att_hired",
        ),
    ]
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="staff",
        name="Staff",
        description="Staff",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=attrs,
        materialized_attributes=[{**attribute_to_dict(a), "attribute_id": a.attribute_id} for a in attrs],
        dictionary_snapshots={"region": {"codes": ["EAST"]}},
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)

    subject = get_user_store().get_by_account("op")
    assert subject is not None
    subjects.create_group(
        UserGroupRecord(
            id="grp_sales",
            key="sales",
            name="Sales",
            description=None,
            created_at=now,
            updated_at=now,
        )
    )
    subjects.add_member("grp_sales", subject.id)

    _login(client, "manager")
    summary_res = client.get(f"/entities/{entity.id}/access")
    assert summary_res.status_code == 200, summary_res.text
    ladders = {item["attribute_name"]: item for item in summary_res.json()["ladders"]}

    assert ladders["region"]["value_type"] == "dictionary"
    assert ladders["region"]["codes"] == ["EAST"]
    assert "partial" not in ladders["region"]["accepted_masks"]
    assert ladders["region"]["operators"] == ["eq", "ne", "in", "is_null"]
    assert ladders["region"]["compatible_subject_attributes"] == [
        {
            "key": "region_scope",
            "name": "Region Scope",
            "value_type": "dictionary",
            "multi_value": False,
        }
    ]

    assert ladders["age"]["value_type"] == "integer"
    assert "bucket" in ladders["age"]["accepted_masks"]
    assert "gte" in ladders["age"]["operators"]

    assert ladders["hired_on"]["value_type"] == "date"
    assert "truncate_date" in ladders["hired_on"]["accepted_masks"]
    assert "gte" in ladders["hired_on"]["operators"]

    preview_res = client.post(
        f"/entities/{entity.id}/access/preview",
        json={"subject": {"type": "user", "id": subject.id}, "include_rows": False},
    )
    assert preview_res.status_code == 200, preview_res.text
    identities = preview_res.json()["identities"]
    assert {"type": "user", "id": None, "display_name": "Op"} in identities
    assert any(item["type"] == "role" and item["id"] in subject.role_ids for item in identities)
    assert {"type": "group", "id": "grp_sales", "display_name": "Sales"} in identities


def test_access_management_endpoints_avoid_ddl_render_and_unused_population(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.entity.access import compiler as access_compiler
    from backend.entity.access import plan as access_plan
    from backend.entity.access import service as access_service

    entity_id = _entity()
    _login(client, "manager")

    ddl_calls = 0
    pop_calls = 0
    original_population = access_plan._population

    def _forbid_ddl(*args, **kwargs):
        nonlocal ddl_calls
        ddl_calls += 1
        raise AssertionError("management endpoints must not render view DDL")

    def _counted_population():
        nonlocal pop_calls
        pop_calls += 1
        return original_population()

    monkeypatch.setattr(access_compiler, "compile_policy", _forbid_ddl)
    monkeypatch.setattr(access_plan, "_population", _counted_population)
    assert not hasattr(access_service, "compile_policy")

    assert client.get(f"/entities/{entity_id}/access/ladders").status_code == 200
    assert client.get(f"/entities/{entity_id}/access/profiles").status_code == 200
    assert client.get(f"/entities/{entity_id}/access/grants").status_code == 200
    assert client.get(f"/entities/{entity_id}/access/restrictions").status_code == 200
    assert pop_calls == 0

    summary_res = client.get(f"/entities/{entity_id}/access")
    assert summary_res.status_code == 200
    assert pop_calls == 1
    assert ddl_calls == 0

    people = original_population()
    assert len(people) >= 1


def test_subject_projection_follows_directory_permission_and_group_lifecycle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.entity.access.jobs.dispatch_entity_job", lambda job: job.id)
    _login(client, "admin")
    base = f"/entities/{_entity()}/access"
    group = client.post("/user-groups", json={"key": "ops", "name": "People Ops"}).json()["group"]
    user = get_user_store().get_by_account("manager")
    assert user
    refs = [
        {"type": "user", "id": user.id},
        {"type": "role", "id": "role_access"},
        {"type": "group", "id": group["id"]},
    ]
    expected = [
        {**refs[0], "display_name": "Manager", "missing": False, "account": "manager"},
        {**refs[1], "display_name": "Access manager", "missing": False},
        {**refs[2], "display_name": "People Ops", "missing": False},
    ]
    profile = client.post(base + "/profiles", json={
        "key": "hr", "name": "HR", "columns": [{"attribute_id": "att_name", "level": "clear"}],
    }).json()["profile"]
    grant = client.post(base + "/grants", json={
        "subject": refs[0], "profile_id": profile["id"], "actions": ["read"],
    }).json()["grant"]
    url = base + "/restrictions"
    created = client.post(url, json={
        "applies_to": {"mode": "except", "subjects": refs}, "deny_columns": ["att_name"],
    }).json()["restriction"]
    assert created["applies_to"] == {"mode": "except", "subjects": expected}
    assert grant["subject"] == expected[0]
    path = url + "/" + created["id"]
    assert client.patch(path, json={"applies_to": created["applies_to"]}).status_code == 422
    changed = client.patch(path, json={"applies_to": {"mode": "only", "subjects": refs}})
    assert changed.json()["restriction"]["applies_to"]["subjects"] == expected
    assert client.get(url).json()["restrictions"][0]["applies_to"]["subjects"] == expected
    assert client.get(base + "/grants").json()["items"][0]["subject"] == expected[0]
    group_url = "/user-groups/" + group["id"]
    assert client.patch(group_url, json={"name": "New Ops"}).is_success
    assert client.get(path).json()["restriction"]["applies_to"]["subjects"][2]["display_name"] == "New Ops"
    assert client.delete(group_url).is_success
    _login(client, "manager")
    summary = client.get(base).json()
    expected[0].pop("account")
    expected[2].update(display_name=None, missing=True)
    assert summary["restrictions"][0]["applies_to"]["subjects"] == expected
    assert summary["grants"][0]["subject"] == expected[0]
    assert client.patch(path, json={"applies_to": {"mode": "all", "subjects": []}}).json()[
        "restriction"
    ]["applies_to"] == {"mode": "all", "subjects": []}


def test_summary_accepts_all_restriction_without_stored_subjects(client: TestClient) -> None:
    _login(client, "manager")
    entity_id = _entity()
    now = datetime.now(timezone.utc)
    get_access_store().insert_restriction(
        RestrictionRecord(
            id="ear_all",
            entity_id=entity_id,
            applies_to={"mode": "all"},
            row_rule=None,
            deny_columns=["name"],
            ceilings=[],
            actions=["read"],
            created_at=now,
            updated_at=now,
        )
    )
    response = client.get(f"/entities/{entity_id}/access")
    assert response.status_code == 200, response.text
    assert response.json()["restrictions"][0]["applies_to"] == {"mode": "all", "subjects": []}


def test_policy_subject_search_and_grant_audit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.admin.audit_store import get_audit_store
    from backend.admin.oauth.runtime_store import get_oauth_runtime_store

    monkeypatch.setattr("backend.entity.access.jobs.dispatch_entity_job", lambda job: job.id)
    _login(client, "admin")
    base = f"/entities/{_entity()}/access"
    users = get_user_store()
    actor = users.get_by_account("manager")
    assert actor is not None
    group = client.post("/user-groups", json={"key": "sales", "name": "Sales"}).json()["group"]
    assert client.put(f"/users/{actor.id}/groups", json={"group_ids": [group["id"]]}).is_success
    for account, source, status in [
        ("visible_account", "local", "active"),
        ("hidden_account", "local", "disabled"),
        ("system_account", "system", "active"),
    ]:
        users.create_user(
            account=account, display_name="Staff", password_hash=None, role_ids=(),
            status=status, identity_source=source,
        )
    url = base + "/subjects"
    privileged = client.get(url, params={"type": "user", "q": "visible_account"}).json()
    assert privileged["items"][0]["account"] == "visible_account"
    client.cookies.clear()
    token, secret = get_oauth_runtime_store().issue_token(
        user_id=actor.id, client_id="policy-app", provider_id="test-idp",
        scopes=("entity:access_manage",), surfaces=("api",), ttl_sec=60,
    )
    client.headers["Authorization"] = f"Bearer {secret}"
    assert client.get(url + "?type=user&q=visible_account").json()["total"] == 0
    staff = client.get(url + "?type=user&q=Staff").json()
    assert staff["total"] == 1 and staff["limit"] == 20
    assert set(staff["items"][0]) == {"type", "id", "display_name"}
    assert client.get(url + "?type=user&q=Staff&offset=1").json()["items"] == []
    assert client.get(url + "?type=other").status_code == 422
    assert client.get("/entities/access-logs").status_code == 403
    profile = client.post(base + "/profiles", json={
        "key": "sales", "name": "Sales", "columns": [{"attribute_id": "att_name", "level": "clear"}],
    }).json()["profile"]
    for kind, query, key in [
        ("user", "Manager", actor.id),
        ("group", "Sales", group["id"]),
        ("role", "Access manager", actor.role_ids[0]),
    ]:
        page = client.get(url, params={"type": kind, "q": query, "limit": 1}).json()
        assert page["items"][0]["id"] == key
        subject = {"type": kind, "id": key}
        created = client.post(base + "/grants", json={
            "subject": subject, "profile_id": profile["id"], "actions": ["read"],
        })
        assert created.status_code == 201, created.text
        events, _ = get_audit_store().list_events(resource_type="entity_access_grant")
        event = next(item for item in events if item.resource_id == created.json()["grant"]["id"])
        assert event.actor_token_id == token.token_id
        assert event.detail["subject"] == subject and event.detail["includes_actor"]
    preview = {"subject": {"type": "user", "id": actor.id}}
    assert client.post(base + "/preview", json=preview).status_code == 200
    assert client.post(base + "/preview", json={**preview, "include_rows": True}).status_code == 403


def test_profile_matrix_atomic_save(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from backend.admin.audit_store import get_audit_store
    from backend.entity.access import service

    monkeypatch.setattr("backend.entity.access.jobs.dispatch_entity_job", lambda job: job.id)
    _login(client, "manager")
    entity_id = _entity()
    url = f"/entities/{entity_id}/access/profiles"
    store = get_access_store()
    column = {"attribute_id": "att_name", "level": "clear"}
    ids = []
    for key, columns in [("sales", [column]), ("support", [])]:
        response = client.post(url, json={"key": key, "name": key, "columns": columns})
        assert response.status_code == 201, response.text
        ids.append(response.json()["profile"]["id"])
    revision = store.revision(entity_id)
    request_job = Mock(wraps=service.request_view_job)
    monkeypatch.setattr(service, "request_view_job", request_job)
    remove = {**column, "profile_id": ids[0], "level": None}
    add = {**column, "profile_id": ids[1]}
    for changes, status in [
        ([], 422),
        ([remove, remove], 422),
        ([remove, {**add, "level": "bad"}], 422),
        ([remove, {**add, "attribute_id": "missing", "level": None}], 422),
        ([remove, {**add, "profile_id": "unknown"}], 404),
    ]:
        assert client.patch(url, json={"changes": changes}).status_code == status
        assert store.profile(ids[0]).columns == [column]
        assert store.revision(entity_id) == revision
    request_job.assert_not_called()
    body = {"changes": [remove, add]}
    for _ in range(2):
        response = client.patch(url, json=body)
        assert response.status_code == 200, response.text
        assert response.json() == {"policy_revision": revision + 1}
    assert store.profile(ids[0]).columns == []
    assert store.profile(ids[1]).columns == [column]
    request_job.assert_called_once()
    events, _ = get_audit_store().list_events(resource_type="entity_access_matrix")
    assert [e.detail["profile_ids"] for e in events if e.resource_id == entity_id] == [ids]
    _login(client, "op")
    assert client.patch(url, json=body).status_code == 403
