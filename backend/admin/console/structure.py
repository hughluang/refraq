from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass

from backend.admin.console.catalog import CONSOLE_MODULE_CATALOG, ModuleIdentity


@dataclass(frozen=True, slots=True)
class Workspace:
    id: str
    icon: str
    module_ids: tuple[str, ...]

    @property
    def label_key(self) -> str:
        return f"layout.workspace.{self.id}"


@dataclass(frozen=True, slots=True)
class Section:
    id: str
    workspaces: tuple[Workspace, ...]

    @property
    def label_key(self) -> str | None:
        return None if self.id == "home" else f"layout.section.{self.id}"


@dataclass(frozen=True, slots=True)
class ConsoleStructure:
    sections: tuple[Section, ...]
    utilities: tuple[str, ...]
    identity_only: tuple[str, ...]


CONSOLE_STRUCTURE = ConsoleStructure(
    sections=(
        Section("home", (Workspace("workbench", "layout-dashboard", ("dashboard",)),)),
        Section(
            "data-products",
            (
                Workspace(
                    "data-access", "database", ("sources", "catalog", "mirrors", "type-mappings")
                ),
                Workspace("business-entities", "box", ("entities", "dictionaries")),
                Workspace("data-channels", "route", ("channels", "channel-variables")),
            ),
        ),
        Section(
            "governance-operations",
            (
                Workspace("governance", "shield-lock", ("domains", "tags")),
                Workspace(
                    "operations",
                    "activity",
                    ("entity-monitoring", "channel-monitoring", "schedules", "jobs"),
                ),
            ),
        ),
        Section(
            "platform",
            (
                Workspace(
                    "integrations",
                    "plug",
                    (
                        "http-accounts",
                        "webhooks",
                        "email-accounts",
                        "inbound-credentials",
                        "model-services",
                    ),
                ),
                Workspace(
                    "identity",
                    "users",
                    (
                        "users",
                        "user-groups",
                        "roles",
                        "subject-attributes",
                        "identity-providers",
                        "oauth-clients",
                    ),
                ),
                Workspace("platform", "settings", ("settings", "branding", "host", "services")),
            ),
        ),
    ),
    utilities=("mcp",),
    identity_only=("account", "tokens"),
)


def _validate_id(kind: str, identifier: str, seen: Collection[str]) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", identifier):
        raise ValueError(f"Invalid {kind} id: {identifier!r}")
    if identifier in seen:
        raise ValueError(f"Duplicate {kind} id: {identifier}")


def validate_structure(catalog: tuple[ModuleIdentity, ...], structure: ConsoleStructure) -> None:
    modules: dict[str, ModuleIdentity] = {}
    for module in catalog:
        _validate_id("Console module", module.id, modules)
        modules[module.id] = module

    placed: set[str] = set()

    def place(module_id: str, *, identity_only: bool = False) -> None:
        if module_id not in modules:
            raise ValueError(f"Unknown Console module: {module_id}")
        if module_id in placed:
            raise ValueError(f"Duplicate Console module placement: {module_id}")
        route = modules[module_id].routes.list
        if identity_only and route is not None:
            raise ValueError(f"Identity-only module has a list route: {module_id}")
        if not identity_only and not route:
            raise ValueError(f"Navigation module has no list route: {module_id}")
        placed.add(module_id)

    section_ids: set[str] = set()
    workspace_ids: set[str] = set()
    for section in structure.sections:
        _validate_id("section", section.id, section_ids)
        section_ids.add(section.id)
        if not section.workspaces:
            raise ValueError(f"Empty section: {section.id}")
        for workspace in section.workspaces:
            _validate_id("workspace", workspace.id, workspace_ids)
            workspace_ids.add(workspace.id)
            if not workspace.module_ids:
                raise ValueError(f"Empty workspace: {workspace.id}")
            if not workspace.icon.strip():
                raise ValueError(f"Missing workspace icon: {workspace.id}")
            for module_id in workspace.module_ids:
                place(module_id)
    for module_id in structure.utilities:
        place(module_id)
    for module_id in structure.identity_only:
        place(module_id, identity_only=True)
    if missing := modules.keys() - placed:
        raise ValueError(f"Unplaced Console modules: {sorted(missing)}")


validate_structure(CONSOLE_MODULE_CATALOG, CONSOLE_STRUCTURE)
