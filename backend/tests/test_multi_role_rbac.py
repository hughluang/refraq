"""Multi-Role assignment, permission union, and compatibility checks."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("REFRAQ_SKIP_SEED", "1")

from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_permissions import (  # noqa: E402
    permission_sources,
    user_effective_permissions,
)
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.entity.access.compiler import is_current_role_script  # noqa: E402
from backend.entity.access.facts import Person  # noqa: E402
from backend.entity.access.scope import resolve_scope  # noqa: E402
from backend.admin.routers.users import get_assignment_preview_readers  # noqa: E402
from backend.main import app, assignment_preview_readers  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="root",
        display_name="Root",
        password_hash=hash_password("s3cret"),
        role_ids=(admin.id,),
        status="active",
    )
    app.dependency_overrides[get_assignment_preview_readers] = assignment_preview_readers
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "root", "password": "s3cret"}
        )
        assert login.status_code == 200, login.text
        yield test_client


def _login(client: TestClient, account: str, password: str) -> None:
    response = client.post("/auth/login", json={"account": account, "password": password})
    assert response.status_code == 200, response.text


def test_permission_union_and_legacy_projection() -> None:
    roles = get_role_store()
    seed_roles(roles)
    consumer = create_role(
        roles,
        key="data_consumer",
        name="Data Consumer",
        permissions=["entity:data_read"],
    )
    manager = create_role(
        roles,
        key="policy_manager",
        name="Policy Manager",
        permissions=["entity:access_manage_assigned"],
    )
    user = get_user_store().create_user(
        account="dual",
        display_name="Dual",
        password_hash=hash_password("secret"),
        role_ids=[consumer.id, manager.id],
        status="active",
    )
    perms = user_effective_permissions(user, roles)
    assert "entity:data_read" in perms
    assert "entity:access_manage_assigned" in perms
    assert "console:access" not in perms
    sources = {
        item["permission"]: item["role_ids"] for item in permission_sources(user, roles)
    }
    assert sources["entity:data_read"] == [consumer.id]
    assert sources["entity:access_manage_assigned"] == [manager.id]
    assert user.role_ids == tuple(sorted([consumer.id, manager.id]))


def test_create_replace_and_legacy_multi_role_conflict(client: TestClient) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="consumer_a", name="Consumer A", permissions=["entity:data_read"]
    )
    manager = create_role(
        roles,
        key="manager_a",
        name="Manager A",
        permissions=["entity:access_manage_assigned"],
    )
    created = client.post(
        "/users",
        json={
            "account": "pat",
            "display_name": "Pat",
            "password": "pat-pass",
            "role_ids": [consumer.id, manager.id],
        },
    )
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    assert [item["id"] for item in user["roles"]] == sorted(
        [consumer.id, manager.id],
        key=lambda role_id: (
            "consumer_a" if role_id == consumer.id else "manager_a",
            role_id,
        ),
    )
    assert "role_id" not in user
    user_id = user["id"]
    revision = user["roles_revision"]

    stale = client.put(
        f"/users/{user_id}/roles",
        json={"role_ids": [consumer.id], "base_revision": revision + 7},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "USER_ROLES_REVISION_CONFLICT"

    replaced = client.put(
        f"/users/{user_id}/roles",
        json={"role_ids": [consumer.id], "base_revision": revision},
    )
    assert replaced.status_code == 200, replaced.text
    assert [item["id"] for item in replaced.json()["user"]["roles"]] == [consumer.id]
    assert replaced.json()["user"]["roles_revision"] == revision + 1


def test_batch_assignment_is_atomic_and_preview_explains_union(
    client: TestClient,
) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="consumer_b", name="Consumer B", permissions=["entity:data_read"]
    )
    manager = create_role(
        roles,
        key="manager_b",
        name="Manager B",
        permissions=["entity:access_manage_assigned"],
    )
    first = get_user_store().create_user(
        account="one",
        display_name="One",
        password_hash=hash_password("secret"),
        role_ids=(consumer.id,),
        status="active",
    )
    second = get_user_store().create_user(
        account="two",
        display_name="Two",
        password_hash=hash_password("secret"),
        role_ids=(consumer.id,),
        status="active",
    )
    preview = client.post(
        "/users/role-assignments/preview",
        json={
            "users": [
                {"id": first.id, "base_revision": first.roles_revision},
                {"id": second.id, "base_revision": second.roles_revision},
            ],
            "add_role_ids": [manager.id],
            "remove_role_ids": [],
        },
    )
    assert preview.status_code == 200, preview.text
    gained = preview.json()["items"][0]["permissions_gained"]
    assert "entity:access_manage_assigned" in gained

    failed = client.patch(
        "/users/role-assignments",
        json={
            "users": [
                {"id": first.id, "base_revision": first.roles_revision},
                {"id": second.id, "base_revision": 99},
            ],
            "add_role_ids": [manager.id],
            "remove_role_ids": [],
        },
    )
    assert failed.status_code == 409
    assert get_user_store().get_by_id(first.id).role_ids == (consumer.id,)

    patched = client.patch(
        "/users/role-assignments",
        json={
            "users": [
                {"id": first.id, "base_revision": first.roles_revision},
                {"id": second.id, "base_revision": second.roles_revision},
            ],
            "add_role_ids": [manager.id],
            "remove_role_ids": [],
        },
    )
    assert patched.status_code == 200, patched.text
    assert set(get_user_store().get_by_id(first.id).role_ids) == {consumer.id, manager.id}


def test_console_login_requires_union_console_access(client: TestClient) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="consumer_c", name="Consumer C", permissions=["entity:data_read"]
    )
    get_user_store().create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password("secret"),
        role_ids=(consumer.id,),
        status="active",
    )
    client.post("/auth/logout")
    denied = client.post(
        "/auth/login", json={"account": "reader", "password": "secret"}
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "AUTH_CONSOLE_ACCESS_REQUIRED"


def test_effective_permissions_endpoint_and_role_delete_guard(
    client: TestClient,
) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="consumer_d", name="Consumer D", permissions=["entity:data_read"]
    )
    manager = create_role(
        roles,
        key="manager_d",
        name="Manager D",
        permissions=["entity:access_manage_assigned"],
    )
    user = get_user_store().create_user(
        account="erin",
        display_name="Erin",
        password_hash=hash_password("secret"),
        role_ids=[consumer.id, manager.id],
        status="active",
    )
    explained = client.get(f"/users/{user.id}/effective-permissions")
    assert explained.status_code == 200, explained.text
    items = {item["permission"]: item["role_ids"] for item in explained.json()["items"]}
    assert items["entity:data_read"] == [consumer.id]

    blocked = client.delete(
        f"/roles/{manager.id}",
        params={"base_revision": manager.revision},
    )
    assert blocked.status_code == 409


def test_narrow_accepts_any_held_role_and_old_scripts_are_stale() -> None:
    person = Person("user_1", role_ids=("role_a", "role_b"), group_ids=())
    scope = resolve_scope(person, {"type": "role", "id": "role_b"})
    assert scope.narrow is not None
    assert scope.narrow.id == "role_b"
    with pytest.raises(Exception):
        resolve_scope(person, {"type": "role", "id": "role_c"})
    assert is_current_role_script("SELECT acl.subject_text('__access_role')") is False
    assert is_current_role_script("SELECT acl.subject_text_array('__access_roles')") is True


def test_preview_reports_range_and_role_definition_impact(client: TestClient) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="consumer_e", name="Consumer E", permissions=["entity:data_read"]
    )
    manager = create_role(
        roles,
        key="manager_e",
        name="Manager E",
        permissions=["entity:access_manage_assigned", "entity:membership_manage"],
    )
    user = get_user_store().create_user(
        account="finn",
        display_name="Finn",
        password_hash=hash_password("secret"),
        role_ids=[consumer.id, manager.id],
        status="active",
    )
    preview = client.post(
        "/users/role-assignments/preview",
        json={
            "user_id": user.id,
            "role_ids": [consumer.id],
            "base_revision": user.roles_revision,
        },
    )
    assert preview.status_code == 200, preview.text
    item = preview.json()["items"][0]
    assert "entity:access_manage_assigned" in item["permissions_lost"]
    assert "range_before" in item and "range_after" in item
    impact = client.post(
        f"/roles/{manager.id}/preview",
        json={"permissions": ["entity:access_manage_assigned"]},
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["user_count"] == 1


def test_legacy_role_id_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/users",
        json={
            "account": "bad",
            "display_name": "Bad",
            "password": "secret1",
            "role_id": "role_operator",
        },
    )
    assert response.status_code == 422


def test_role_ids_reject_bare_strings() -> None:
    from backend.admin.user_store import normalize_role_ids

    with pytest.raises(TypeError):
        normalize_role_ids("role_operator")  # type: ignore[arg-type]
