"""Console navigation API tests for docs/api-contracts-console.md."""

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


@pytest.fixture
def store_bundle():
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
        role_id=super_admin.id,
    )
    user_store.create_user(
        account="op",
        display_name="Operator",
        password_hash=hash_password("op-pass"),
        role_id=operator.id,
    )
    session_store = MemorySessionStore()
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


def test_navigation_requires_auth(client: TestClient) -> None:
    response = client.get("/console/navigation")
    assert response.status_code == 401


def test_super_admin_sees_all_seed_modules(client: TestClient) -> None:
    assert (
        client.post("/auth/login", json={"account": "root", "password": "s3cret"}).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200
    groups = {group["id"]: group for group in response.json()["groups"]}
    assert set(groups) == {
        "workbench",
        "admin",
        "metadata",
        "domain",
        "entity",
        "tags",
        "channel",
        "operations",
        "settings",
    }
    assert [m["id"] for m in groups["workbench"]["modules"]] == ["dashboard", "mcp"]
    assert [m["id"] for m in groups["admin"]["modules"]] == [
        "users",
        "user-groups",
        "subject-attributes",
        "identity-providers",
        "oauth-clients",
        "roles",
    ]
    assert [m["id"] for m in groups["metadata"]["modules"]] == [
        "sources",
        "catalog",
        "type-mappings",
    ]
    assert [m["id"] for m in groups["domain"]["modules"]] == ["domains"]
    assert [m["id"] for m in groups["entity"]["modules"]] == [
        "entities",
        "dictionaries",
        "entity-monitoring",
    ]
    assert [m["id"] for m in groups["tags"]["modules"]] == ["tags"]
    assert [m["id"] for m in groups["channel"]["modules"]] == [
        "channels",
        "channel-variables",
        "channel-dataset-usage",
    ]
    assert set(groups["channel"]["modules"][0]) == {"id", "label_key", "route"}
    assert [m["id"] for m in groups["operations"]["modules"]] == [
        "jobs",
        "schedules",
        "host",
        "services",
        "mirrors",
    ]
    assert [g["id"] for g in response.json()["groups"]] == [
        "workbench",
        "admin",
        "metadata",
        "domain",
        "entity",
        "tags",
        "channel",
        "operations",
        "settings",
    ]
    assert [m["id"] for m in groups["settings"]["modules"]] == [
        "settings",
        "branding",
        "webhooks",
        "email-accounts",
        "http-accounts",
        "inbound-credentials",
        "model-services",
    ]
    assert groups["settings"]["modules"][0]["label_key"] == "settings.title"
    assert groups["settings"]["modules"][0]["route"] == "/console/settings"


def test_operator_omits_admin_and_settings(client: TestClient) -> None:
    assert (
        client.post("/auth/login", json={"account": "op", "password": "op-pass"}).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200
    groups = response.json()["groups"]
    assert len(groups) == 1
    assert groups[0]["id"] == "workbench"
    assert [m["id"] for m in groups[0]["modules"]] == ["dashboard", "mcp"]
    assert "admin" not in {group["id"] for group in groups}
    assert "settings" not in {group["id"] for group in groups}


def test_console_access_only_sees_mcp_in_workbench(
    client: TestClient, store_bundle
) -> None:
    user_store, role_store, _sessions = store_bundle
    role = create_role(
        role_store,
        key="console_only",
        name="Console only",
        permissions=["console:access"],
    )
    user_store.create_user(
        account="guest",
        display_name="Guest",
        password_hash=hash_password("s3cret"),
        role_id=role.id,
    )
    assert (
        client.post(
            "/auth/login", json={"account": "guest", "password": "s3cret"}
        ).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200, response.text
    groups = response.json()["groups"]
    assert [group["id"] for group in groups] == ["workbench"]
    assert [module["id"] for module in groups[0]["modules"]] == ["mcp"]
    assert "account" not in {
        module["id"] for group in groups for module in group["modules"]
    }


def test_without_tag_read_entity_is_followed_by_channel(
    client: TestClient, store_bundle
) -> None:
    user_store, role_store, _sessions = store_bundle
    role = create_role(
        role_store,
        key="record_reader",
        name="Record reader",
        permissions=["console:access", "entity:read", "channel:read"],
    )
    user_store.create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password("s3cret"),
        role_id=role.id,
    )
    assert (
        client.post(
            "/auth/login", json={"account": "reader", "password": "s3cret"}
        ).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200, response.text
    ids = [group["id"] for group in response.json()["groups"]]
    assert "tags" not in ids
    assert ids.index("entity") < ids.index("channel")
    assert ids[ids.index("entity") + 1] == "channel"


def test_jobs_run_does_not_show_host(client: TestClient, store_bundle) -> None:
    user_store, role_store, _sessions = store_bundle
    role = create_role(
        role_store,
        key="job_runner",
        name="Job runner",
        permissions=["console:access", "jobs:run"],
    )
    user_store.create_user(
        account="runner",
        display_name="Runner",
        password_hash=hash_password("s3cret"),
        role_id=role.id,
    )
    assert (
        client.post(
            "/auth/login", json={"account": "runner", "password": "s3cret"}
        ).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200, response.text
    operations = next(
        group for group in response.json()["groups"] if group["id"] == "operations"
    )
    assert [module["id"] for module in operations["modules"]] == ["jobs", "schedules"]


def test_console_catalog_and_domain_errors_match_frontend_locales() -> None:
    import json
    from pathlib import Path
    from backend.admin.console_modules import CONSOLE_MODULE_CATALOG
    from backend.tags import errors as tag_errors

    repo_root = Path(__file__).resolve().parents[2]
    en = json.loads(
        (repo_root / "frontend/src/locales/en-US/common.json").read_text(encoding="utf-8")
    )
    zh = json.loads(
        (repo_root / "frontend/src/locales/zh-CN/common.json").read_text(encoding="utf-8")
    )
    icons_tsx = (repo_root / "frontend/src/components/icons.tsx").read_text(
        encoding="utf-8"
    )

    for module in CONSOLE_MODULE_CATALOG:
        for key in (module.group_label_key, module.label_key):
            assert isinstance(en.get(key), str) and en[key].strip(), f"en missing {key}"
            assert isinstance(zh.get(key), str) and zh[key].strip(), f"zh missing {key}"
        if module.icon is not None:
            assert (
                f'"{module.icon}":' in icons_tsx or f"  {module.icon}:" in icons_tsx
            ), f"icons.tsx missing {module.icon}"

    for name in tag_errors.__all__:
        cls = getattr(tag_errors, name)
        code = getattr(cls, "code", None)
        if not isinstance(code, str) or not code.startswith("DOMAIN_"):
            continue
        key = f"problems.{code}"
        assert isinstance(en.get(key), str) and en[key].strip(), f"en missing {key}"
        assert isinstance(zh.get(key), str) and zh[key].strip(), f"zh missing {key}"
        instance = cls(0, 0, 0) if code == "DOMAIN_IN_USE" else cls()
        assert en[key] != instance.message
    assert isinstance(en.get("problems.DOMAIN_IN_USE_BARE"), str)
    assert isinstance(zh.get("problems.DOMAIN_IN_USE_BARE"), str)
