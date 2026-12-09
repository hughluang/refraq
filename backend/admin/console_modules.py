"""Code-seeded Console Module catalog for Management Console navigation and UX identity."""

from __future__ import annotations

from dataclasses import dataclass

from backend.admin.permissions import Permission, requirement_satisfied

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
class ConsoleModuleSeed:
    id: str
    group_id: str
    group_label_key: str
    label_key: str
    routes: ModuleRoutes
    actions: ModuleActions
    group_order: int
    module_order: int
    icon: str | None = None


CONSOLE_MODULE_CATALOG: tuple[ConsoleModuleSeed, ...] = (
    ConsoleModuleSeed(
        id="mirrors",
        group_id="operations",
        group_label_key="layout.navGroup.operations",
        label_key="mirrors.title",
        icon="database",
        routes=ModuleRoutes(list="/console/mirrors", show="/console/mirrors/:id",
                            aliases=(RouteAlias(path="/console/mirrors/diagnostics", action="list"),
                                     RouteAlias(path="/console/mirrors/inventory", action="list"),
                                     RouteAlias(path="/console/mirrors/setup", action="list"))),
        actions=ModuleActions(list="mirror:read", show="mirror:read", edit="mirror:write", delete="mirror:write"),
        group_order=27,
        module_order=40,
    ),
    ConsoleModuleSeed(
        id="dashboard",
        group_id="workbench",
        group_label_key="layout.navGroup.workbench",
        label_key="layout.nav.home",
        icon="layout-dashboard",
        routes=ModuleRoutes(list="/console"),
        actions=ModuleActions(list="dashboard:read"),
        group_order=10,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="users",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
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
        group_order=20,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="user-groups",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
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
        group_order=20,
        module_order=11,
    ),
    ConsoleModuleSeed(
        id="subject-attributes",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
        label_key="subjectAttributes.title",
        icon="id-badge",
        routes=ModuleRoutes(list="/console/subject-attributes"),
        actions=ModuleActions(
            list="users:read",
            create="users:write",
            edit="users:write",
            delete="users:write",
        ),
        group_order=20,
        module_order=12,
    ),
    ConsoleModuleSeed(
        id="identity-providers",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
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
        group_order=20,
        module_order=15,
    ),
    ConsoleModuleSeed(
        id="oauth-clients",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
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
        group_order=20,
        module_order=16,
    ),
    ConsoleModuleSeed(
        id="roles",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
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
        group_order=20,
        module_order=20,
    ),
    ConsoleModuleSeed(
        id="tokens",
        group_id="admin",
        group_label_key="layout.navGroup.admin",
        label_key="tokens.title",
        icon="key",
        routes=ModuleRoutes(list=None),
        actions=ModuleActions(
            list="tokens:read",
            create="tokens:write",
            edit="tokens:write",
            delete="tokens:write",
        ),
        group_order=20,
        module_order=30,
    ),
    ConsoleModuleSeed(
        id="sources",
        group_id="metadata",
        group_label_key="layout.navGroup.metadata",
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
        group_order=25,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="catalog",
        group_id="metadata",
        group_label_key="layout.navGroup.metadata",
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
        group_order=25,
        module_order=20,
    ),
    ConsoleModuleSeed(
        id="type-mappings",
        group_id="metadata",
        group_label_key="layout.navGroup.metadata",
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
        group_order=25,
        module_order=27,
    ),
    ConsoleModuleSeed(
        id="domains",
        group_id="domain",
        group_label_key="layout.navGroup.domain",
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
        group_order=26,
        module_order=5,
    ),
    ConsoleModuleSeed(
        id="entities",
        group_id="entity",
        group_label_key="layout.navGroup.entity",
        label_key="entities.title",
        icon="box",
        routes=ModuleRoutes(
            list="/console/entities",
            create="/console/entities/new",
            edit="/console/entities/:id/edit",
            show="/console/entities/:id",
        ),
        actions=ModuleActions(
            list=("entity:read", "entity:data_read", "entity:access_manage"),
            create="entity:write",
            edit="entity:write",
            delete="entity:write",
            show=("entity:read", "entity:data_read", "entity:access_manage"),
        ),
        group_order=26,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="dictionaries",
        group_id="entity",
        group_label_key="layout.navGroup.entity",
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
        group_order=26,
        module_order=20,
    ),
    ConsoleModuleSeed(
        id="entity-monitoring",
        group_id="entity",
        group_label_key="layout.navGroup.entity",
        label_key="entityMonitoring.title",
        icon="activity",
        routes=ModuleRoutes(
            list="/console/entity-monitoring",
            show="/console/entity-monitoring/:id",
        ),
        actions=ModuleActions(
            list=("entity:read", "entity:access_manage", "entity:data_read"),
            show=("entity:read", "entity:access_manage", "entity:data_read"),
        ),
        group_order=26,
        module_order=22,
    ),
    ConsoleModuleSeed(
        id="tags",
        group_id="tags",
        group_label_key="layout.navGroup.tags",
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
        group_order=26,
        module_order=25,
    ),
    ConsoleModuleSeed(
        id="channels",
        group_id="channel",
        group_label_key="layout.navGroup.channel",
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
        group_order=26,
        module_order=30,
    ),
    ConsoleModuleSeed(
        id="channel-monitoring",
        group_id="channel",
        group_label_key="layout.navGroup.channel",
        label_key="channelMonitoring.title",
        icon="activity",
        routes=ModuleRoutes(
            list="/console/channel-monitoring",
            show="/console/channel-monitoring/:id",
        ),
        actions=ModuleActions(
            list="channel:read",
            show="channel:read",
        ),
        group_order=26,
        module_order=35,
    ),
    ConsoleModuleSeed(
        id="channel-variables",
        group_id="channel",
        group_label_key="layout.navGroup.channel",
        label_key="channelVariables.title",
        icon="variable",
        routes=ModuleRoutes(list="/console/channel-variables"),
        actions=ModuleActions(
            list="channel:read",
            delete="channel:write",
        ),
        group_order=26,
        module_order=40,
    ),
    ConsoleModuleSeed(
        id="jobs",
        group_id="operations",
        group_label_key="layout.navGroup.operations",
        label_key="jobs.title",
        icon="list-check",
        routes=ModuleRoutes(list="/console/jobs"),
        actions=ModuleActions(list="jobs:run"),
        group_order=27,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="schedules",
        group_id="operations",
        group_label_key="layout.navGroup.operations",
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
        group_order=27,
        module_order=20,
    ),
    ConsoleModuleSeed(
        id="host",
        group_id="operations",
        group_label_key="layout.navGroup.operations",
        label_key="host.title",
        icon="chart-bar",
        routes=ModuleRoutes(list="/console/host"),
        actions=ModuleActions(list="host:read"),
        group_order=27,
        module_order=30,
    ),
    ConsoleModuleSeed(
        id="services",
        group_id="operations",
        group_label_key="layout.navGroup.operations",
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
        group_order=27,
        module_order=35,
    ),
    ConsoleModuleSeed(
        id="settings",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=10,
    ),
    ConsoleModuleSeed(
        id="branding",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
        label_key="branding.title",
        icon="palette",
        routes=ModuleRoutes(list="/console/branding"),
        actions=ModuleActions(
            list="branding:read",
            edit="branding:write",
        ),
        group_order=30,
        module_order=20,
    ),
    ConsoleModuleSeed(
        id="webhooks",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=25,
    ),
    ConsoleModuleSeed(
        id="email-accounts",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=26,
    ),
    ConsoleModuleSeed(
        id="http-accounts",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=27,
    ),
    ConsoleModuleSeed(
        id="inbound-credentials",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=28,
    ),
    ConsoleModuleSeed(
        id="model-services",
        group_id="settings",
        group_label_key="layout.navGroup.settings",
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
        group_order=30,
        module_order=30,
    ),
    ConsoleModuleSeed(
        id="mcp",
        group_id="workbench",
        group_label_key="layout.navGroup.workbench",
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
        group_order=10,
        module_order=15,
    ),
    ConsoleModuleSeed(
        id="account",
        group_id="workbench",
        group_label_key="layout.navGroup.workbench",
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
        group_order=10,
        module_order=20,
    ),
)


