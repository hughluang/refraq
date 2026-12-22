"""Permission catalog and evaluation for the Management Foundation."""

from __future__ import annotations

from typing import Literal

from backend.admin.errors import RoleInvalidPermission


Permission = Literal[
    "console:access",
    "dashboard:read",
    "users:read",
    "users:write",
    "roles:read",
    "roles:write",
    "settings:read",
    "settings:write",
    "branding:read",
    "branding:write",
    "sources:read",
    "sources:write",
    "sources:access_manage",
    "sources:data_read",
    "metadata:read",
    "metadata:write",
    "jobs:run",
    "query:run",
    "catalog:sample",
    "tokens:read",
    "tokens:write",
    "audit:read",
    "identity_providers:read",
    "identity_providers:write",
    "oauth_client:read",
    "oauth_client:write",
    "model_services:read",
    "model_services:write",
    "entity:read",
    "entity:write",
    "entity:write_assigned",
    "entity:create",
    "entity:drop_table",
    "entity:access_manage",
    "entity:access_manage_assigned",
    "entity:access_log_read",
    "entity:membership_manage",
    "entity:data_read",
    "entity:data_write",
    "channel:read",
    "channel:write",
    "channel:code_write",
    "channel:source_query",
    "tag:read",
    "tag:write",
    "domain:read",
    "domain:write",
    "webhook:read",
    "webhook:write",
    "email_account:read",
    "email_account:write",
    "http_account:read",
    "http_account:write",
    "inbound_credential:read",
    "inbound_credential:write",
    "host:read",
]

ALL_PERMISSIONS: tuple[Permission, ...] = (
    "console:access",
    "dashboard:read",
    "users:read",
    "users:write",
    "roles:read",
    "roles:write",
    "settings:read",
    "settings:write",
    "branding:read",
    "branding:write",
    "sources:read",
    "sources:write",
    "sources:access_manage",
    "sources:data_read",
    "metadata:read",
    "metadata:write",
    "jobs:run",
    "query:run",
    "catalog:sample",
    "tokens:read",
    "tokens:write",
    "audit:read",
    "identity_providers:read",
    "identity_providers:write",
    "oauth_client:read",
    "oauth_client:write",
    "model_services:read",
    "model_services:write",
    "entity:read",
    "entity:write",
    "entity:write_assigned",
    "entity:create",
    "entity:drop_table",
    "entity:access_manage",
    "entity:access_manage_assigned",
    "entity:access_log_read",
    "entity:membership_manage",
    "entity:data_read",
    "entity:data_write",
    "channel:read",
    "channel:write",
    "channel:code_write",
    "channel:source_query",
    "tag:read",
    "tag:write",
    "domain:read",
    "domain:write",
    "webhook:read",
    "webhook:write",
    "email_account:read",
    "email_account:write",
    "http_account:read",
    "http_account:write",
    "inbound_credential:read",
    "inbound_credential:write",
    "host:read",
)

