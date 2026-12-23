"""Entity Membership HTTP, permission dependencies, and first-publish grants."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.permissions import CATALOG_REVISION, GRANTING_PERMISSIONS  # noqa: E402
from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.main import app  # noqa: E402
from backend.admin.oauth.exchange import FORBIDDEN_DELEGATED_SCOPES  # noqa: E402

SKU = {
    "name": "sku",
    "type": "string",
    "required": True,
    "unique": True,
    "indexed": False,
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


def _create(client: TestClient, table_name: str, name: str) -> dict:
    created = client.post(
        "/entities",
        json={
            "table_name": table_name,
            "name": name,
            "description": f"{name} definition.",
            "attributes": [SKU],
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["entity"]


def test_role_rejects_missing_permission_dependencies(client: TestClient) -> None:
    denied = client.post(
        "/roles",
        json={
            "catalog_revision": CATALOG_REVISION,
            "key": "assigned_only",
            "name": "Assigned only",
            "permissions": ["console:access", "entity:write_assigned"],
        },
    )
    assert denied.status_code == 400
    assert denied.json()["code"] == "ROLE_INVALID_PERMISSION"
    create_denied = client.post(
        "/roles",
        json={
            "catalog_revision": CATALOG_REVISION,
            "key": "create_only",
            "name": "Create only",
            "permissions": ["console:access", "entity:read", "entity:create"],
        },
    )
    assert create_denied.status_code == 400
    assert create_denied.json()["code"] == "ROLE_INVALID_PERMISSION"


def test_delegation_is_independent_of_default_role_eligibility() -> None:
    assert "entity:access_manage_assigned" in GRANTING_PERMISSIONS
    assert "entity:membership_manage" in GRANTING_PERMISSIONS
    assert "entity:access_manage_assigned" not in FORBIDDEN_DELEGATED_SCOPES
    assert "entity:access_manage" not in FORBIDDEN_DELEGATED_SCOPES
    assert "entity:access_log_read" in FORBIDDEN_DELEGATED_SCOPES
    assert "entity:membership_manage" in FORBIDDEN_DELEGATED_SCOPES


def test_creator_membership_and_assigned_definition(client: TestClient) -> None:
    creator_id = _user(
        "creator",
        ["entity:read", "entity:write_assigned", "entity:create"],
    )
    _login(client, "creator")
    entity = _create(client, "assigned_material", "Assigned Material")
    memberships = client.get(f"/entities/{entity['id']}/memberships")
    assert memberships.status_code == 200, memberships.text
    items = memberships.json()["items"]
    assert len(items) == 1
    assert items[0]["subject"]["id"] == creator_id
    assert items[0]["capabilities"] == ["definition"]
    patched = client.patch(
        f"/entities/{entity['id']}",
        json={"name": "Assigned Material 2", "description": "Updated."},
    )
    assert patched.status_code == 200, patched.text

    other = _user(
        "other_assigned",
        ["entity:read", "entity:write_assigned"],
    )
    _login(client, "other_assigned")
    hidden = client.get(f"/entities/{entity['id']}")
    assert hidden.status_code == 404
    denied = client.patch(
        f"/entities/{entity['id']}",
        json={"name": "Nope", "description": "Nope."},
    )
    assert denied.status_code == 404

    _login(client, "admin")
    assigned = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": other},
            "capabilities": ["definition"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "other_assigned")
    visible = client.get(f"/entities/{entity['id']}")
    assert visible.status_code == 200, visible.text
    assert visible.json()["entity"]["management_capabilities"]["definition"] is True


def test_membership_manager_summaries_cover_every_entity(client: TestClient) -> None:
    first = _create(client, "scope_one", "Scope One")
    second = _create(client, "scope_two", "Scope Two")
    manager_id = _user("member_admin", ["entity:membership_manage", "users:read"])
    _login(client, "member_admin")
    listed = client.get("/entities")
    assert listed.status_code == 403
    summaries = client.get("/entities/summaries", params={"purpose": "membership"})
    assert summaries.status_code == 200, summaries.text
    ids = {item["id"] for item in summaries.json()["items"]}
    assert first["id"] in ids
    assert second["id"] in ids
    reverse = client.get(f"/users/{manager_id}/entity-management")
    assert reverse.status_code == 200, reverse.text


def test_assigned_policy_manager_cannot_preserve_rows_without_definition(
    client: TestClient,
) -> None:
    entity = _create(client, "policy_scope", "Policy Scope")
    version_id = entity["current_version"]["id"]
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    opened = client.post(f"/entities/{entity['id']}/versions", json={})
    assert opened.status_code == 201, opened.text
    policy_user = _user(
        "policy_only",
        ["entity:access_manage_assigned"],
    )
    _login(client, "admin")
    assigned = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": policy_user},
            "capabilities": ["access_policy"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "policy_only")
    access = client.get(f"/entities/{entity['id']}/access")
    assert access.status_code == 200, access.text
    successor = opened.json()["version"]["id"]
    preview = client.post(
        f"/entities/{entity['id']}/versions/{successor}/publish/preview"
    )
    assert preview.status_code == 403
    copy = client.post(
        f"/entities/{entity['id']}/versions/{successor}/publish",
        json={"preserve_rows": True},
    )
    assert copy.status_code == 403


def test_first_publish_grants_the_completing_publisher(client: TestClient) -> None:
    creator_id = _user(
        "local_creator",
        ["entity:read", "entity:write_assigned", "entity:create"],
    )
    publisher_id = _user(
        "local_publisher",
        ["entity:read", "entity:write"],
    )
    _login(client, "local_creator")
    entity = _create(client, "first_grant", "First Grant")
    version_id = entity["current_version"]["id"]
    preview = client.post(
        f"/entities/{entity['id']}/versions/{version_id}/publish/preview"
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["all_clear_effect"]["expands_access"] is True
    _login(client, "local_publisher")
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    _login(client, "admin")
    grants = client.get(f"/entities/{entity['id']}/access/grants")
    assert grants.status_code == 200, grants.text
    subjects = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants.json()["items"]
    }
    assert ("user", publisher_id) in subjects
    assert ("user", creator_id) not in subjects


def test_create_failure_leaves_no_membership_or_tags(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.entity import service as entity_service
    from backend.entity.management.store import get_entity_membership_store

    original = entity_service.persist_audit_event

    def boom(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("action") == "entity_membership.create":
            raise RuntimeError("membership audit failed")
        return original(**kwargs)

    monkeypatch.setattr(entity_service, "persist_audit_event", boom)
    with pytest.raises(RuntimeError, match="membership audit failed"):
        client.post(
            "/entities",
            json={
                "table_name": "failed_create",
                "name": "Failed Create",
                "description": "Should roll back.",
                "attributes": [SKU],
                "tags": {"tag_ids": [], "names": ["Scratch"]},
            },
        )
    listed = client.get("/entities")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 0
    assert get_entity_membership_store().list_all() == []
    from backend.tags.api import KIND_ENTITY, list_assigned_subject_ids

    assert list_assigned_subject_ids(kind=KIND_ENTITY) == set()


def test_delete_unpublished_entity_clears_memberships(client: TestClient) -> None:
    from backend.entity.management.store import get_entity_membership_store

    entity = _create(client, "delete_scope", "Delete Scope")
    assert get_entity_membership_store().list_for_entity(entity["id"])
    deleted = client.delete(f"/entities/{entity['id']}")
    assert deleted.status_code == 204, deleted.text
    assert get_entity_membership_store().list_for_entity(entity["id"]) == []


def test_role_and_group_memberships_and_revoke(client: TestClient) -> None:
    entity = _create(client, "shared_scope", "Shared Scope")
    member_id = _user(
        "group_member",
        ["entity:read", "entity:write_assigned"],
    )
    role = get_role_store().get_by_key("group_member")
    assert role is not None
    group = client.post(
        "/user-groups",
        json={"key": "erp_team", "name": "ERP Team", "description": None},
    )
    assert group.status_code == 201, group.text
    group_id = group.json()["group"]["id"]
    assigned_groups = client.put(
        f"/users/{member_id}/groups", json={"group_ids": [group_id]}
    )
    assert assigned_groups.status_code == 200, assigned_groups.text

    role_row = client.post(
        f"/entities/{entity['id']}/memberships",
        json={"subject": {"type": "role", "id": role.id}, "capabilities": ["definition"]},
    )
    assert role_row.status_code == 201, role_row.text
    group_row = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "group", "id": group_id},
            "capabilities": ["definition"],
        },
    )
    assert group_row.status_code == 201, group_row.text
    direct = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": member_id},
            "capabilities": ["definition"],
        },
    )
    assert direct.status_code == 201, direct.text

    _login(client, "group_member")
    visible = client.get(f"/entities/{entity['id']}")
    assert visible.status_code == 200, visible.text

    _login(client, "admin")
    revoked = client.delete(
        f"/entities/{entity['id']}/memberships/{direct.json()['membership']['id']}"
    )
    assert revoked.status_code == 204, revoked.text
    _login(client, "group_member")
    still = client.get(f"/entities/{entity['id']}")
    assert still.status_code == 200, still.text

    _login(client, "admin")
    left = client.put(f"/users/{member_id}/groups", json={"group_ids": []})
    assert left.status_code == 200, left.text
    _login(client, "group_member")
    role_only = client.get(f"/entities/{entity['id']}")
    assert role_only.status_code == 200, role_only.text

    _login(client, "admin")
    paused = client.patch(
        f"/roles/{role.id}",
        json={"base_revision": 1, "catalog_revision": CATALOG_REVISION, "permissions": ["console:access", "entity:read"]},
    )
    assert paused.status_code == 200, paused.text
    reverse = client.get(f"/users/{member_id}/entity-management")
    assert reverse.status_code == 200, reverse.text
    item = next(
        row for row in reverse.json()["items"] if row["entity_id"] == entity["id"]
    )
    assert "definition" in item["suspended_capabilities"]
    _login(client, "group_member")
    hidden = client.get(f"/entities/{entity['id']}")
    assert hidden.status_code == 404
    _login(client, "admin")
    restored = client.patch(
        f"/roles/{role.id}",
        json={"base_revision": 2,
            "catalog_revision": CATALOG_REVISION,
            "permissions": [
                "console:access",
                "entity:read",
                "entity:write_assigned",
            ]
        },
    )
    assert restored.status_code == 200, restored.text
    _login(client, "group_member")
    reactivated = client.get(f"/entities/{entity['id']}")
    assert reactivated.status_code == 200, reactivated.text


def test_local_manager_can_read_memberships_but_not_write(client: TestClient) -> None:
    entity = _create(client, "view_scope", "View Scope")
    manager_id = _user(
        "local_viewer",
        ["entity:read", "entity:write_assigned"],
    )
    assigned = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["definition"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "local_viewer")
    listed = client.get(f"/entities/{entity['id']}/memberships")
    assert listed.status_code == 200, listed.text
    denied = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["access_policy"],
        },
    )
    assert denied.status_code == 403


def test_assigned_policy_manager_cannot_browse_access_logs(client: TestClient) -> None:
    entity = _create(client, "log_scope", "Log Scope")
    policy_user = _user("policy_logs", ["entity:access_manage_assigned"])
    assigned = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": policy_user},
            "capabilities": ["access_policy"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "policy_logs")
    logs = client.get("/entities/access-logs")
    assert logs.status_code == 403


def test_narrowed_principal_cannot_create_without_dependencies(
    client: TestClient,
) -> None:
    from backend.admin.errors import AuthForbidden
    from backend.admin.principal import Principal, ResourceSurface, principal_context
    from backend.entity.management.authorization import can_create_entity
    from backend.entity.service import create_entity
    from backend.entity.records import AttributeRecord

    user_id = _user(
        "narrow_create",
        ["entity:read", "entity:write_assigned", "entity:create"],
    )
    user = get_user_store().get_by_id(user_id)
    assert user is not None
    principal = Principal(
        user=user,
        surface=ResourceSurface.API,
        credential_kind="oauth_delegated",
        actor_token_id="tok_narrow",
        effective_permissions=frozenset(
            {"entity:write_assigned", "entity:create", "console:access"}
        ),
    )
    with principal_context(principal):
        assert can_create_entity(user) is False
        with pytest.raises(AuthForbidden):
            create_entity(
                table_name="narrow_create",
                name="Narrow Create",
                description="Incomplete OAuth scope.",
                attributes=[
                    AttributeRecord(
                        name="sku",
                        type="string",
                        required=True,
                        unique=True,
                        indexed=False,
                        description="SKU code",
                        max_length=32,
                    )
                ],
                actor_user_id=user.id,
                actor_token_id="tok_narrow",
                user=user,
            )


def test_first_publish_failure_leaves_no_personal_grant(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    creator_id = _user(
        "rollback_creator",
        ["entity:read", "entity:write_assigned", "entity:create"],
    )
    publisher_id = _user(
        "rollback_publisher",
        ["entity:read", "entity:write"],
    )
    retry_id = _user(
        "rollback_retry",
        ["entity:read", "entity:write"],
    )
    _login(client, "rollback_creator")
    entity = _create(client, "rollback_grant", "Rollback Grant")
    version_id = entity["current_version"]["id"]

    def boom(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("persist failed")

    monkeypatch.setattr("backend.entity.publish.persist_ready", boom)
    _login(client, "rollback_publisher")
    failed = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert failed.status_code in {201, 200, 500}
    _login(client, "admin")
    grants = client.get(f"/entities/{entity['id']}/access/grants")
    subjects = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants.json().get("items", [])
    }
    assert ("user", publisher_id) not in subjects
    assert ("user", creator_id) not in subjects
    shown = client.get(f"/entities/{entity['id']}")
    assert shown.json()["entity"]["current_version"]["publish_status"] != "published"

    monkeypatch.undo()
    _login(client, "rollback_retry")
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    _login(client, "admin")
    grants = client.get(f"/entities/{entity['id']}/access/grants")
    subjects = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants.json()["items"]
    }
    assert ("user", retry_id) in subjects
    assert ("user", publisher_id) not in subjects
    assert ("user", creator_id) not in subjects


def test_revoking_membership_keeps_access_grant(client: TestClient) -> None:
    entity = _create(client, "keep_grant", "Keep Grant")
    version_id = entity["current_version"]["id"]
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    memberships = client.get(f"/entities/{entity['id']}/memberships")
    membership_id = memberships.json()["items"][0]["id"]
    grants_before = client.get(f"/entities/{entity['id']}/access/grants")
    before = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants_before.json()["items"]
    }
    revoked = client.delete(f"/entities/{entity['id']}/memberships/{membership_id}")
    assert revoked.status_code == 204, revoked.text
    grants_after = client.get(f"/entities/{entity['id']}/access/grants")
    after = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants_after.json()["items"]
    }
    assert after == before


def test_switch_without_membership_grants_nothing(client: TestClient) -> None:
    entity = _create(client, "switch_only", "Switch Only")
    _user("switch_only", ["entity:read", "entity:write_assigned"])
    _login(client, "switch_only")
    hidden = client.get(f"/entities/{entity['id']}")
    assert hidden.status_code == 404
    denied = client.patch(
        f"/entities/{entity['id']}",
        json={"name": "Nope", "description": "Nope."},
    )
    assert denied.status_code == 404


def test_summary_purposes_stay_isolated(client: TestClient) -> None:
    first = _create(client, "purpose_one", "Purpose One")
    second = _create(client, "purpose_two", "Purpose Two")
    policy_id = _user("purpose_policy", ["entity:access_manage_assigned"])
    assigned = client.post(
        f"/entities/{first['id']}/memberships",
        json={
            "subject": {"type": "user", "id": policy_id},
            "capabilities": ["access_policy"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "purpose_policy")
    policy = client.get("/entities/summaries", params={"purpose": "access_policy"})
    assert policy.status_code == 200, policy.text
    policy_ids = {item["id"] for item in policy.json()["items"]}
    assert policy_ids == {first["id"]}
    membership = client.get("/entities/summaries", params={"purpose": "membership"})
    assert membership.status_code == 403
    hidden = client.get(
        f"/entities/{second['id']}/summary", params={"purpose": "access_policy"}
    )
    assert hidden.status_code == 404

    _login(client, "admin")
    _user(
        "purpose_member",
        ["entity:read", "entity:membership_manage"],
    )
    _login(client, "purpose_member")
    browse = client.get("/entities/summaries", params={"purpose": "browse"})
    assert browse.status_code == 200, browse.text
    assert first["id"] not in {item["id"] for item in browse.json()["items"]}
    assigned_all = client.get("/entities/summaries", params={"purpose": "membership"})
    assert assigned_all.status_code == 200, assigned_all.text
    member_ids = {item["id"] for item in assigned_all.json()["items"]}
    assert first["id"] in member_ids
    assert second["id"] in member_ids


def test_bulk_tags_refuse_mixed_unauthorized_targets(client: TestClient) -> None:
    first = _create(client, "bulk_one", "Bulk One")
    second = _create(client, "bulk_two", "Bulk Two")
    manager_id = _user(
        "bulk_manager",
        ["entity:read", "entity:write_assigned"],
    )
    assigned = client.post(
        f"/entities/{first['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["definition"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    tag = client.post("/tags", json={"name": "BulkScope"})
    assert tag.status_code == 201, tag.text
    tag_id = tag.json()["tag"]["id"]
    _login(client, "bulk_manager")
    mixed = client.post(
        "/entities/tags/add",
        json={"entity_ids": [first["id"], second["id"]], "tag_ids": [tag_id]},
    )
    assert mixed.status_code in {403, 404}
    shown = client.get(f"/entities/{first['id']}")
    assert shown.status_code == 200, shown.text
    assert shown.json()["entity"]["tags"] == []


def test_hidden_entity_cannot_become_a_new_reference(client: TestClient) -> None:
    target = client.post(
        "/entities",
        json={
            "table_name": "hidden_target",
            "name": "Hidden Target",
            "description": "Hidden Target definition.",
            "attributes": [
                {
                    **SKU,
                    "business_key": True,
                }
            ],
        },
    )
    assert target.status_code == 201, target.text
    target_entity = target.json()["entity"]
    published = client.post(
        f"/entities/{target_entity['id']}/versions/{target_entity['current_version']['id']}/publish"
    )
    assert published.status_code == 201, published.text
    source = _create(client, "visible_source", "Visible Source")
    manager_id = _user(
        "ref_manager",
        ["entity:read", "entity:write_assigned"],
    )
    assigned = client.post(
        f"/entities/{source['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["definition"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    _login(client, "ref_manager")
    denied = client.patch(
        f"/entities/{source['id']}",
        json={
            "attributes": [
                SKU,
                {
                    "name": "hidden_ref",
                    "type": "reference",
                    "required": False,
                    "unique": False,
                    "indexed": False,
                    "description": "Hidden target",
                    "config": {"target_entity_id": target_entity["id"]},
                },
            ]
        },
    )
    assert denied.status_code == 422, denied.text


def test_split_definition_and_policy_cannot_preserve_rows(client: TestClient) -> None:
    first = _create(client, "split_def", "Split Definition")
    second = _create(client, "split_policy", "Split Policy")
    manager_id = _user(
        "split_manager",
        [
            "entity:read",
            "entity:write_assigned",
            "entity:access_manage_assigned",
        ],
    )
    definition = client.post(
        f"/entities/{first['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["definition"],
        },
    )
    policy = client.post(
        f"/entities/{second['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["access_policy"],
        },
    )
    assert definition.status_code == 201, definition.text
    assert policy.status_code == 201, policy.text
    _login(client, "split_manager")
    denied = client.post(
        f"/entities/{first['id']}/versions/{first['current_version']['id']}/publish",
        json={"preserve_rows": True},
    )
    assert denied.status_code == 403


def test_successor_publish_does_not_reissue_personal_grant(client: TestClient) -> None:
    entity = _create(client, "successor_grant", "Successor Grant")
    version_id = entity["current_version"]["id"]
    published = client.post(f"/entities/{entity['id']}/versions/{version_id}/publish")
    assert published.status_code == 201, published.text
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    grants = client.get(f"/entities/{entity['id']}/access/grants")
    personal = next(
        item
        for item in grants.json()["items"]
        if item["subject"]["type"] == "user" and item["subject"]["id"] == admin.id
    )
    revoked = client.delete(
        f"/entities/{entity['id']}/access/grants/{personal['id']}"
    )
    assert revoked.status_code == 204, revoked.text
    opened = client.post(f"/entities/{entity['id']}/versions", json={})
    assert opened.status_code == 201, opened.text
    successor = opened.json()["version"]["id"]
    republished = client.post(
        f"/entities/{entity['id']}/versions/{successor}/publish"
    )
    assert republished.status_code == 201, republished.text
    grants_after = client.get(f"/entities/{entity['id']}/access/grants")
    subjects = {
        (item["subject"]["type"], item["subject"]["id"])
        for item in grants_after.json()["items"]
    }
    assert ("user", admin.id) not in subjects


def test_membership_manager_can_assign_self(client: TestClient) -> None:
    entity = _create(client, "self_scope", "Self Scope")
    manager_id = _user(
        "self_assign",
        ["entity:membership_manage", "entity:read", "entity:write_assigned"],
    )
    _login(client, "self_assign")
    assigned = client.post(
        f"/entities/{entity['id']}/memberships",
        json={
            "subject": {"type": "user", "id": manager_id},
            "capabilities": ["definition"],
        },
    )
    assert assigned.status_code == 201, assigned.text
    visible = client.get(f"/entities/{entity['id']}")
    assert visible.status_code == 200, visible.text
    assert visible.json()["entity"]["management_capabilities"]["definition"] is True


def test_delegated_management_range_and_live_revocation(client: TestClient) -> None:
    from backend.admin.oauth.runtime_store import get_oauth_runtime_store

    first = _create(client, "delegated_a", "A")
    definition = first["id"]
    policy = _create(client, "delegated_b", "B")["id"]
    _create(client, "delegated_c", "C")
    scopes = ("entity:read", "entity:write_assigned", "entity:access_manage_assigned")
    user_id = _user("delegated", [*scopes, "entity:membership_manage"])
    for entity_id, capability in [(definition, "definition"), (policy, "access_policy")]:
        response = client.post(f"/entities/{entity_id}/memberships", json={
            "subject": {"type": "user", "id": user_id}, "capabilities": [capability],
        })
        assert response.status_code == 201, response.text
    membership_id = response.json()["membership"]["id"]

    def token(*keys: str) -> dict[str, str]:
        _, secret = get_oauth_runtime_store().issue_token(
            user_id=user_id, client_id="entity-app", provider_id="test-idp",
            scopes=keys, surfaces=("api",), ttl_sec=60,
        )
        return {"Authorization": f"Bearer {secret}"}

    client.cookies.clear()
    reader = token("entity:read")
    full = token(*scopes)
    url = "/entities/summaries?purpose=management"
    assert client.get(url, headers=reader).json()["total"] == 0
    assert client.get(f"/entities/{definition}", headers=reader).status_code == 404
    assert client.get(f"/entities/{definition}/memberships", headers=reader).status_code == 404
    assert client.post(f"/entities/{definition}/classify", headers=reader, json={}).status_code == 404
    page = client.get(url + "&limit=1&offset=1", headers=full).json()
    assert page["total"] == 2 and page["items"][0]["id"] == policy
    assert page["items"][0]["management_capabilities"] == {
        "definition": False, "access_policy": True,
        "view_memberships": True, "manage_memberships": False,
    }
    assert client.get(f"/entities/{policy}/summary?purpose=management", headers=full).json() == page["items"][0]
    assert client.get(f"/entities/{policy}/memberships", headers=full).status_code == 200
    version = first["current_version"]["id"]
    publish = f"/entities/{definition}/versions/{version}/publish"
    assert client.post(publish + "/preview", headers=full).status_code == 200
    assert client.post(publish, headers=full).status_code == 201
    assert client.get(f"/entities/{definition}/versions/{version}", headers=full).status_code == 200
    path = f"/entities/{policy}/memberships/{membership_id}"
    assert client.delete(path, headers=full).status_code == 403
    subjects = f"/entities/{policy}/access/subjects?type=user"
    assert client.get(subjects, headers=full).status_code == 200
    assert client.get(subjects, headers=reader).status_code == 403
    assert client.post("/auth/login", json={"account": "admin", "password": "secret"}).is_success
    assert client.delete(path).status_code == 204
    client.cookies.clear()
    assert client.get(subjects, headers=full).status_code == 404
    assert client.get(url, headers=full).json()["total"] == 1


def test_logs_are_independent_of_policy_management(client: TestClient) -> None:
    entity_id = _create(client, "logging", "Logging")["id"]
    _user("log_viewer", ["entity:access_log_read"])
    _user("policy_viewer", ["entity:access_manage"])
    _login(client, "policy_viewer")
    assert client.get("/entities/access-logs").status_code == 403
    _login(client, "log_viewer")
    assert client.get("/entities/access-logs").status_code == 200
    assert client.get(f"/entities/monitoring/{entity_id}").status_code == 200
    assert client.get(f"/entities/{entity_id}/access").status_code == 403
    assert client.get(f"/entities/{entity_id}").status_code == 403
