from __future__ import annotations

from dataclasses import dataclass

from backend.admin.console.catalog import CONSOLE_MODULE_CATALOG
from backend.admin.console.structure import CONSOLE_STRUCTURE
from backend.admin.permissions import requirement_satisfied


@dataclass(frozen=True, slots=True)
class NavigationModule:
    id: str
    label_key: str
    route: str


@dataclass(frozen=True, slots=True)
class NavigationWorkspace:
    id: str
    label_key: str
    icon: str
    route: str
    modules: tuple[NavigationModule, ...]


@dataclass(frozen=True, slots=True)
class NavigationSection:
    id: str
    label_key: str | None
    workspaces: tuple[NavigationWorkspace, ...]


@dataclass(frozen=True, slots=True)
class Navigation:
    sections: tuple[NavigationSection, ...]
    utilities: tuple[NavigationModule, ...]


def build_navigation(permissions: list[str] | tuple[str, ...]) -> Navigation:
    visible = {
        module.id: NavigationModule(module.id, module.label_key, module.routes.list)
        for module in CONSOLE_MODULE_CATALOG
        if module.routes.list is not None
        and requirement_satisfied(permissions, module.actions.list)
    }

    def visible_modules(module_ids: tuple[str, ...]) -> tuple[NavigationModule, ...]:
        return tuple(visible[module_id] for module_id in module_ids if module_id in visible)

    sections: list[NavigationSection] = []
    for section in CONSOLE_STRUCTURE.sections:
        workspaces: list[NavigationWorkspace] = []
        for workspace in section.workspaces:
            modules = visible_modules(workspace.module_ids)
            if modules:
                workspaces.append(
                    NavigationWorkspace(
                        id=workspace.id,
                        label_key=workspace.label_key,
                        icon=workspace.icon,
                        route=modules[0].route,
                        modules=modules,
                    )
                )
        if workspaces:
            sections.append(NavigationSection(section.id, section.label_key, tuple(workspaces)))
    return Navigation(tuple(sections), visible_modules(CONSOLE_STRUCTURE.utilities))