PERMISSION_DESCRIPTIONS: dict[Permission, str] = {
    "console:access": "Sign in to the Management Console",
    "dashboard:read": "View the console home",
    "users:read": "List and view users",
    "users:write": "Create users and change user status",
    "roles:read": "List roles and the permission catalog",
    "roles:write": "Create, update, and delete roles",
    "settings:read": "View platform system parameters",
    "settings:write": "Change platform system parameters",
    "branding:read": "View site branding configuration",
    "branding:write": "Change and reset site branding and assets",
    "sources:read": "List and view Sources (non-secret fields)",
    "sources:write": "Create, update, and hard-delete (disabled only) Sources; set secrets; run reachability tests; creating a database Source also inserts the product-default structure Scheduled Task",
    "sources:access_manage": "Manage Source memberships and Source access levels",
    "sources:data_read": "Read all admitted mirror table columns with Source viewer membership",
    "metadata:read": "Browse catalog objects, semantics, and joins",
    "metadata:write": "Write semantics and join edges",
    "jobs:run": "Enqueue and manage Jobs; manage domain Scheduled Tasks",
    "query:run": "Run controlled read-only SQL against a Source endpoint",
    "catalog:sample": "Run Catalog Sample (structured live peek) on a Catalog Object",
    "tokens:read": "List own User PAT metadata",
    "tokens:write": "Create, deactivate, restore, and soft-delete (deactivated only) own User PATs",
    "audit:read": "Read management audit events",
    "identity_providers:read": "View identity providers",
    "identity_providers:write": "Create, update, test, and delete identity providers",
    "oauth_client:read": "List and view OAuth delegation clients",
    "oauth_client:write": "Create, update, rotate secrets, and delete OAuth delegation clients",
    "model_services:read": "View Model Services and embedding purpose state",
    "model_services:write": "Create, update, test, activate, close, open, clean, rebuild, and delete Model Services",
    "entity:read": "Read Business Entity definitions, versions, and attributes",
    "entity:write": "Create and save unpublished Business Entity definitions, publish, open versions, deprecate, and delete a never-published definition",
    "entity:write_assigned": "Manage definitions of assigned Business Entities",
    "entity:create": "Create a Business Entity",
    "entity:drop_table": "Enqueue an Entity Table drop",
    "entity:access_manage": "Manage Entity access ladders, profiles, grants, and restrictions",
    "entity:access_manage_assigned": "Manage access policy of assigned Business Entities",
    "entity:access_log_read": "Read site-wide Entity access logs, consumer identities, and SQL summaries",
    "entity:membership_manage": "Assign Entity Memberships",
    "entity:data_read": "Read Entity Data API schema, get, and query",
    "entity:data_write": "Write Entity Data API rows (also requires entity:data_read)",
    "channel:read": "Read Data Channels, drafts, versions, and run lists",
    "channel:write": "Create, edit, save drafts, validate, publish, delete Data Channels, change the activation switch, start on-demand runs, and cancel channel runs",
    "channel:code_write": "Add or edit a Data Channel Code node, and publish a draft that contains one",
    "channel:source_query": "Add or edit a Data Channel live Source query node, and publish a draft that contains one",
    "tag:read": "List and view Tags",
    "tag:write": "Create, rename, describe, and delete Tags",
    "domain:read": "List and view Business Domains and domain panoramas",
    "domain:write": "Create, update, move, and delete Business Domains",
    "webhook:read": "List and view Webhooks",
    "webhook:write": "Create, update, test, and delete Webhooks",
    "email_account:read": "List and view Email Accounts",
    "email_account:write": "Create, update, test, and delete Email Accounts",
    "http_account:read": "List and view HTTP Accounts",
    "http_account:write": "Create, update, and delete HTTP Accounts",
    "inbound_credential:read": "List and view Inbound Credentials",
    "inbound_credential:write": "Create, update, and delete Inbound Credentials",
    "host:read": "View host and Postgres occupancy",
}

CATALOG_SET: frozenset[str] = frozenset(ALL_PERMISSIONS)

def is_known_permission(permission: str) -> bool:
    return permission in CATALOG_SET

ENTITY_MONITORING_PERMISSIONS: tuple[Permission, ...] = (
    "entity:read",
    "entity:access_manage",
    "entity:access_manage_assigned",
    "entity:access_log_read",
    "entity:data_read",
)

PERMISSION_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "entity:write_assigned": ("entity:read",),
    "entity:create": ("entity:write_assigned", "entity:read"),
}


def normalize_permissions(permissions: list[str]) -> list[str]:
    """Deduplicate while preserving catalog order; reject unknown keys and missing dependencies."""

    seen: set[str] = set()
    ordered: list[str] = []
    for key in permissions:
        if not is_known_permission(key):
            raise RoleInvalidPermission()
        if key in seen:
            continue
        seen.add(key)
    missing: list[str] = []
    for key, required in PERMISSION_DEPENDENCIES.items():
        if key not in seen:
            continue
        for dep in required:
            if dep not in seen and dep not in missing:
                missing.append(dep)
    if missing:
        raise RoleInvalidPermission(
            "Missing required permissions: " + ", ".join(missing)
        )
    for key in ALL_PERMISSIONS:
        if key in seen:
            ordered.append(key)
    return ordered

def permissions_include(permissions: list[str] | tuple[str, ...], permission: str) -> bool:
    return permission in permissions


def requirement_satisfied(
    permissions: list[str] | tuple[str, ...],
    requirement: str | tuple[str, ...] | list[str],
) -> bool:
    """True when the caller holds the single key, or any key of a list."""
    if isinstance(requirement, str):
        return permissions_include(permissions, requirement)
    return any(permissions_include(permissions, key) for key in requirement)

GRANTING_PERMISSIONS: frozenset[str] = frozenset(
    {
        "users:write",
        "roles:write",
        "identity_providers:write",
        "oauth_client:write",
        "entity:access_manage",
        "entity:access_manage_assigned",
        "entity:membership_manage",
        "sources:access_manage",
    }
)

# OAuth delegation and IdP default-role eligibility are independent policies.
FORBIDDEN_DELEGATED_SCOPES: frozenset[str] = frozenset(
    {
        "console:access",
        "tokens:write",
        "users:write",
        "roles:write",
        "identity_providers:write",
        "oauth_client:write",
        "entity:access_log_read",
        "entity:membership_manage",
        "sources:access_manage",
    }
)
