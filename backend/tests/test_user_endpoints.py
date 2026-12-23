"""User management API tests for docs/api-contracts-users.md."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("REFRAQ_SKIP_SEED", "1")

from backend.admin.security import hash_password  # noqa: E402
from backend.main import app  # noqa: E402
from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import (  # noqa: E402
    MemoryRoleStore,
    reset_role_store,
)
from backend.admin.session_store import (  # noqa: E402
    MemorySessionStore,
    reset_session_store,
)
from backend.admin.user_store import (  # noqa: E402
    MemoryUserStore,
    reset_user_store,
)


def _build_stores() -> tuple[MemoryUserStore, MemoryRoleStore, MemorySessionStore]:
    reset_user_store()
    reset_role_store()
    reset_session_store()
    role_store = MemoryRoleStore()
    seed_roles(role_store)
    user_store = MemoryUserStore()
    super_admin = role_store.get_by_key("super_admin")
    operator = role_store.get_by_key("operator")
    assert super_admin is not None and operator is not None
    user_store.create_user(
        account="root",
        display_name="Root",
        password_hash=hash_password("s3cret"),
        role_ids=(super_admin.id,),
        status="active",
    )
    user_store.create_user(
        account="op",
        display_name="Operator",
        password_hash=hash_password("op-pass"),
        role_ids=(operator.id,),
        status="active",
    )
    session_store = MemorySessionStore()
    return user_store, role_store, session_store


@pytest.fixture
def store_bundle():
    user_store, role_store, session_store = _build_stores()
    yield user_store, role_store, session_store
    app.dependency_overrides.clear()
    reset_user_store()
    reset_role_store()
    reset_session_store()


@pytest.fixture
def client(store_bundle):
    user_store, role_store, session_store = store_bundle
    from backend.admin.role_store import get_role_store
    from backend.admin.session_store import get_session_store
    from backend.admin.user_store import get_user_store

    app.dependency_overrides[get_user_store] = lambda: user_store
    app.dependency_overrides[get_role_store] = lambda: role_store
    app.dependency_overrides[get_session_store] = lambda: session_store
    with TestClient(app) as test_client:
        yield test_client


def _login_as(client: TestClient, account: str, password: str) -> None:
    response = client.post(
        "/auth/login", json={"account": account, "password": password}
    )
    assert response.status_code == 200, response.text


def test_super_admin_can_list_users(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    response = client.get("/users")

    assert response.status_code == 200
    body = response.json()
    accounts = {item["account"] for item in body["items"]}
    assert accounts == {"root", "op"}
    assert body["total"] == 2
    assert body["limit"] == 50
    assert body["offset"] == 0


def test_operator_cannot_list_users(client: TestClient) -> None:
    _login_as(client, "op", "op-pass")

    response = client.get("/users")

    assert response.status_code == 403
    assert response.json()["code"] == "AUTH_FORBIDDEN"


def test_super_admin_can_create_user(client: TestClient, store_bundle) -> None:
    _login_as(client, "root", "s3cret")
    _, role_store, _ = store_bundle
    operator = role_store.get_by_key("operator")
    assert operator is not None

    response = client.post(
        "/users",
        json={
            "account": "alice",
            "display_name": "Alice",
            "password": "alice-pass",
            "role_ids": [operator.id],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["account"] == "alice"
    assert [item["key"] for item in body["user"]["roles"]] == ["operator"]
    assert body["user"]["status"] == "active"


def test_create_user_without_role(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    response = client.post(
        "/users",
        json={
            "account": "norole",
            "display_name": "No Role",
            "password": "norole-pass",
            "role_ids": [],
        },
    )

    assert response.status_code == 201
    assert response.json()["user"]["roles"] == []


def test_create_user_rejects_legacy_role_id_and_empty_role_id(
    client: TestClient, store_bundle
) -> None:
    _login_as(client, "root", "s3cret")
    _, role_store, _ = store_bundle
    operator = role_store.get_by_key("operator")
    assert operator is not None

    legacy = client.post(
        "/users",
        json={
            "account": "legacy",
            "display_name": "Legacy",
            "password": "legacy-pass",
            "role_id": operator.id,
        },
    )
    assert legacy.status_code == 422
    assert legacy.json()["code"] == "REQUEST_INVALID"

    empty = client.post(
        "/users",
        json={
            "account": "empty-role",
            "display_name": "Empty Role",
            "password": "empty-pass",
            "role_ids": [""],
        },
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "REQUEST_INVALID"


def test_create_user_with_unknown_role_returns_invalid_role(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    response = client.post(
        "/users",
        json={
            "account": "bob",
            "display_name": "Bob",
            "password": "bob-pass",
            "role_ids": ["role_does_not_exist"],
        },
    )

    assert response.status_code == 400
    assert response.json()["code"] == "USER_INVALID_ROLE"


def test_create_user_with_duplicate_account_returns_conflict(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    response = client.post(
        "/users",
        json={
            "account": "op",
            "display_name": "Duplicate Op",
            "password": "x",
            "role_ids": [],
        },
    )

    assert response.status_code == 409
    assert response.json()["code"] == "USER_ACCOUNT_DUPLICATE"


def test_super_admin_can_disable_other_user(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    op_id = next(
        item["id"]
        for item in client.get("/users").json()["items"]
        if item["account"] == "op"
    )

    response = client.patch(
        f"/users/{op_id}/status", json={"status": "disabled"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["status"] == "disabled"


def test_super_admin_cannot_disable_themselves(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    root_id = next(
        item["id"]
        for item in client.get("/users").json()["items"]
        if item["account"] == "root"
    )

    response = client.patch(
        f"/users/{root_id}/status", json={"status": "disabled"}
    )

    assert response.status_code == 403
    assert response.json()["code"] == "USER_SELF_DISABLE_FORBIDDEN"


def test_disabled_user_cannot_login(store_bundle, client: TestClient) -> None:
    user_store, _, _ = store_bundle
    users, _ = user_store.list_users()
    op_record = next(r for r in users if r.account == "op")
    user_store.update_status(op_record.id, "disabled")

    response = client.post(
        "/auth/login", json={"account": "op", "password": "op-pass"}
    )

    assert response.status_code == 403
    assert response.json()["code"] == "AUTH_ACCOUNT_DISABLED"


def test_patch_status_for_missing_user_returns_not_found(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")

    response = client.patch(
        "/users/user_does_not_exist/status", json={"status": "active"}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "USER_NOT_FOUND"


def test_unauthenticated_request_returns_unauthenticated(client: TestClient) -> None:
    response = client.get("/users")

    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_UNAUTHENTICATED"


def test_patch_invalid_status_returns_invalid_status(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")
    op_id = next(
        item["id"]
        for item in client.get("/users").json()["items"]
        if item["account"] == "op"
    )

    response = client.patch(
        f"/users/{op_id}/status", json={"status": "ghost"}
    )

    assert response.status_code == 400
    assert response.json()["code"] == "USER_INVALID_STATUS"


def test_disable_revokes_target_sessions_and_requires_relogin(
    store_bundle, client: TestClient
) -> None:
    user_store, _, session_store = store_bundle
    users, _ = user_store.list_users()
    op = next(record for record in users if record.account == "op")
    op_sid = session_store.create(op.id, ttl_seconds=3600, idle_seconds=3600)

    assert client.get("/auth/me", cookies={"refraq_sid": op_sid}).status_code == 200

    _login_as(client, "root", "s3cret")
    disable = client.patch(f"/users/{op.id}/status", json={"status": "disabled"})
    assert disable.status_code == 200
    assert disable.json()["user"]["status"] == "disabled"

    client.cookies.clear()
    client.cookies.set("refraq_sid", op_sid)
    me_after_disable = client.get("/auth/me")
    assert me_after_disable.status_code == 401
    assert me_after_disable.json()["code"] == "AUTH_UNAUTHENTICATED"

    _login_as(client, "root", "s3cret")
    reenable = client.patch(f"/users/{op.id}/status", json={"status": "active"})
    assert reenable.status_code == 200
    assert reenable.json()["user"]["status"] == "active"

    client.cookies.clear()
    client.cookies.set("refraq_sid", op_sid)
    assert client.get("/auth/me").status_code == 401

    login = client.post("/auth/login", json={"account": "op", "password": "op-pass"})
    assert login.status_code == 200
    assert client.get("/auth/me").status_code == 200


def _user_id(client: TestClient, account: str) -> str:
    return next(
        item["id"]
        for item in client.get("/users").json()["items"]
        if item["account"] == account
    )


def _role_keys(user: dict) -> list[str]:
    return [item["key"] for item in user["roles"]]


def _replace_roles(client: TestClient, user_id: str, role_ids: list[str]):
    current = client.get(f"/users/{user_id}")
    revision = (
        current.json()["user"]["roles_revision"] if current.status_code == 200 else 1
    )
    return client.put(
        f"/users/{user_id}/roles",
        json={"role_ids": role_ids, "base_revision": revision},
    )


def test_assign_role_after_create_and_change_it(client: TestClient, store_bundle) -> None:
    _login_as(client, "root", "s3cret")
    _, role_store, _ = store_bundle
    operator = role_store.get_by_key("operator")
    assert operator is not None
    reader = create_role(
        role_store,
        key="reader",
        name="Reader",
        permissions=["dashboard:read"],
    )

    created = client.post(
        "/users",
        json={"account": "alice", "display_name": "Alice", "password": "alice-pass"},
    )
    assert created.status_code == 201
    user_id = created.json()["user"]["id"]
    assert created.json()["user"]["roles"] == []

    bound = _replace_roles(client, user_id, [operator.id])
    assert bound.status_code == 200
    assert _role_keys(bound.json()["user"]) == ["operator"]
    assert [
        item["id"] for item in client.get(f"/users/{user_id}").json()["user"]["roles"]
    ] == [operator.id]

    changed = _replace_roles(client, user_id, [reader.id])
    assert changed.status_code == 200
    assert _role_keys(changed.json()["user"]) == ["reader"]
    assert changed.json()["user"]["account"] == "alice"


def test_clear_role(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")
    op_id = _user_id(client, "op")

    response = _replace_roles(client, op_id, [])

    assert response.status_code == 200
    user = response.json()["user"]
    assert user["roles"] == []
    assert user["status"] == "active"
    assert user["account"] == "op"


def test_replace_roles_same_value_keeps_last_local_super_admin(
    client: TestClient,
) -> None:
    _login_as(client, "root", "s3cret")
    root_id = _user_id(client, "root")
    before = client.get(f"/users/{root_id}").json()["user"]

    response = _replace_roles(
        client, root_id, [item["id"] for item in before["roles"]]
    )

    assert response.status_code == 200
    assert response.json()["user"] == before


def test_replace_roles_rejects_unknown_role_missing_user_and_omitted_field(
    client: TestClient,
) -> None:
    _login_as(client, "root", "s3cret")
    op_id = _user_id(client, "op")

    unknown = _replace_roles(client, op_id, ["role_missing"])
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "USER_INVALID_ROLE"

    missing = client.put(
        "/users/user_missing/roles",
        json={"role_ids": [], "base_revision": 1},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "USER_NOT_FOUND"

    omitted = client.put(f"/users/{op_id}/roles", json={})
    assert omitted.status_code == 422
    assert omitted.json()["code"] == "REQUEST_INVALID"


def test_replace_roles_rejects_system_identity(
    client: TestClient, store_bundle
) -> None:
    user_store, role_store, _ = store_bundle
    operator = role_store.get_by_key("operator")
    assert operator is not None
    system = user_store.create_user(
        account="system",
        display_name="System",
        password_hash=None,
        role_ids=(),
        identity_source="system",
        user_id="usr_system",
    )
    _login_as(client, "root", "s3cret")

    response = client.put(
        f"/users/{system.id}/roles",
        json={"role_ids": [operator.id], "base_revision": 1},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "USER_SYSTEM_IMMUTABLE"
    stored = user_store.get_by_id(system.id)
    assert stored is not None
    assert stored.role_ids == ()


def test_last_local_super_admin_cannot_leave_role(client: TestClient, store_bundle) -> None:
    _login_as(client, "root", "s3cret")
    _, role_store, _ = store_bundle
    operator = role_store.get_by_key("operator")
    assert operator is not None
    root_id = _user_id(client, "root")

    response = _replace_roles(client, root_id, [operator.id])

    assert response.status_code == 409
    assert response.json()["code"] == "USER_LAST_LOCAL_SUPER_ADMIN"
    assert _role_keys(client.get(f"/users/{root_id}").json()["user"]) == ["super_admin"]

    cleared = _replace_roles(client, root_id, [])
    assert cleared.status_code == 409
    assert cleared.json()["code"] == "USER_LAST_LOCAL_SUPER_ADMIN"


def test_second_local_super_admin_can_leave_role(client: TestClient, store_bundle) -> None:
    _login_as(client, "root", "s3cret")
    user_store, role_store, _ = store_bundle
    super_admin = role_store.get_by_key("super_admin")
    operator = role_store.get_by_key("operator")
    assert super_admin is not None and operator is not None
    created = client.post(
        "/users",
        json={
            "account": "backup",
            "display_name": "Backup",
            "password": "backup-pass",
            "role_ids": [super_admin.id],
        },
    )
    assert created.status_code == 201
    backup_id = created.json()["user"]["id"]
    root_id = _user_id(client, "root")

    response = _replace_roles(client, root_id, [operator.id])

    assert response.status_code == 200
    assert _role_keys(response.json()["user"]) == ["operator"]
    backup = user_store.get_by_id(backup_id)
    assert backup is not None
    assert backup.role_ids == (super_admin.id,)


def test_oidc_super_admin_can_leave_when_no_local_holder_remains(
    client: TestClient, store_bundle
) -> None:
    user_store, role_store, _ = store_bundle
    super_admin = role_store.get_by_key("super_admin")
    operator = role_store.get_by_key("operator")
    assert super_admin is not None and operator is not None
    writer = create_role(
        role_store,
        key="user_admin",
        name="User admin",
        permissions=["console:access", "users:write"],
    )
    user_store.create_user(
        account="clerk",
        display_name="Clerk",
        password_hash=hash_password("clerk-pass"),
        role_ids=(writer.id,),
    )
    root = user_store.get_by_account("root")
    assert root is not None
    user_store.replace_roles(root.id, (operator.id,))
    fed = user_store.create_user(
        account="fed",
        display_name="Fed",
        password_hash=None,
        role_ids=(super_admin.id,),
        identity_source="oidc",
    )
    _login_as(client, "clerk", "clerk-pass")

    response = _replace_roles(client, fed.id, [operator.id])

    assert response.status_code == 200
    assert _role_keys(response.json()["user"]) == ["operator"]
    assert response.json()["user"]["identity_source"] == "oidc"


def test_operator_cannot_assign_role(client: TestClient) -> None:
    _login_as(client, "op", "op-pass")
    me = client.get("/auth/me").json()["user"]

    response = client.put(
        f"/users/{me['id']}/roles",
        json={"role_ids": [], "base_revision": me["roles_revision"]},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "AUTH_FORBIDDEN"


def test_role_change_applies_on_next_request_and_keeps_session(
    store_bundle, client: TestClient
) -> None:
    user_store, role_store, session_store = store_bundle
    users, _ = user_store.list_users()
    op = next(record for record in users if record.account == "op")
    super_admin = role_store.get_by_key("super_admin")
    assert super_admin is not None
    op_sid = session_store.create(op.id, ttl_seconds=3600, idle_seconds=3600)

    assert client.get("/users", cookies={"refraq_sid": op_sid}).status_code == 403

    _login_as(client, "root", "s3cret")
    changed = _replace_roles(client, op.id, [super_admin.id])
    assert changed.status_code == 200
    assert _role_keys(changed.json()["user"]) == ["super_admin"]

    me = client.get("/auth/me", cookies={"refraq_sid": op_sid})
    assert me.status_code == 200
    assert session_store.get(op_sid) == op.id
    listed = client.get("/users", cookies={"refraq_sid": op_sid})
    assert listed.status_code == 200


def test_batch_labels_require_directory_access_and_return_only_distinct_known_users(client: TestClient) -> None:
    _login_as(client, "root", "s3cret")
    by_account = {u["account"]: u["id"] for u in client.get("/users").json()["items"]}
    root, op = by_account["root"], by_account["op"]
    body = {"ids": [op, "unknown", op, root]}
    response = client.post("/users/labels", json=body)
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"id": op, "account": "op", "display_name": "Operator"},
        {"id": root, "account": "root", "display_name": "Root"},
    ]}
    for ids in ([], [""], ["u"] * 201):
        assert client.post("/users/labels", json={"ids": ids}).status_code == 422
    _login_as(client, "op", "op-pass")
    assert client.post("/users/labels", json=body).status_code == 403
