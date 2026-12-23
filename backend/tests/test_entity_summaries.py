"""Lightweight entity summaries for readers who do not hold entity:read."""

from __future__ import annotations

import os
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "1")

from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.core.time import utc_now  # noqa: E402
from backend.entity.access import membership  # noqa: E402
from backend.entity.access.records import GrantRecord, ProfileRecord  # noqa: E402
from backend.entity.access.store import get_access_store  # noqa: E402
from backend.entity.ids import new_access_grant_id, new_access_profile_id  # noqa: E402
from backend.main import app  # noqa: E402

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


def _login(client: TestClient, account: str) -> None:
    logged_out = client.post("/auth/logout")
    assert logged_out.status_code in (200, 204), logged_out.text
    logged_in = client.post(
        "/auth/login", json={"account": account, "password": "secret"}
    )
    assert logged_in.status_code == 200, logged_in.text


def _user(key: str, permissions: list[str]) -> str:
    role = create_role(
        get_role_store(),
        key=key,
        name=key,
        permissions=["console:access", *permissions],
    )
    user = get_user_store().create_user(
        account=key,
        display_name=key,
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    return user.id


def _entity(client: TestClient, table_name: str) -> tuple[str, str]:
    created = client.post(
        "/entities",
        json={
            "table_name": table_name,
            "name": table_name,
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
    attribute_id = detail.json()["version"]["attributes"][0]["attribute_id"]
    return entity["id"], attribute_id


def _grant(entity_id: str, attribute_id: str, user_id: str, now: datetime) -> None:
    profile_id = new_access_profile_id()
    get_access_store().insert_profile(
        ProfileRecord(
            id=profile_id,
            entity_id=entity_id,
            key="read",
            name="read",
            description=None,
            columns=[{"attribute_id": attribute_id, "level": "clear"}],
            created_at=now,
            updated_at=now,
        )
    )
    get_access_store().insert_grant(
        GrantRecord(
            id=new_access_grant_id(),
            entity_id=entity_id,
            subject_type="user",
            subject_id=user_id,
            profile_id=profile_id,
            row_rule=None,
            actions=["read"],
            status="active",
            valid_until=None,
            created_at=now,
            updated_at=now,
        )
    )


def test_summary_is_one_entity_and_list_skips_shape_names(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    visible_id, attribute_id = _entity(client, "visible_sku")
    hidden_id, _hidden_attribute = _entity(client, "hidden_sku")
    reader_id = _user("data_reader", ["entity:data_read"])
    manager_id = _user("access_manager", ["entity:access_manage"])
    assert manager_id
    _grant(visible_id, attribute_id, reader_id, utc_now())

    _login(client, "data_reader")
    visible = client.get(f"/entities/{visible_id}/summary")
    assert visible.status_code == 200, visible.text
    assert visible.json()["id"] == visible_id
    assert visible.json()["status"] == "serving"
    hidden = client.get(f"/entities/{hidden_id}/summary")
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "ENTITY_NOT_FOUND"
    listed = client.get("/entities/summaries")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["id"] for item in body["items"]] == [visible_id]
    assert body["total"] == 1
    definition = client.get(f"/entities/{visible_id}")
    assert definition.status_code == 403

    _login(client, "access_manager")
    managed = client.get("/entities/summaries?limit=50")
    assert managed.status_code == 200, managed.text
    assert {item["id"] for item in managed.json()["items"]} == {visible_id, hidden_id}
    from unittest.mock import patch
    from backend.entity.store import get_entity_store
    from backend.entity.management.store import get_entity_membership_store

    store = get_entity_store()
    memberships = get_entity_membership_store()
    with (
        patch.object(store, "versions_for", wraps=store.versions_for) as versions,
        patch.object(memberships, "list_for_subjects", wraps=memberships.list_for_subjects) as lookup,
    ):
        page = client.get("/entities/summaries?purpose=management").json()
        assert page["total"] == 2
        versions.assert_called_once()
        lookup.assert_called_once()
    one = client.get(f"/entities/{hidden_id}/summary")
    assert one.status_code == 200, one.text
    assert one.json()["table_name"] == "hidden_sku"
