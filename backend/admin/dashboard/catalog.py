"""14-window catalog, RBAC filtering, and default layout synthesis."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

DashboardCategory = Literal["health", "signals", "business", "operations"]

MAX_DASHBOARD_ITEMS = 24
GRID_COLUMNS = 12


@dataclass(frozen=True, slots=True)
class WindowSpec:
    kind: str
    category: DashboardCategory
    title_key: str
    description_key: str
    any_permissions: tuple[str, ...]
    allow_multiple: bool
    default_w: int
    default_h: int
    min_w: int
    min_h: int
    max_w: int
    max_h: int


WINDOW_CATALOG: tuple[WindowSpec, ...] = (
    WindowSpec(
        kind="entity_serving_health",
        category="health",
        title_key="dashboard.widgets.entity_serving_health.title",
        description_key="dashboard.widgets.entity_serving_health.desc",
        any_permissions=(
            "entity:read",
            "entity:access_manage",
            "entity:access_manage_assigned",
            "entity:data_read",
        ),
        allow_multiple=False,
        default_w=6,
        default_h=3,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="metadata_mcp_health",
        category="health",
        title_key="dashboard.widgets.metadata_mcp_health.title",
        description_key="dashboard.widgets.metadata_mcp_health.desc",
        any_permissions=("metadata:read", "host:read"),
        allow_multiple=False,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="source_collection_health",
        category="health",
        title_key="dashboard.widgets.source_collection_health.title",
        description_key="dashboard.widgets.source_collection_health.desc",
        any_permissions=("sources:read", "sources:access_manage", "metadata:read"),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="attention_signals",
        category="signals",
        title_key="dashboard.widgets.attention_signals.title",
        description_key="dashboard.widgets.attention_signals.desc",
        any_permissions=("dashboard:read",),
        allow_multiple=False,
        default_w=6,
        default_h=3,
        min_w=4,
        min_h=2,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="recent_records",
        category="signals",
        title_key="dashboard.widgets.recent_records.title",
        description_key="dashboard.widgets.recent_records.desc",
        any_permissions=("dashboard:read",),
        allow_multiple=False,
        default_w=6,
        default_h=3,
        min_w=3,
        min_h=2,
        max_w=12,
        max_h=5,
    ),
    WindowSpec(
        kind="biz_entity_data",
        category="business",
        title_key="dashboard.widgets.biz_entity_data.title",
        description_key="dashboard.widgets.biz_entity_data.desc",
        any_permissions=("entity:data_read",),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=3,
        min_h=2,
        max_w=12,
        max_h=8,
    ),
    WindowSpec(
        kind="biz_entity_changes",
        category="business",
        title_key="dashboard.widgets.biz_entity_changes.title",
        description_key="dashboard.widgets.biz_entity_changes.desc",
        any_permissions=("entity:data_read",),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="biz_channels_overview",
        category="business",
        title_key="dashboard.widgets.biz_channels_overview.title",
        description_key="dashboard.widgets.biz_channels_overview.desc",
        any_permissions=("channel:read",),
        allow_multiple=True,
        default_w=6,
        default_h=5,
        min_w=4,
        min_h=2,
        max_w=12,
        max_h=8,
    ),
    WindowSpec(
        kind="biz_channel_watch",
        category="business",
        title_key="dashboard.widgets.biz_channel_watch.title",
        description_key="dashboard.widgets.biz_channel_watch.desc",
        any_permissions=("channel:read",),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=8,
    ),
    WindowSpec(
        kind="biz_domain_landscape",
        category="business",
        title_key="dashboard.widgets.biz_domain_landscape.title",
        description_key="dashboard.widgets.biz_domain_landscape.desc",
        any_permissions=("domain:read", "entity:read"),
        allow_multiple=False,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="ops_jobs_schedules",
        category="operations",
        title_key="dashboard.widgets.ops_jobs_schedules.title",
        description_key="dashboard.widgets.ops_jobs_schedules.desc",
        any_permissions=("jobs:run",),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="ops_mirror_replication",
        category="operations",
        title_key="dashboard.widgets.ops_mirror_replication.title",
        description_key="dashboard.widgets.ops_mirror_replication.desc",
        any_permissions=("metadata:read",),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="ops_host_vitals",
        category="operations",
        title_key="dashboard.widgets.ops_host_vitals.title",
        description_key="dashboard.widgets.ops_host_vitals.desc",
        any_permissions=("host:read",),
        allow_multiple=False,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="ops_service_health",
        category="operations",
        title_key="dashboard.widgets.ops_service_health.title",
        description_key="dashboard.widgets.ops_service_health.desc",
        any_permissions=("host:read",),
        allow_multiple=False,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
    WindowSpec(
        kind="admin_governance_feed",
        category="operations",
        title_key="dashboard.widgets.admin_governance_feed.title",
        description_key="dashboard.widgets.admin_governance_feed.desc",
        any_permissions=("users:read", "audit:read"),
        allow_multiple=True,
        default_w=6,
        default_h=4,
        min_w=4,
        min_h=3,
        max_w=12,
        max_h=6,
    ),
)

CATALOG_BY_KIND: dict[str, WindowSpec] = {spec.kind: spec for spec in WINDOW_CATALOG}
MAX_GRID_ROWS = MAX_DASHBOARD_ITEMS * max(spec.max_h for spec in WINDOW_CATALOG)


def is_window_permitted(spec: WindowSpec, permissions: Iterable[str]) -> bool:
    perm_set = set(permissions)
    return any(req in perm_set for req in spec.any_permissions)


def catalog_for_permissions(permissions: Iterable[str]) -> list[WindowSpec]:
    perm_set = set(permissions)
    return [spec for spec in WINDOW_CATALOG if is_window_permitted(spec, perm_set)]


def _place_flow(entries: list[tuple[str, int, int, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Pack widgets into a 12-column non-overlapping grid."""
    placed: list[dict[str, Any]] = []
    occupied: list[tuple[int, int, int, int]] = []

    def _overlaps(x: int, y: int, w: int, h: int) -> bool:
        return any(
            x < ox + ow and x + w > ox and y < oy + oh and y + h > oy
            for ox, oy, ow, oh in occupied
        )

    for idx, (kind, w, h, config) in enumerate(entries, start=1):
        pos = next(
            (
                (x, y)
                for y in range(0, MAX_GRID_ROWS - h + 1)
                for x in range(0, GRID_COLUMNS - w + 1)
                if not _overlaps(x, y, w, h)
            ),
            None,
        )
        if pos is None:
            raise ValueError(f"No grid position for widget {kind} ({w}x{h})")
        x, y = pos
        occupied.append((x, y, w, h))
        placed.append(
            {
                "id": f"default_{kind}_{idx}",
                "kind": kind,
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "config": config,
            }
        )
    return placed


