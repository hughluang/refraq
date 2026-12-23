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

MCP = {"id": "mcp", "label_key": "mcp.title", "route": "/console/mcp"}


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
        role_ids=(super_admin.id,),
    )
    user_store.create_user(
        account="op",
        display_name="Operator",
        password_hash=hash_password("op-pass"),
        role_ids=(operator.id,),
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
    navigation = response.json()
    assert set(navigation) == {"sections", "utilities"}
    assert navigation["utilities"] == [MCP]
    sections = navigation["sections"]
    assert [section["id"] for section in sections] == [
        "home",
        "data-products",
        "governance-operations",
        "platform",
    ]
    expected = [
        [("workbench", "layout-dashboard", ["dashboard"])],
        [
            ("data-access", "database", ["sources", "catalog", "mirrors", "type-mappings"]),
            ("business-entities", "box", ["entities", "dictionaries"]),
            ("data-channels", "route", ["channels", "channel-variables"]),
        ],
        [
            ("governance", "shield-lock", ["domains", "tags"]),
            (
                "operations",
                "activity",
                ["entity-monitoring", "channel-monitoring", "schedules", "jobs"],
            ),
        ],
        [
            (
                "integrations",
                "plug",
                [
                    "http-accounts",
                    "webhooks",
                    "email-accounts",
                    "inbound-credentials",
                    "model-services",
                ],
            ),
            (
                "identity",
                "users",
                [
                    "users",
                    "user-groups",
                    "roles",
                    "subject-attributes",
                    "identity-providers",
                    "oauth-clients",
                ],
            ),
            ("platform", "settings", ["settings", "branding", "host", "services"]),
        ],
    ]
    identities = {
        module["id"]: module
        for module in client.get("/console/module-identities").json()["modules"]
    }
    for section, workspaces in zip(sections, expected, strict=True):
        assert set(section) == {"id", "label_key", "workspaces"}
        section_id = section["id"]
        assert section["label_key"] == (
            None if section_id == "home" else f"layout.section.{section_id}"
        )
        for workspace, (workspace_id, icon, module_ids) in zip(
            section["workspaces"], workspaces, strict=True
        ):
            assert workspace == {
                "id": workspace_id,
                "label_key": f"layout.workspace.{workspace_id}",
                "icon": icon,
                "route": identities[module_ids[0]]["routes"]["list"],
                "modules": [
                    {
                        "id": module_id,
                        "label_key": identities[module_id]["label_key"],
                        "route": identities[module_id]["routes"]["list"],
                    }
                    for module_id in module_ids
                ],
            }


def test_operator_sees_only_workbench_and_mcp(client: TestClient) -> None:
    assert (
        client.post("/auth/login", json={"account": "op", "password": "op-pass"}).status_code == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200
    navigation = response.json()
    assert navigation["utilities"] == [MCP]
    (home,) = navigation["sections"]
    assert home["id"] == "home"
    assert home["label_key"] is None
    (workbench,) = home["workspaces"]
    assert workbench["id"] == "workbench"
    assert workbench["modules"] == [
        {"id": "dashboard", "label_key": "layout.nav.home", "route": "/console"}
    ]


def _navigation_for(client: TestClient, store_bundle, *permissions: str) -> dict:
    user_store, role_store, _sessions = store_bundle
    role = create_role(
        role_store,
        key="reader",
        name="Reader",
        permissions=["console:access", *permissions],
    )
    user_store.create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password("s3cret"),
        role_ids=(role.id,),
    )
    assert (
        client.post("/auth/login", json={"account": "reader", "password": "s3cret"}).status_code
        == 200
    )
    response = client.get("/console/navigation")
    assert response.status_code == 200, response.text
    return response.json()


def test_console_access_alone_has_only_mcp(client: TestClient, store_bundle) -> None:
    assert _navigation_for(client, store_bundle) == {"sections": [], "utilities": [MCP]}


def test_empty_workspaces_are_pruned_and_defaults_follow_visible_modules(
    client: TestClient, store_bundle
) -> None:
    navigation = _navigation_for(
        client, store_bundle, "channel:read", "metadata:read", "roles:read"
    )
    assert navigation["utilities"] == [MCP]
    assert [
        (
            section["id"],
            workspace["id"],
            workspace["route"],
            [module["id"] for module in workspace["modules"]],
        )
        for section in navigation["sections"]
        for workspace in section["workspaces"]
    ] == [
        ("data-products", "data-access", "/console/catalog", ["catalog", "mirrors"]),
        ("data-products", "data-channels", "/console/channels", ["channels", "channel-variables"]),
        (
            "governance-operations",
            "operations",
            "/console/monitoring/channels",
            ["channel-monitoring"],
        ),
        ("platform", "identity", "/console/roles", ["roles"]),
    ]


def test_jobs_read_defaults_to_schedules_and_does_not_show_host(
    client: TestClient, store_bundle
) -> None:
    (section,) = _navigation_for(client, store_bundle, "jobs:read")["sections"]
    assert section["id"] == "governance-operations"
    (operations,) = section["workspaces"]
    assert operations["id"] == "operations"
    assert operations["route"] == "/console/schedules"
    assert [module["id"] for module in operations["modules"]] == ["schedules", "jobs"]


def test_any_list_permission_is_sufficient_but_other_actions_do_not_grant_navigation() -> None:
    from backend.admin.console import build_navigation

    navigation = build_navigation(
        ["sources:access_manage", "entity:data_read", "metadata:write", "tokens:read"]
    )
    assert not navigation.utilities
    assert [
        module.id
        for section in navigation.sections
        for workspace in section.workspaces
        for module in workspace.modules
    ] == ["sources", "entities", "entity-monitoring"]


def test_console_catalog_and_domain_errors_match_frontend_locales() -> None:
    import json
    from pathlib import Path
    from backend.admin.console import CONSOLE_MODULE_CATALOG
    from backend.admin.console.structure import CONSOLE_STRUCTURE
    from backend.tags import errors as tag_errors

    repo_root = Path(__file__).resolve().parents[2]
    en = json.loads(
        (repo_root / "frontend/src/locales/en-US/common.json").read_text(encoding="utf-8")
    )
    zh = json.loads(
        (repo_root / "frontend/src/locales/zh-CN/common.json").read_text(encoding="utf-8")
    )
    icons_tsx = (repo_root / "frontend/src/components/icons.tsx").read_text(encoding="utf-8")

    workspaces = [
        workspace for section in CONSOLE_STRUCTURE.sections for workspace in section.workspaces
    ]
    icons = {module.icon for module in CONSOLE_MODULE_CATALOG if module.icon is not None}
    icons.update(workspace.icon for workspace in workspaces)
    for icon in icons:
        assert f'"{icon}":' in icons_tsx or f"  {icon}:" in icons_tsx, f"icons.tsx missing {icon}"

    keys = {module.label_key for module in CONSOLE_MODULE_CATALOG}
    keys.update(
        section.label_key for section in CONSOLE_STRUCTURE.sections if section.label_key is not None
    )
    keys.update(workspace.label_key for workspace in workspaces)
    missing = [
        f"{name}: {key}"
        for name, locale in (("en-US", en), ("zh-CN", zh))
        for key in sorted(keys)
        if not isinstance(locale.get(key), str) or not locale[key].strip()
    ]
    assert not missing, "Missing Console translations:\n" + "\n".join(missing)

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
