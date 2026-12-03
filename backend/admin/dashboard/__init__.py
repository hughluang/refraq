"""Console home 12-column free-grid dashboard language unit."""

from __future__ import annotations

from backend.admin.dashboard.catalog import (
    CATALOG_BY_KIND,
    GRID_COLUMNS,
    MAX_DASHBOARD_ITEMS,
    WINDOW_CATALOG,
    WindowSpec,
    catalog_for_permissions,
    is_window_permitted,
    synthesize_default_layout,
)
from backend.admin.dashboard.ports import (
    DashboardSignalProvider,
    register_dashboard_signal_provider,
)
from backend.admin.dashboard.signals import collect_attention_signals
from backend.admin.dashboard.store import (
    SCHEMA_VERSION,
    DashboardLayoutRecord,
    DashboardStore,
    get_dashboard_store,
    reset_dashboard_store,
)
from backend.admin.dashboard.validator import validate_dashboard_items

__all__ = [
    "CATALOG_BY_KIND",
    "DashboardLayoutRecord",
    "DashboardSignalProvider",
    "DashboardStore",
    "GRID_COLUMNS",
    "MAX_DASHBOARD_ITEMS",
    "SCHEMA_VERSION",
    "WINDOW_CATALOG",
    "WindowSpec",
    "catalog_for_permissions",
    "collect_attention_signals",
    "get_dashboard_store",
    "is_window_permitted",
    "register_dashboard_signal_provider",
    "reset_dashboard_store",
    "synthesize_default_layout",
    "validate_dashboard_items",
]