def synthesize_default_layout(permissions: Iterable[str]) -> list[dict[str, Any]]:
    perm_set = set(permissions)
    entries: list[tuple[str, int, int, dict[str, Any]]] = []

    if "dashboard:read" in perm_set:
        entries.append(("attention_signals", 6, 3, {}))

    if any(
        p in perm_set
        for p in (
            "entity:read",
            "entity:access_manage",
            "entity:access_manage_assigned",
            "entity:data_read",
        )
    ):
        entries.append(("entity_serving_health", 6, 3, {"window": "1h"}))

    if any(p in perm_set for p in ("sources:read", "sources:access_manage", "metadata:read")):
        entries.append(("source_collection_health", 6, 4, {}))

    if any(p in perm_set for p in ("metadata:read", "host:read")):
        entries.append(("metadata_mcp_health", 6, 4, {"window": "1h"}))

    if "channel:read" in perm_set:
        entries.append(("biz_channels_overview", 6, 5, {"window": "30d"}))
    elif "entity:data_read" in perm_set:
        entries.append(("biz_entity_data", 6, 4, {"mode": "stat_and_table", "limit": 5}))

    if "host:read" in perm_set:
        entries.append(("ops_service_health", 6, 4, {"window": "1h"}))

    if "host:read" in perm_set and "channel:read" not in perm_set:
        entries.append(("ops_host_vitals", 6, 4, {"range": "hour"}))

    if "metadata:read" in perm_set and "entity:data_read" not in perm_set:
        entries.append(("ops_mirror_replication", 6, 4, {"window": "1h"}))

    if "dashboard:read" in perm_set:
        entries.append(("recent_records", 6, 3, {}))

    return _place_flow(entries)
