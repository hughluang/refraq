from dataclasses import replace

import pytest

from backend.admin.console import CONSOLE_MODULE_CATALOG
from backend.admin.console.structure import (
    CONSOLE_STRUCTURE,
    Section,
    Workspace,
    validate_structure,
)


def test_structure_covers_each_module_once_with_a_unique_catalog_id() -> None:
    validate_structure(CONSOLE_MODULE_CATALOG, CONSOLE_STRUCTURE)
    with pytest.raises(ValueError, match="Duplicate Console module id"):
        validate_structure(CONSOLE_MODULE_CATALOG + CONSOLE_MODULE_CATALOG[:1], CONSOLE_STRUCTURE)


@pytest.mark.parametrize(
    ("utilities", "identity_only", "error"),
    [
        (("unknown",), ("account", "tokens"), "Unknown Console module: unknown"),
        (("dashboard",), ("account", "tokens"), "Duplicate Console module placement: dashboard"),
        (("mcp", "mcp"), ("account", "tokens"), "Duplicate Console module placement: mcp"),
        (("mcp",), ("account", "account"), "Duplicate Console module placement: account"),
        (("mcp", "account"), ("tokens",), "Navigation module has no list route: account"),
        ((), ("account", "tokens", "mcp"), "Identity-only module has a list route: mcp"),
        ((), ("account", "tokens"), "Unplaced Console modules.*mcp"),
        (("mcp",), ("account",), "Unplaced Console modules.*tokens"),
    ],
)
def test_invalid_module_placements(
    utilities: tuple[str, ...], identity_only: tuple[str, ...], error: str
) -> None:
    structure = replace(CONSOLE_STRUCTURE, utilities=utilities, identity_only=identity_only)
    with pytest.raises(ValueError, match=error):
        validate_structure(CONSOLE_MODULE_CATALOG, structure)


@pytest.mark.parametrize(
    ("section", "error"),
    [
        (CONSOLE_STRUCTURE.sections[0], "Duplicate section id: home"),
        (Section("not_kebab", ()), "Invalid section id"),
        (Section("extra", ()), "Empty section: extra"),
        (
            Section("extra", (Workspace("workbench", "box", ("sources",)),)),
            "Duplicate workspace id: workbench",
        ),
        (Section("extra", (Workspace("notKebab", "box", ("sources",)),)), "Invalid workspace id"),
        (Section("extra", (Workspace("other", "box", ()),)), "Empty workspace: other"),
        (
            Section("extra", (Workspace("other", "", ("sources",)),)),
            "Missing workspace icon: other",
        ),
        (
            Section("extra", (Workspace("other", "box", ("tokens",)),)),
            "Navigation module has no list route: tokens",
        ),
        (
            Section("extra", (Workspace("other", "box", ("sources",)),)),
            "Duplicate Console module placement: sources",
        ),
    ],
)
def test_invalid_navigation_tree(section: Section, error: str) -> None:
    structure = replace(CONSOLE_STRUCTURE, sections=(*CONSOLE_STRUCTURE.sections, section))
    with pytest.raises(ValueError, match=error):
        validate_structure(CONSOLE_MODULE_CATALOG, structure)
