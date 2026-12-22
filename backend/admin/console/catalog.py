"""Code-seeded Console Module catalog for Management Console navigation and UX identity."""

from __future__ import annotations

from dataclasses import dataclass

from backend.admin.permissions import Permission

PermissionRequirement = Permission | tuple[Permission, ...]


@dataclass(frozen=True, slots=True)
class RouteAlias:
    """Exact path match for a Refine action when primary route slots are full."""

    path: str
    action: str


@dataclass(frozen=True, slots=True)
class ModuleRoutes:
    """Page routes for a module. `list` may be None for identity-only modules (no Console page)."""

    list: str | None
    create: str | None = None
    edit: str | None = None
    show: str | None = None
    aliases: tuple[RouteAlias, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleActions:
    list: PermissionRequirement
    create: PermissionRequirement | None = None
    edit: PermissionRequirement | None = None
    delete: PermissionRequirement | None = None
    show: PermissionRequirement | None = None
    sample: PermissionRequirement | None = None


@dataclass(frozen=True, slots=True)
class ModuleIdentity:
    id: str
    label_key: str
    routes: ModuleRoutes
    actions: ModuleActions
    icon: str | None = None


CONSOLE_MODULE_CATALOG: tuple[ModuleIdentity, ...] = (
    ModuleIdentity(
        id="mirrors",
        label_key="mirrors.title",
        icon="database",
        routes=ModuleRoutes(
            list="/console/mirrors",
            show="/console/mirrors/:id",
            aliases=(
                RouteAlias(path="/console/mirrors/diagnostics", action="list"),
                RouteAlias(path="/console/mirrors/inventory", action="list"),
                RouteAlias(path="/console/mirrors/setup", action="list"),
            ),
        ),
        actions=ModuleActions(
            list=("metadata:read", "sources:write", "settings:read", "settings:write"),
            show="metadata:read",
            edit="sources:write",
            delete="sources:write",
        ),
    ),
    ModuleIdentity(
        id="dashboard",
        label_key="layout.nav.home",
        icon="layout-dashboard",
        routes=ModuleRoutes(list="/console"),
        actions=ModuleActions(list="dashboard:read"),
    ),
    ModuleIdentity(
        id="users",
        label_key="users.title",
        icon="users",
        routes=ModuleRoutes(
            list="/console/users",
            create="/console/users/new",
            show="/console/users/:id",
        ),
        actions=ModuleActions(
            list="users:read",
            create="users:write",
            edit="users:write",
            delete="users:write",
            show="users:read",
        ),
    ),
    ModuleIdentity(
        id="user-groups",
        label_key="userGroups.title",
        icon="users-group",
        routes=ModuleRoutes(
            list="/console/user-groups",
            show="/console/user-groups/:id",
        ),
        actions=ModuleActions(
            list="users:read",
            create="users:write",
            edit="users:write",
            delete="users:write",
            show="users:read",
        ),
    ),
    ModuleIdentity(
        id="subject-attributes",
        label_key="subjectAttributes.title",
        icon="id-badge",
        routes=ModuleRoutes(list="/console/subject-attributes"),
        actions=ModuleActions(
            list="users:read",
            create="users:write",
            edit="users:write",
            delete="users:write",
        ),
    ),
    ModuleIdentity(
        id="identity-providers",
        label_key="identityProviders.title",
        icon="plug",
        routes=ModuleRoutes(
            list="/console/identity-providers",
            create="/console/identity-providers/new",
            show="/console/identity-providers/:id",
            edit="/console/identity-providers/:id/edit",
        ),
        actions=ModuleActions(
            list="identity_providers:read",
            create="identity_providers:write",
            show="identity_providers:read",
            edit="identity_providers:write",
            delete="identity_providers:write",
        ),
    ),
    ModuleIdentity(
        id="oauth-clients",
        label_key="oauthClients.title",
        icon="key",
        routes=ModuleRoutes(
            list="/console/oauth-clients",
            create="/console/oauth-clients/new",
            show="/console/oauth-clients/:id",
            edit="/console/oauth-clients/:id/edit",
        ),
        actions=ModuleActions(
            list="oauth_client:read",
            create="oauth_client:write",
            show="oauth_client:read",
            edit="oauth_client:write",
            delete="oauth_client:write",
        ),
    ),
    ModuleIdentity(
        id="roles",
        label_key="roles.title",
        icon="shield-lock",
        routes=ModuleRoutes(
            list="/console/roles",
            create="/console/roles/new",
            edit="/console/roles/:id",
        ),
        actions=ModuleActions(
            list="roles:read",
            create="roles:write",
            edit="roles:write",
            delete="roles:write",
        ),
    ),
    ModuleIdentity(
        id="tokens",
        label_key="tokens.title",
        icon="key",
        routes=ModuleRoutes(list=None),
        actions=ModuleActions(
            list="tokens:read",
            create="tokens:write",
            edit="tokens:write",
            delete="tokens:write",
        ),
    ),
    ModuleIdentity(
        id="sources",
        label_key="sources.title",
        icon="database",
        routes=ModuleRoutes(
            list="/console/sources",
            create="/console/sources/new",
            show="/console/sources/:id",
            edit="/console/sources/:id/edit",
            aliases=(
                RouteAlias(
                    path="/console/sources/:id/structure-diffs",
                    action="show",
                ),
                RouteAlias(
                    path="/console/sources/:id/structure-diffs/:diffId",
                    action="show",
                ),
            ),
        ),
        actions=ModuleActions(
            list=("sources:read", "sources:access_manage"),
            create="sources:write",
            edit="sources:write",
            delete="sources:write",
            show=("sources:read", "sources:access_manage"),
        ),
    ),
    ModuleIdentity(
        id="catalog",
        label_key="catalog.title",
        icon="table",
        routes=ModuleRoutes(
            list="/console/catalog",
            show="/console/catalog/:id",
        ),
        actions=ModuleActions(
            list="metadata:read",
            edit="metadata:write",
            show="metadata:read",
            sample="catalog:sample",
        ),
    ),
    ModuleIdentity(
        id="type-mappings",
        label_key="typeMappings.title",
        icon="arrows-exchange",
        routes=ModuleRoutes(
            list="/console/type-mappings",
            edit="/console/type-mappings",
        ),
        actions=ModuleActions(
            list="metadata:read",
            edit="metadata:write",
        ),
    ),
    ModuleIdentity(
        id="domains",
        label_key="domains.title",
        icon="stack-2",
        routes=ModuleRoutes(
            list="/console/domains",
            show="/console/domains/:id",
        ),
        actions=ModuleActions(
            list="domain:read",
            create="domain:write",
            edit="domain:write",
            delete="domain:write",
            show="domain:read",
        ),
    ),
    ModuleIdentity(
        id="entities",
        label_key="entities.title",
        icon="box",
        routes=ModuleRoutes(
            list="/console/entities",
            create="/console/entities/new",
            edit="/console/entities/:id/edit",
            show="/console/entities/:id",
        ),
        actions=ModuleActions(
            list=(
                "entity:read",
                "entity:data_read",
                "entity:access_manage",
                "entity:access_manage_assigned",
                "entity:membership_manage",
            ),
            create=("entity:write", "entity:create"),
            edit=("entity:write", "entity:write_assigned"),
            delete=("entity:write", "entity:write_assigned"),
            show=(
                "entity:read",
                "entity:data_read",
                "entity:access_manage",
                "entity:access_manage_assigned",
                "entity:membership_manage",
            ),
        ),
    ),
    ModuleIdentity(
        id="dictionaries",
        label_key="dictionaries.title",
        icon="book",
        routes=ModuleRoutes(
            list="/console/dictionaries",
            create="/console/dictionaries/new",
            edit="/console/dictionaries/:id/edit",
            show="/console/dictionaries/:id",
        ),
        actions=ModuleActions(
            list="entity:read",
            create="entity:write",
            edit="entity:write",
            delete="entity:write",
            show="entity:read",
        ),
    ),
    ModuleIdentity(
        id="entity-monitoring",
        label_key="entityMonitoring.title",
        icon="activity",
        routes=ModuleRoutes(
            list="/console/monitoring/entities",
            show="/console/monitoring/entities/:id",
        ),
        actions=ModuleActions(
            list=(
                "entity:read",
                "entity:access_manage",
                "entity:access_manage_assigned",
                "entity:data_read",
            ),
            show=(
                "entity:read",
                "entity:access_manage",
                "entity:access_manage_assigned",
                "entity:data_read",
            ),
        ),
    ),
    ModuleIdentity(
        id="tags",
        label_key="tags.title",
        icon="tag",
        routes=ModuleRoutes(
            list="/console/tags",
            create="/console/tags/new",
            edit="/console/tags/:id/edit",
            show="/console/tags/:id",
        ),
        actions=ModuleActions(
            list="tag:read",
            create="tag:write",
            edit="tag:write",
            delete="tag:write",
            show="tag:read",
        ),
    ),
    ModuleIdentity(
        id="channels",
        label_key="channels.title",
        icon="route",
        routes=ModuleRoutes(
            list="/console/channels",
            create="/console/channels/new",
            edit="/console/channels/:id/edit",
            show="/console/channels/:id",
            aliases=(
                RouteAlias(
                    path="/console/channels/:id/runs/:jobId",
                    action="show",
                ),
            ),
        ),
        actions=ModuleActions(
            list="channel:read",
            create="channel:write",
            edit="channel:write",
            delete="channel:write",
            show="channel:read",
        ),
    ),
    ModuleIdentity(
        id="channel-monitoring",
        label_key="channelMonitoring.title",
        icon="activity",
        routes=ModuleRoutes(
            list="/console/monitoring/channels",
            show="/console/monitoring/channels/:id",
        ),
        actions=ModuleActions(
            list="channel:read",
            show="channel:read",
        ),
    ),
    ModuleIdentity(
        id="channel-variables",
        label_key="channelVariables.title",
        icon="variable",
        routes=ModuleRoutes(list="/console/channels/variables"),
        actions=ModuleActions(
            list="channel:read",
            delete="channel:write",
        ),
    ),
    ModuleIdentity(
        id="jobs",
        label_key="jobs.title",
        icon="list-check",
        routes=ModuleRoutes(list="/console/jobs"),
        actions=ModuleActions(list="jobs:run"),
    ),
    ModuleIdentity(
        id="schedules",
        label_key="schedules.title",
        icon="clock",
        routes=ModuleRoutes(
            list="/console/schedules",
            edit="/console/schedules",
            show="/console/sources/:id/schedules",
        ),
        actions=ModuleActions(
            list="jobs:run",
            edit="jobs:run",
            delete="jobs:run",
            show="jobs:run",
        ),
    ),
    ModuleIdentity(
        id="host",
        label_key="host.title",
        icon="chart-bar",
        routes=ModuleRoutes(list="/console/host"),
        actions=ModuleActions(list="host:read"),
    ),
    ModuleIdentity(
        id="services",
        label_key="services.title",
        icon="activity",
        routes=ModuleRoutes(
            list="/console/services",
            show="/console/services/metadata",
        ),
        actions=ModuleActions(
            list="host:read",
            show=("metadata:read", "host:read"),
        ),
    ),
    ModuleIdentity(
        id="settings",
        label_key="settings.title",
        icon="settings",
        routes=ModuleRoutes(
            list="/console/settings",
            aliases=(RouteAlias(path="/console/settings/notification-channel", action="list"),),
        ),
        actions=ModuleActions(
            list="settings:read",
            edit="settings:write",
        ),
    ),
    ModuleIdentity(
        id="branding",
        label_key="branding.title",
        icon="palette",
        routes=ModuleRoutes(list="/console/branding"),
        actions=ModuleActions(
            list="branding:read",
            edit="branding:write",
        ),
    ),
    ModuleIdentity(
        id="webhooks",
        label_key="webhooks.title",
        icon="webhook",
        routes=ModuleRoutes(
            list="/console/webhooks",
            create="/console/webhooks/new",
            show="/console/webhooks/:id",
            edit="/console/webhooks/:id/edit",
        ),
        actions=ModuleActions(
            list="webhook:read",
            create="webhook:write",
            show="webhook:read",
            edit="webhook:write",
            delete="webhook:write",
        ),
    ),
    ModuleIdentity(
        id="email-accounts",
        label_key="emailAccounts.title",
        icon="mail",
        routes=ModuleRoutes(
            list="/console/email-accounts",
            create="/console/email-accounts/new",
            show="/console/email-accounts/:id",
            edit="/console/email-accounts/:id/edit",
        ),
        actions=ModuleActions(
            list="email_account:read",
            create="email_account:write",
            show="email_account:read",
            edit="email_account:write",
            delete="email_account:write",
        ),
    ),
    ModuleIdentity(
        id="http-accounts",
        label_key="httpAccounts.title",
        icon="world",
        routes=ModuleRoutes(
            list="/console/http-accounts",
            create="/console/http-accounts/new",
            show="/console/http-accounts/:id",
            edit="/console/http-accounts/:id/edit",
        ),
        actions=ModuleActions(
            list="http_account:read",
            create="http_account:write",
            show="http_account:read",
            edit="http_account:write",
            delete="http_account:write",
        ),
    ),
    ModuleIdentity(
        id="inbound-credentials",
        label_key="inboundCredentials.title",
        icon="lock",
        routes=ModuleRoutes(
            list="/console/inbound-credentials",
            create="/console/inbound-credentials/new",
            show="/console/inbound-credentials/:id",
            edit="/console/inbound-credentials/:id/edit",
        ),
        actions=ModuleActions(
            list="inbound_credential:read",
            create="inbound_credential:write",
            show="inbound_credential:read",
            edit="inbound_credential:write",
            delete="inbound_credential:write",
        ),
    ),
    ModuleIdentity(
        id="model-services",
        label_key="modelServices.title",
        icon="brain",
        routes=ModuleRoutes(
            list="/console/model-services",
            create="/console/model-services",
            edit="/console/model-services",
        ),
        actions=ModuleActions(
            list="model_services:read",
            create="model_services:write",
            edit="model_services:write",
            delete="model_services:write",
        ),
    ),
    ModuleIdentity(
        id="mcp",
        label_key="mcp.title",
        icon="plug",
        routes=ModuleRoutes(
            list="/console/mcp",
            show="/console/mcp/metadata",
            aliases=(RouteAlias(path="/console/mcp/entity", action="show"),),
        ),
        actions=ModuleActions(
            list="console:access",
            show="console:access",
        ),
    ),
    ModuleIdentity(
        id="account",
        label_key="account.title",
        icon="user-circle",
        routes=ModuleRoutes(
            list=None,
            show="/console/account",
        ),
        actions=ModuleActions(
            list="console:access",
            show="console:access",
        ),
    ),
)
