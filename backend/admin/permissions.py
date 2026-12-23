"""Permission catalog and evaluation for the Management Foundation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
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
    "dictionary:read",
    "dictionary:write",
    "type_mapping:read",
    "type_mapping:write",
    "jobs:read",
]


@dataclass(frozen=True, slots=True)
class PermissionDefinition:
    key: Permission
    description: str
    group: str
    access_level: Literal["read", "write", "execute", "manage_permissions"]
    scope: tuple[str, ...]
    requires: tuple[Permission, ...] = ()
    data_access: bool = False
    privileged: bool = False
    read_preset: bool = False


# Stable wire order, independent of Console navigation and group placement.
PERMISSION_CATALOG = (
    PermissionDefinition(
        "console:access",
        "Sign in to the Management Console",
        "console",
        "read",
        ("personal",),
    ),
    PermissionDefinition(
        "dashboard:read",
        "View the console home",
        "dashboard",
        "read",
        ("personal",),
        read_preset=True,
    ),
    PermissionDefinition(
        "users:read",
        "View users, groups, memberships and subject attributes",
        "users",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "users:write",
        "Manage users, role assignments, groups, memberships and subject attributes",
        "users",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "roles:read",
        "List roles and the permission catalog",
        "roles",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "roles:write",
        "Create, update, and delete roles",
        "roles",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "settings:read",
        "View platform system parameters",
        "settings",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "settings:write",
        "Change platform system parameters",
        "settings",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "branding:read",
        "View site branding configuration",
        "branding",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "branding:write",
        "Change and reset site branding and assets",
        "branding",
        "write",
        ("site",),
    ),
    PermissionDefinition(
        "sources:read",
        "List and view Sources (non-secret fields)",
        "sources",
        "read",
        ("source",),
        read_preset=True,
    ),
    PermissionDefinition(
        "sources:write",
        "Create, update, and hard-delete (disabled only) Sources; set secrets; run reachability tests; creating a database Source also inserts the product-default structure Scheduled Task",
        "sources",
        "write",
        ("site", "source"),
        privileged=True,
    ),
    PermissionDefinition(
        "sources:access_manage",
        "Manage Source memberships and Source access levels",
        "source_members",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "sources:data_read",
        "Read all admitted mirror table columns with Source viewer membership",
        "source_data",
        "read",
        ("source",),
        data_access=True,
        privileged=True,
    ),
    PermissionDefinition(
        "metadata:read",
        "Browse the catalog, column definitions, semantics and joins",
        "metadata",
        "read",
        ("source",),
        read_preset=True,
    ),
    PermissionDefinition(
        "metadata:write",
        "Edit catalog semantics and join edges",
        "metadata",
        "write",
        ("source",),
    ),
    PermissionDefinition(
        "jobs:run",
        "Run and cancel Jobs and manage editable Scheduled Tasks",
        "jobs",
        "execute",
        ("site", "source"),
        privileged=True,
    ),
    PermissionDefinition(
        "query:run",
        "Run controlled read-only SQL against a Source endpoint",
        "query",
        "execute",
        ("source",),
        data_access=True,
        privileged=True,
        read_preset=True,
    ),
    PermissionDefinition(
        "catalog:sample",
        "Run Catalog Sample (structured live peek) on a Catalog Object",
        "sample",
        "read",
        ("source",),
        data_access=True,
        privileged=True,
    ),
    PermissionDefinition(
        "tokens:read",
        "List own User PAT metadata",
        "tokens",
        "read",
        ("personal",),
        read_preset=True,
    ),
    PermissionDefinition(
        "tokens:write",
        "Create, deactivate, restore, and soft-delete (deactivated only) own User PATs",
        "tokens",
        "write",
        ("personal",),
        privileged=True,
    ),
    PermissionDefinition(
        "audit:read",
        "Read management audit events",
        "audit",
        "read",
        ("site",),
        privileged=True,
        read_preset=True,
    ),
    PermissionDefinition(
        "identity_providers:read",
        "View identity providers",
        "identity_providers",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "identity_providers:write",
        "Create, update, test, and delete identity providers",
        "identity_providers",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "oauth_client:read",
        "List and view OAuth delegation clients",
        "oauth_client",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "oauth_client:write",
        "Create, update, rotate secrets, and delete OAuth delegation clients",
        "oauth_client",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "model_services:read",
        "View Model Services and embedding purpose state",
        "model_services",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "model_services:write",
        "Create, update, test, activate, close, open, clean, rebuild, and delete Model Services",
        "model_services",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:read",
        "Read Business Entity definitions, versions, and attributes",
        "entity_definitions",
        "read",
        ("visible_entity",),
        read_preset=True,
    ),
    PermissionDefinition(
        "entity:write",
        "Manage all Business Entity definitions, including publishing and deprecation",
        "entity_site",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:write_assigned",
        "Manage definitions of assigned Business Entities",
        "entity_assigned",
        "write",
        ("assigned_entity",),
        requires=("entity:read",),
    ),
    PermissionDefinition(
        "entity:create",
        "Create a Business Entity",
        "entity_assigned",
        "write",
        ("site", "assigned_entity"),
        requires=("entity:write_assigned", "entity:read"),
    ),
    PermissionDefinition(
        "entity:drop_table",
        "Enqueue an Entity Table drop",
        "entity_drop",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:access_manage",
        "Manage Entity access ladders, profiles, grants, and restrictions",
        "entity_policy",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:access_manage_assigned",
        "Manage access policy of assigned Business Entities",
        "entity_assigned_policy",
        "manage_permissions",
        ("assigned_entity",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:access_log_read",
        "Read site-wide Entity access logs, consumer identities, and SQL summaries",
        "entity_logs",
        "read",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:membership_manage",
        "Assign Entity Memberships",
        "entity_members",
        "manage_permissions",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "entity:data_read",
        "Read Entity Data API schema, get, and query",
        "entity_data",
        "read",
        ("grant",),
        data_access=True,
        privileged=True,
    ),
    PermissionDefinition(
        "entity:data_write",
        "Write Entity Data API rows (also requires entity:data_read)",
        "entity_data",
        "write",
        ("grant",),
        data_access=True,
        privileged=True,
    ),
    PermissionDefinition(
        "channel:read",
        "View channels, variables, monitoring, recorded executions and dataset rows",
        "channel",
        "read",
        ("site",),
        data_access=True,
        privileged=True,
        read_preset=True,
    ),
    PermissionDefinition(
        "channel:write",
        "Manage, publish and run channels, cancel runs and manage variables",
        "channel",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "channel:code_write",
        "Add or edit a Data Channel Code node, and publish a draft that contains one",
        "channel_code",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "channel:source_query",
        "Add or edit a Data Channel live Source query node, and publish a draft that contains one",
        "channel_query",
        "write",
        ("site", "source"),
        privileged=True,
    ),
    PermissionDefinition(
        "tag:read", "List and view Tags", "tag", "read", ("site",), read_preset=True
    ),
    PermissionDefinition(
        "tag:write",
        "Create, rename, describe, and delete Tags",
        "tag",
        "write",
        ("site",),
    ),
    PermissionDefinition(
        "domain:read",
        "List and view Business Domains and domain panoramas",
        "domain",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "domain:write",
        "Manage Business Domains and transfer all their assets, including hidden assets",
        "domain",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "webhook:read",
        "List and view Webhooks",
        "webhook",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "webhook:write",
        "Create, update, test, and delete Webhooks",
        "webhook",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "email_account:read",
        "List and view Email Accounts",
        "email_account",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "email_account:write",
        "Create, update, test, and delete Email Accounts",
        "email_account",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "http_account:read",
        "List and view HTTP Accounts",
        "http_account",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "http_account:write",
        "Create, update, and delete HTTP Accounts",
        "http_account",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "inbound_credential:read",
        "List and view Inbound Credentials",
        "inbound_credential",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "inbound_credential:write",
        "Create, update, and delete Inbound Credentials",
        "inbound_credential",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "host:read",
        "View host and Postgres occupancy",
        "host",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "dictionary:read",
        "View shared Dictionaries, codes and visible Entity references",
        "dictionary",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "dictionary:write",
        "Manage shared Dictionaries and change active codes for subsequent writes",
        "dictionary",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "type_mapping:read",
        "View global type mappings",
        "type_mapping",
        "read",
        ("site",),
        read_preset=True,
    ),
    PermissionDefinition(
        "type_mapping:write",
        "Change non-product type mappings for future structure collections",
        "type_mapping",
        "write",
        ("site",),
        privileged=True,
    ),
    PermissionDefinition(
        "jobs:read",
        "View Jobs, results, logs, statistics and Scheduled Tasks",
        "jobs",
        "read",
        ("site", "source"),
        privileged=True,
        read_preset=True,
    ),
)
BY_KEY = {item.key: item for item in PERMISSION_CATALOG}
ALL_PERMISSIONS = tuple(BY_KEY)
PERMISSION_DEPENDENCIES = {
    item.key: item.requires for item in PERMISSION_CATALOG if item.requires
}
CATALOG_REVISION = hashlib.sha256(
    json.dumps(
        [asdict(item) for item in PERMISSION_CATALOG],
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
).hexdigest()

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


def permissions_include(
    permissions: list[str] | tuple[str, ...], permission: str
) -> bool:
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