@dataclass(frozen=True, slots=True)
class NavigationModule:
    id: str
    label_key: str
    route: str


@dataclass(frozen=True, slots=True)
class NavigationGroup:
    id: str
    label_key: str
    modules: tuple[NavigationModule, ...]


@dataclass(frozen=True, slots=True)
class ModuleIdentity:
    id: str
    label_key: str
    routes: ModuleRoutes
    actions: ModuleActions
    icon: str | None = None


def build_navigation(permissions: list[str] | tuple[str, ...]) -> list[NavigationGroup]:
    """Return grouped modules the caller may see (permission-filtered).

    A group is one id. Its place is the earliest ``(group_order, module_order)``
    among its visible modules, so a later sibling cannot split the group or
    repeat its id when another group shares the same ``group_order``.
    """
    visible = [
        module
        for module in CONSOLE_MODULE_CATALOG
        if module.routes.list is not None
        and requirement_satisfied(permissions, module.actions.list)
    ]
    buckets: dict[str, list[ConsoleModuleSeed]] = {}
    for module in visible:
        buckets.setdefault(module.group_id, []).append(module)

    def group_sort_key(group_id: str) -> tuple[int, int, str]:
        modules = buckets[group_id]
        return (
            min(module.group_order for module in modules),
            min(module.module_order for module in modules),
            group_id,
        )

    groups: list[NavigationGroup] = []
    for group_id in sorted(buckets, key=group_sort_key):
        modules = sorted(
            buckets[group_id],
            key=lambda module: (module.module_order, module.id),
        )
        nav_modules: list[NavigationModule] = []
        for module in modules:
            route = module.routes.list
            if route is None:
                continue
            nav_modules.append(
                NavigationModule(
                    id=module.id,
                    label_key=module.label_key,
                    route=route,
                )
            )
        groups.append(
            NavigationGroup(
                id=group_id,
                label_key=modules[0].group_label_key,
                modules=tuple(nav_modules),
            )
        )
    return groups


def build_module_identities() -> list[ModuleIdentity]:
    """Return the full Foundation module identity catalog (unfiltered, no groups)."""
    return [
        ModuleIdentity(
            id=module.id,
            label_key=module.label_key,
            routes=module.routes,
            actions=module.actions,
            icon=module.icon,
        )
        for module in CONSOLE_MODULE_CATALOG
    ]
