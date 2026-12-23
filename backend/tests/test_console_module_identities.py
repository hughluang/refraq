"""Console module-identity API tests for docs/api-contracts-console.md."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("REFRAQ_SKIP_SEED", "1")

from backend.admin.security import hash_password  # noqa: E402
from backend.main import app  # noqa: E402
from backend.admin.roles import seed_roles  # noqa: E402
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

EXPECTED_ICONS = {
    "dashboard": "layout-dashboard",
    "mirrors": "database",
    "oauth-clients": "key",
    "users": "users",
    "user-groups": "users-group",
    "subject-attributes": "id-badge",
    "identity-providers": "plug",
    "roles": "shield-lock",
    "tokens": "key",
    "sources": "database",
    "catalog": "table",
    "type-mappings": "arrows-exchange",
    "entities": "box",
    "dictionaries": "book",
    "entity-monitoring": "activity",
    "tags": "tag",
    "domains": "stack-2",
    "channels": "route",
    "channel-monitoring": "activity",
    "channel-variables": "variable",
    "jobs": "list-check",
    "schedules": "clock",
    "host": "chart-bar",
    "services": "activity",
    "settings": "settings",
    "branding": "palette",
    "webhooks": "webhook",
    "email-accounts": "mail",
    "http-accounts": "world",
    "inbound-credentials": "lock",
    "model-services": "brain",
    "mcp": "plug",
    "account": "user-circle",
}

EXPECTED_IDENTITIES = {
    "mirrors": {
        "label_key": "mirrors.title",
        "routes": {
            "list": "/console/mirrors",
            "create": None,
            "edit": None,
            "show": "/console/mirrors/:id",
            "aliases": [
                {"path": "/console/mirrors/diagnostics", "action": "list"},
                {"path": "/console/mirrors/inventory", "action": "list"},
                {"path": "/console/mirrors/setup", "action": "list"},
            ],
        },
        "actions": {
            "list": ["metadata:read", "sources:write", "settings:read", "settings:write"],
            "create": None,
            "edit": "sources:write",
            "delete": "sources:write",
            "show": "metadata:read",
            "sample": None,
        },
    },
    "dashboard": {
        "label_key": "layout.nav.home",
        "routes": {"list": "/console", "create": None, "edit": None, "show": None, "aliases": []},
        "actions": {
            "list": "dashboard:read",
            "create": None,
            "edit": None,
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "users": {
        "label_key": "users.title",
        "routes": {
            "list": "/console/users",
            "create": "/console/users/new",
            "edit": None,
            "show": "/console/users/:id",
            "aliases": [],
        },
        "actions": {
            "list": "users:read",
            "create": "users:write",
            "edit": "users:write",
            "delete": "users:write",
            "show": "users:read",
            "sample": None,
        },
    },
    "user-groups": {
        "label_key": "userGroups.title",
        "routes": {
            "list": "/console/user-groups",
            "create": None,
            "edit": None,
            "show": "/console/user-groups/:id",
            "aliases": [],
        },
        "actions": {
            "list": "users:read",
            "create": "users:write",
            "edit": "users:write",
            "delete": "users:write",
            "show": "users:read",
            "sample": None,
        },
    },
    "subject-attributes": {
        "label_key": "subjectAttributes.title",
        "routes": {
            "list": "/console/subject-attributes",
            "create": None,
            "edit": None,
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "users:read",
            "create": "users:write",
            "edit": "users:write",
            "delete": "users:write",
            "show": None,
            "sample": None,
        },
    },
    "identity-providers": {
        "label_key": "identityProviders.title",
        "routes": {
            "list": "/console/identity-providers",
            "create": "/console/identity-providers/new",
            "edit": "/console/identity-providers/:id/edit",
            "show": "/console/identity-providers/:id",
            "aliases": [],
        },
        "actions": {
            "list": "identity_providers:read",
            "create": "identity_providers:write",
            "edit": "identity_providers:write",
            "delete": "identity_providers:write",
            "show": "identity_providers:read",
            "sample": None,
        },
    },
    "oauth-clients": {
        "label_key": "oauthClients.title",
        "routes": {
            "list": "/console/oauth-clients",
            "create": "/console/oauth-clients/new",
            "edit": "/console/oauth-clients/:id/edit",
            "show": "/console/oauth-clients/:id",
            "aliases": [],
        },
        "actions": {
            "list": "oauth_client:read",
            "create": "oauth_client:write",
            "edit": "oauth_client:write",
            "delete": "oauth_client:write",
            "show": "oauth_client:read",
            "sample": None,
        },
    },
    "roles": {
        "label_key": "roles.title",
        "routes": {
            "list": "/console/roles",
            "create": "/console/roles/new",
            "edit": "/console/roles/:id",
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "roles:read",
            "create": "roles:write",
            "edit": "roles:write",
            "delete": "roles:write",
            "show": None,
            "sample": None,
        },
    },
    "tokens": {
        "label_key": "tokens.title",
        "routes": {"list": None, "create": None, "edit": None, "show": None, "aliases": []},
        "actions": {
            "list": "tokens:read",
            "create": "tokens:write",
            "edit": "tokens:write",
            "delete": "tokens:write",
            "show": None,
            "sample": None,
        },
    },
    "sources": {
        "label_key": "sources.title",
        "routes": {
            "list": "/console/sources",
            "create": "/console/sources/new",
            "edit": "/console/sources/:id/edit",
            "show": "/console/sources/:id",
            "aliases": [
                {
                    "path": "/console/sources/:id/structure-diffs",
                    "action": "show",
                },
                {
                    "path": "/console/sources/:id/structure-diffs/:diffId",
                    "action": "show",
                },
            ],
        },
        "actions": {
            "list": ["sources:read", "sources:access_manage"],
            "create": "sources:write",
            "edit": "sources:write",
            "delete": "sources:write",
            "show": ["sources:read", "sources:access_manage"],
            "sample": None,
        },
    },
    "catalog": {
        "label_key": "catalog.title",
        "routes": {
            "list": "/console/catalog",
            "create": None,
            "edit": None,
            "show": "/console/catalog/:id",
            "aliases": [],
        },
        "actions": {
            "list": "metadata:read",
            "create": None,
            "edit": "metadata:write",
            "delete": None,
            "show": "metadata:read",
            "sample": "catalog:sample",
        },
    },
    "type-mappings": {
        "label_key": "typeMappings.title",
        "routes": {
            "list": "/console/type-mappings",
            "create": None,
            "edit": "/console/type-mappings",
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "type_mapping:read",
            "create": None,
            "edit": "type_mapping:write",
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "domains": {
        "label_key": "domains.title",
        "routes": {
            "list": "/console/domains",
            "create": None,
            "edit": None,
            "show": "/console/domains/:id",
            "aliases": [],
        },
        "actions": {
            "list": "domain:read",
            "create": "domain:write",
            "edit": "domain:write",
            "delete": "domain:write",
            "show": "domain:read",
            "sample": None,
        },
    },
    "entities": {
        "label_key": "entities.title",
        "routes": {
            "list": "/console/entities",
            "create": "/console/entities/new",
            "edit": "/console/entities/:id/edit",
            "show": "/console/entities/:id",
            "aliases": [],
        },
        "actions": {
            "list": ["entity:read", "entity:data_read", "entity:access_manage", "entity:access_manage_assigned", "entity:membership_manage"],
            "create": ["entity:write", "entity:create"],
            "edit": ["entity:write", "entity:write_assigned"],
            "delete": ["entity:write", "entity:write_assigned"],
            "show": ["entity:read", "entity:data_read", "entity:access_manage", "entity:access_manage_assigned", "entity:membership_manage"],
            "sample": None,
        },
    },
    "dictionaries": {
        "label_key": "dictionaries.title",
        "routes": {
            "list": "/console/dictionaries",
            "create": "/console/dictionaries/new",
            "edit": "/console/dictionaries/:id/edit",
            "show": "/console/dictionaries/:id",
            "aliases": [],
        },
        "actions": {
            "list": "dictionary:read",
            "create": "dictionary:write",
            "edit": "dictionary:write",
            "delete": "dictionary:write",
            "show": "dictionary:read",
            "sample": None,
        },
    },
    "entity-monitoring": {
        "label_key": "entityMonitoring.title",
        "routes": {
            "list": "/console/monitoring/entities",
            "create": None,
            "edit": None,
            "show": "/console/monitoring/entities/:id",
            "aliases": [],
        },
        "actions": {
            "list": ["entity:read", "entity:access_manage", "entity:access_manage_assigned", "entity:access_log_read", "entity:data_read"],
            "create": None,
            "edit": None,
            "delete": None,
            "show": ["entity:read", "entity:access_manage", "entity:access_manage_assigned", "entity:access_log_read", "entity:data_read"],
            "sample": None,
        },
    },
    "tags": {
        "label_key": "tags.title",
        "routes": {
            "list": "/console/tags",
            "create": "/console/tags/new",
            "edit": "/console/tags/:id/edit",
            "show": "/console/tags/:id",
            "aliases": [],
        },
        "actions": {
            "list": "tag:read",
            "create": "tag:write",
            "edit": "tag:write",
            "delete": "tag:write",
            "show": "tag:read",
            "sample": None,
        },
    },
    "channels": {
        "label_key": "channels.title",
        "routes": {
            "list": "/console/channels",
            "create": "/console/channels/new",
            "edit": "/console/channels/:id/edit",
            "show": "/console/channels/:id",
            "aliases": [
                {
                    "path": "/console/channels/:id/runs/:jobId",
                    "action": "show",
                },
            ],
        },
        "actions": {
            "list": "channel:read",
            "create": "channel:write",
            "edit": "channel:write",
            "delete": "channel:write",
            "show": "channel:read",
            "sample": None,
        },
    },
    "channel-variables": {
        "label_key": "channelVariables.title",
        "routes": {
            "list": "/console/channels/variables",
            "create": None,
            "edit": None,
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "channel:read",
            "create": None,
            "edit": None,
            "delete": "channel:write",
            "show": None,
            "sample": None,
        },
    },
    "channel-monitoring": {
        "label_key": "channelMonitoring.title",
        "routes": {
            "list": "/console/monitoring/channels",
            "create": None,
            "edit": None,
            "show": "/console/monitoring/channels/:id",
            "aliases": [],
        },
        "actions": {
            "list": "channel:read",
            "create": None,
            "edit": None,
            "delete": None,
            "show": "channel:read",
            "sample": None,
        },
    },
    "jobs": {
        "label_key": "jobs.title",
        "routes": {"list": "/console/jobs", "create": None, "edit": None, "show": None, "aliases": []},
        "actions": {
            "list": "jobs:read",
            "create": None,
            "edit": None,
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "schedules": {
        "label_key": "schedules.title",
        "routes": {
            "list": "/console/schedules",
            "create": None,
            "edit": "/console/schedules",
            "show": "/console/sources/:id/schedules",
            "aliases": [],
        },
        "actions": {
            "list": "jobs:read",
            "create": None,
            "edit": "jobs:run",
            "delete": "jobs:run",
            "show": "jobs:read",
            "sample": None,
        },
    },
    "host": {
        "label_key": "host.title",
        "routes": {
            "list": "/console/host",
            "create": None,
            "edit": None,
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "host:read",
            "create": None,
            "edit": None,
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "services": {
        "label_key": "services.title",
        "routes": {
            "list": "/console/services",
            "create": None,
            "edit": None,
            "show": "/console/services/metadata",
            "aliases": [],
        },
        "actions": {
            "list": "host:read",
            "create": None,
            "edit": None,
            "delete": None,
            "show": ["metadata:read", "host:read"],
            "sample": None,
        },
    },
    "settings": {
        "label_key": "settings.title",
        "routes": {
            "list": "/console/settings",
            "create": None,
            "edit": None,
            "show": None,
            "aliases": [
                {"path": "/console/settings/notification-channel", "action": "list"},
            ],
        },
        "actions": {
            "list": "settings:read",
            "create": None,
            "edit": "settings:write",
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "branding": {
        "label_key": "branding.title",
        "routes": {
            "list": "/console/branding",
            "create": None,
            "edit": None,
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "branding:read",
            "create": None,
            "edit": "branding:write",
            "delete": None,
            "show": None,
            "sample": None,
        },
    },
    "webhooks": {
        "label_key": "webhooks.title",
        "routes": {
            "list": "/console/webhooks",
            "create": "/console/webhooks/new",
            "edit": "/console/webhooks/:id/edit",
            "show": "/console/webhooks/:id",
            "aliases": [],
        },
        "actions": {
            "list": "webhook:read",
            "create": "webhook:write",
            "edit": "webhook:write",
            "delete": "webhook:write",
            "show": "webhook:read",
            "sample": None,
        },
    },
    "email-accounts": {
        "label_key": "emailAccounts.title",
        "routes": {
            "list": "/console/email-accounts",
            "create": "/console/email-accounts/new",
            "edit": "/console/email-accounts/:id/edit",
            "show": "/console/email-accounts/:id",
            "aliases": [],
        },
        "actions": {
            "list": "email_account:read",
            "create": "email_account:write",
            "edit": "email_account:write",
            "delete": "email_account:write",
            "show": "email_account:read",
            "sample": None,
        },
    },
    "http-accounts": {
        "label_key": "httpAccounts.title",
        "routes": {
            "list": "/console/http-accounts",
            "create": "/console/http-accounts/new",
            "edit": "/console/http-accounts/:id/edit",
            "show": "/console/http-accounts/:id",
            "aliases": [],
        },
        "actions": {
            "list": "http_account:read",
            "create": "http_account:write",
            "edit": "http_account:write",
            "delete": "http_account:write",
            "show": "http_account:read",
            "sample": None,
        },
    },
    "inbound-credentials": {
        "label_key": "inboundCredentials.title",
        "routes": {
            "list": "/console/inbound-credentials",
            "create": "/console/inbound-credentials/new",
            "edit": "/console/inbound-credentials/:id/edit",
            "show": "/console/inbound-credentials/:id",
            "aliases": [],
        },
        "actions": {
            "list": "inbound_credential:read",
            "create": "inbound_credential:write",
            "edit": "inbound_credential:write",
            "delete": "inbound_credential:write",
            "show": "inbound_credential:read",
            "sample": None,
        },
    },
    "model-services": {
        "label_key": "modelServices.title",
        "routes": {
            "list": "/console/model-services",
            "create": "/console/model-services",
            "edit": "/console/model-services",
            "show": None,
            "aliases": [],
        },
        "actions": {
            "list": "model_services:read",
            "create": "model_services:write",
            "edit": "model_services:write",
            "delete": "model_services:write",
            "show": None,
            "sample": None,
        },
    },
    "mcp": {
        "label_key": "mcp.title",
        "routes": {
            "list": "/console/mcp",
            "create": None,
            "edit": None,
            "show": "/console/mcp/metadata",
            "aliases": [
                {"path": "/console/mcp/entity", "action": "show"},
            ],
        },
        "actions": {
            "list": "console:access",
            "create": None,
            "edit": None,
            "delete": None,
            "show": "console:access",
            "sample": None,
        },
    },
    "account": {
        "label_key": "account.title",
        "routes": {
            "list": None,
            "create": None,
            "edit": None,
            "show": "/console/account",
            "aliases": [],
        },
        "actions": {
            "list": "console:access",
            "create": None,
            "edit": None,
            "delete": None,
            "show": "console:access",
            "sample": None,
        },
    },
}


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


def test_module_identities_requires_auth(client: TestClient) -> None:
    response = client.get("/console/module-identities")
    assert response.status_code == 401


def test_module_identities_contract_for_super_admin(client: TestClient) -> None:
    assert (
        client.post("/auth/login", json={"account": "root", "password": "s3cret"}).status_code
        == 200
    )
    response = client.get("/console/module-identities")
    assert response.status_code == 200
    modules = {module["id"]: module for module in response.json()["modules"]}
    assert len(modules) == len(response.json()["modules"])
    assert set(modules) == set(EXPECTED_IDENTITIES)
    assert set(EXPECTED_ICONS) == set(EXPECTED_IDENTITIES)
    for module_id, expected in EXPECTED_IDENTITIES.items():
        actual = modules[module_id]
        assert set(actual) == {"id", "label_key", "routes", "actions", "icon"}
        assert actual["label_key"] == expected["label_key"]
        assert actual["routes"] == expected["routes"]
        assert actual["actions"] == expected["actions"]
        assert actual["icon"] == EXPECTED_ICONS[module_id]


def test_operator_receives_full_unfiltered_identities(client: TestClient) -> None:
    """Identities are UX wiring, not nav: operator still gets every Foundation module."""
    assert (
        client.post("/auth/login", json={"account": "op", "password": "op-pass"}).status_code
        == 200
    )
    identities = client.get("/console/module-identities")
    assert identities.status_code == 200
    assert {m["id"] for m in identities.json()["modules"]} == set(EXPECTED_IDENTITIES)

    navigation = client.get("/console/navigation")
    assert navigation.status_code == 200
    assert _navigation_ids(navigation.json()) == {"dashboard", "mcp"}


def _navigation_ids(navigation: dict) -> set[str]:
    return {
        module["id"]
        for section in navigation["sections"]
        for workspace in section["workspaces"]
        for module in workspace["modules"]
    } | {module["id"] for module in navigation["utilities"]}


def test_identity_only_modules_not_in_navigation(client: TestClient) -> None:
    assert (
        client.post("/auth/login", json={"account": "root", "password": "s3cret"}).status_code
        == 200
    )
    navigation = client.get("/console/navigation")
    assert navigation.status_code == 200
    assert _navigation_ids(navigation.json()) == set(EXPECTED_IDENTITIES) - {"account", "tokens"}
    identities = client.get("/console/module-identities")
    assert identities.status_code == 200
    modules = {module["id"]: module for module in identities.json()["modules"]}
    assert modules["account"]["routes"]["list"] is None
    assert modules["account"]["routes"]["show"] == "/console/account"
    assert modules["tokens"]["routes"]["list"] is None
