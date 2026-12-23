"""Enforce backend layout published-API and dependency whitelist.

See docs/backend-layout.md §7–§8.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]

# Package roots under backend/ (not tests, not alembic scripts as packages).
PACKAGE_DIRS = {
    "core": BACKEND_ROOT / "core",
    "admin": BACKEND_ROOT / "admin",
    "jobs": BACKEND_ROOT / "jobs",
    "metadata": BACKEND_ROOT / "metadata",
    "entity": BACKEND_ROOT / "entity",
    "channel": BACKEND_ROOT / "channel",
    "domains": BACKEND_ROOT / "domains",
    "tags": BACKEND_ROOT / "tags",
    "worker": BACKEND_ROOT / "worker",
}

# docs/backend-layout.md §3 published modules (prefix match after backend.).
PUBLISHED: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "admin.deps",
            "admin.principal",
            "admin.mcp_gate",
            "admin.lifecycle",
            "admin.oauth.router",
            "admin.scim.router",
            "admin.permissions",
            "admin.user_permissions",
            "admin.errors",
            "admin.audit",
            "admin.roles",
            "admin.security",
            "admin.user_store",
            "admin.role_store",
            "admin.session_store",
            "admin.token_store",
            "admin.audit_store",
            "admin.system_parameters",
            "admin.parameters",
            "admin.federation",
            "admin.model_services",
            "admin.subjects",
            "admin.host",
            "admin.dashboard",
            "admin.service_health",
            "admin.notifications.service",
            "admin.routers",
        }
    ),
    "jobs": frozenset(
        {
            "jobs.api",
            "jobs.admission",
            "jobs.parameters",
            "jobs.store",
            "jobs.supervise",
            "jobs.errors",
            "jobs.schemas",
            "jobs.routers",
        }
    ),
    "metadata": frozenset(
        {
            "metadata.errors",
            "metadata.source_access",
            "metadata.mirrors.service",
            "metadata.mirrors.history",
            "metadata.source_jobs",
            "metadata.catalog_embed_jobs",
            "metadata.source_schedules",
            "metadata.type_mappings.seeds",
            "metadata.parameters",
            "metadata.source_statements",
            "metadata.source_writes",
            "metadata.query.service",
            "metadata.mcp_catalog",
            "metadata.mcp_server",
            "metadata.mcp_http",
            "metadata.service_health",
            "metadata.collection_health",
            "metadata.tasks",
            "metadata.routers",
        }
    ),
    "entity": frozenset(
        {
            "entity.errors",
            "entity.embed_jobs",
            "entity.tasks",
            "entity.parameters",
            "entity.dictionaries.active_codes",
            "entity.heads",
            "entity.rows",
            "entity.changes",
            "entity.history.service",
            "entity.publish_confirmation",
            "entity.subject_displays",
            "entity.channel_links",
            "entity.statements",
            "entity.datasets",
            "entity.liveness",
            "entity.monitoring",
            "entity.routers",
        }
    ),
    "channel": frozenset(
        {
            "channel.errors",
            "channel.routers",
            "channel.tasks",
            "channel.parameters",
            "channel.write_targets",
            "channel.subject_displays",
            "channel.monitoring",
            "channel.entity_refs",
            "channel.schedules",
            "channel.schedule_projection",
        }
    ),
    "domains": frozenset({"domains.api", "domains.routers"}),
    "tags": frozenset({"tags.api"}),
    "worker": frozenset(
        {
            "worker.parameters",
            "worker.api",
            "worker.due",
            "worker.errors",
            "worker.schemas",
            "worker.routers",
            "worker.schedules",
            "worker.app",
            "worker.tasks",
            "worker.duties",
        }
    ),
}

# Temporary allowlist: (importer_module_prefix, imported_module_prefix).
# Keep empty unless a short-lived migration shim is unavoidable.
TEMPORARY_ALLOWLIST: frozenset[tuple[str, str]] = frozenset()


def _iter_py_files(root: Path) -> list[Path]:
    return sorted(
        p
        for p in root.rglob("*.py")
        if "__pycache__" not in p.parts
        and "alembic" not in p.parts
        and ".venv" not in p.parts
        and "venv" not in p.parts
    )


def _module_name(path: Path) -> str:
    rel = path.relative_to(BACKEND_ROOT)
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imported_backend_modules(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "backend" or node.module.startswith("backend."):
                found.add(node.module.removeprefix("backend.").rstrip("."))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "backend" or alias.name.startswith("backend."):
                    found.add(alias.name.removeprefix("backend.").rstrip("."))
    return found


def _owner_package(module: str) -> str | None:
    top = module.split(".", 1)[0]
    if top in PACKAGE_DIRS:
        return top
    return None


def _is_published_import(target_pkg: str, imported: str) -> bool:
    published = PUBLISHED.get(target_pkg, frozenset())
    for prefix in published:
        if imported == prefix or imported.startswith(prefix + "."):
            return True
    return False


def _allowlisted(importer: str, imported: str) -> bool:
    for imp_pref, tgt_pref in TEMPORARY_ALLOWLIST:
        if importer.startswith(imp_pref) and imported.startswith(tgt_pref):
            return True
    return False


@pytest.mark.parametrize("path", _iter_py_files(BACKEND_ROOT), ids=_module_name)
def test_layout_imports(path: Path) -> None:
    if path.is_relative_to(BACKEND_ROOT / "tests"):
        pytest.skip("tests may import anything")
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    importer = _module_name(path)
    importer_pkg = _owner_package(importer)

    for imported in _imported_backend_modules(tree):
        if imported == "worker.app" or imported.startswith("worker.app."):
            if importer_pkg in {
                "admin",
                "jobs",
                "metadata",
                "entity",
                "channel",
                "domains",
                "tags",
                "core",
            } or importer.startswith("routers."):
                if not _allowlisted(importer, imported):
                    raise AssertionError(
                        f"{importer} must not import worker.app "
                        f"(use jobs.api / shared_task); imported {imported}"
                    )

        target_pkg = _owner_package(imported)
        if target_pkg is None or importer_pkg is None:
            continue
        # docs/backend-layout.md §3: entity/data crosses access orchestration, never the store.
        if (
            importer == "entity.data" or importer.startswith("entity.data.")
        ) and (
            imported == "entity.access.store"
            or imported.startswith("entity.access.store.")
        ):
            raise AssertionError(
                f"{importer} must not import {imported} "
                "(entity/data crosses only access orchestration modules)"
            )
        if imported == "admin.model_services.ports" or imported.startswith(
            "admin.model_services.ports."
        ):
            allowed = (
                importer == "admin.model_services"
                or importer.startswith("admin.model_services.")
                or importer == "metadata.routers.schedules"
            )
            if not allowed and not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(API composition ports are restricted to admin.model_services, main, and metadata.routers.schedules)"
                )
        if target_pkg == importer_pkg:
            continue

        # docs/backend-layout.md §8: admin may import core and own modules only.
        if importer_pkg == "admin" and target_pkg in {
            "jobs",
            "metadata",
            "entity",
            "worker",
            "channel",
            "domains",
            "tags",
        }:
            if not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(admin may import core and own modules only)"
                )

        # docs/backend-layout.md §8: only MCP process entries assemble.
        if importer_pkg == "metadata" and (
            imported == "worker.parameters" or imported.startswith("worker.parameters.")
        ):
            if importer not in {"metadata.mcp_http", "metadata.mcp_server"}:
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(only MCP process entries assemble System Parameters)"
                )

        if importer_pkg == "entity" and (
            imported == "worker.parameters" or imported.startswith("worker.parameters.")
        ):
            if importer not in {"entity.mcp.http"}:
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(only the Entity MCP process entry assembles System Parameters)"
                )

        if importer_pkg == "metadata" and target_pkg == "entity":
            if not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(metadata may not import entity)"
                )

        # docs/backend-layout.md §8 from-column: jobs may not import worker.
        # The supervised Job child is a process entry: it assembles parameters
        # and binds the Entity channel-link port there.
        if importer_pkg == "jobs" and target_pkg not in {"core", "admin"}:
            if importer == "jobs.job_child" and (
                imported == "worker.parameters"
                or imported.startswith("worker.parameters.")
                or imported == "worker.channel_links"
                or imported.startswith("worker.channel_links.")
            ):
                continue
            if not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(jobs may import core and published admin only)"
                )

        # core must not import business packages (upgrade → published admin/worker/metadata seeds).
        if importer_pkg == "core":
            if target_pkg in {
                "admin",
                "jobs",
                "metadata",
                "entity",
                "worker",
                "channel",
                "domains",
                "tags",
            }:
                if importer == "core.upgrade" and target_pkg in {
                    "admin",
                    "worker",
                    "metadata",
                }:
                    if target_pkg == "worker":
                        if imported == "worker.api" or imported.startswith(
                            "worker.api."
                        ):
                            continue
                        if imported == "worker.parameters" or imported.startswith(
                            "worker.parameters."
                        ):
                            continue
                    elif target_pkg == "metadata":
                        if _is_published_import("metadata", imported):
                            continue
                    elif _is_published_import("admin", imported):
                        continue
                if _allowlisted(importer, imported):
                    continue
                raise AssertionError(
                    f"core module {importer} must not import {imported}"
                )
            continue

        if importer_pkg == "entity" and target_pkg == "metadata":
            raise AssertionError(
                f"{importer} must not import {imported}; Attribute Type does not use Normalized Type"
            )

        if importer_pkg in {"entity", "metadata"} and target_pkg == "channel":
            raise AssertionError(
                f"{importer} must not import {imported} "
                "(metadata and entity must not import channel)"
            )

        if importer_pkg == "domains":
            if target_pkg == "core":
                continue
            if target_pkg == "admin" and _is_published_import("admin", imported):
                continue
            if not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(domains may import core and published admin only)"
                )

        # domains.api is the published leaf for Entity and Channel.
        if target_pkg == "domains":
            allowed = importer_pkg in {"entity", "channel"} and (
                imported == "domains.api" or imported.startswith("domains.api.")
            )
            if not allowed and not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(only entity and channel may import domains.api)"
                )
            continue

        if importer_pkg == "tags":
            if target_pkg == "core":
                continue
            if target_pkg == "admin" and _is_published_import("admin", imported):
                continue
            if not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(tags may import core and published admin only)"
                )

        # tags.api is the only published leaf, and only Entity and Channel may import it.
        if target_pkg == "tags":
            allowed = importer_pkg in {"entity", "channel"} and _is_published_import(
                "tags", imported
            )
            if not allowed and not _allowlisted(importer, imported):
                raise AssertionError(
                    f"{importer} must not import {imported} "
                    "(only entity and channel may import tags.api)"
                )
            continue

        # Notification runtime adapters are assembly-only, not product facades.
        if importer == "worker.tasks" and imported in {
            "admin.notifications.configuration", "admin.notifications.delivery",
        }:
            continue

        # Cross-package into another tiered package: published only.
        if target_pkg in PUBLISHED:
            if _is_published_import(target_pkg, imported):
                continue
            if _allowlisted(importer, imported):
                continue
            raise AssertionError(
                f"{importer} imports unpublished {imported} "
                f"(published prefixes for {target_pkg}: "
                f"{sorted(PUBLISHED[target_pkg])})"
            )


def test_no_top_level_repositories_package() -> None:
    assert not (BACKEND_ROOT / "repositories").exists()


def test_runtime_entries_import_in_a_fresh_process() -> None:
    """Worker, API, history, and access policy load with no import cycle.

    A fresh interpreter is required. Importing access enforcement first used
    to finish the cycle before these entries ran, so an in-process import
    would not catch it.
    """
    orders = (
        ("backend.worker.app",),
        ("backend.main",),
        ("backend.entity.history.service",),
        ("backend.entity.access.service",),
        ("backend.entity.history.service", "backend.entity.access.service"),
        ("backend.entity.access.service", "backend.entity.access.enforce"),
    )
    root = str(BACKEND_ROOT.parent)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (root, env.get("PYTHONPATH", "")) if part
    )
    script = "import importlib, sys\nfor name in sys.argv[1:]:\n    importlib.import_module(name)\n"
    for order in orders:
        completed = subprocess.run(
            [sys.executable, "-c", script, *order],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert completed.returncode == 0, (
            f"{' then '.join(order)} failed:\n{completed.stdout}\n{completed.stderr}"
        )
