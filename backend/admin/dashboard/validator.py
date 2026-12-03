"""12-column layout geometry and per-kind config validation."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.admin.dashboard.catalog import (
    CATALOG_BY_KIND,
    GRID_COLUMNS,
    MAX_DASHBOARD_ITEMS,
    MAX_GRID_ROWS,
    is_window_permitted,
)
from backend.admin.errors import AuthForbidden, DashboardLayoutInvalid


class _EmptyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _EntityServingHealthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: Literal["1h", "24h"] = "1h"


class _SourceCollectionHealthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str | None = Field(default=None, min_length=1, max_length=64)


class _BizEntityDataConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str | None = Field(default=None, min_length=1, max_length=64)
    table_name: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, min_length=1, max_length=80)
    mode: Literal["stat", "table", "stat_and_table"] = "stat_and_table"
    columns: list[str] | None = Field(default=None, max_length=5)
    where: list[dict[str, Any]] | None = Field(default=None, max_length=8)
    order_by: list[dict[str, Any]] | None = Field(default=None, max_length=3)
    limit: int = Field(default=5, ge=1, le=10)


class _BizEntityChangesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str | None = Field(default=None, min_length=1, max_length=64)
    change_kind: Literal["insert", "update", "delete"] | None = None


class _BizChannelsOverviewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain_id: str | None = Field(default=None, min_length=1, max_length=64)
    window: Literal["24h", "7d", "30d"] = "30d"


class _BizChannelWatchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str | None = Field(default=None, min_length=1, max_length=64)


class _OpsJobsSchedulesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str | None = Field(default=None, min_length=1, max_length=64)


class _OpsMirrorReplicationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str | None = Field(default=None, min_length=1, max_length=64)
    window: Literal["1h", "6h", "24h"] = "1h"


class _OpsHostVitalsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    range: Literal["hour", "day"] = "hour"


class _AdminGovernanceFeedConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_type: str | None = Field(default=None, min_length=1, max_length=64)


_CONFIG_MODELS: dict[str, type[BaseModel]] = {
    "entity_serving_health": _EntityServingHealthConfig,
    "metadata_mcp_health": _EntityServingHealthConfig,
    "source_collection_health": _SourceCollectionHealthConfig,
    "attention_signals": _EmptyConfig,
    "recent_records": _EmptyConfig,
    "biz_entity_data": _BizEntityDataConfig,
    "biz_entity_changes": _BizEntityChangesConfig,
    "biz_channels_overview": _BizChannelsOverviewConfig,
    "biz_channel_watch": _BizChannelWatchConfig,
    "biz_domain_landscape": _EmptyConfig,
    "ops_jobs_schedules": _OpsJobsSchedulesConfig,
    "ops_mirror_replication": _OpsMirrorReplicationConfig,
    "ops_host_vitals": _OpsHostVitalsConfig,
    "ops_service_health": _EntityServingHealthConfig,
    "admin_governance_feed": _AdminGovernanceFeedConfig,
}


def validate_dashboard_items(
    raw_items: list[dict[str, Any]], permissions: Iterable[str]
) -> list[dict[str, Any]]:
    if len(raw_items) > MAX_DASHBOARD_ITEMS:
        raise DashboardLayoutInvalid(
            f"Dashboard supports at most {MAX_DASHBOARD_ITEMS} widgets"
        )

    perm_set = set(permissions)
    seen_ids: set[str] = set()
    seen_single_kinds: set[str] = set()
    boxes: list[tuple[int, int, int, int]] = []
    cleaned: list[dict[str, Any]] = []

    for item in raw_items:
        item_id = str(item.get("id") or "").strip()
        kind = str(item.get("kind") or "").strip()
        if not item_id or len(item_id) > 64:
            raise DashboardLayoutInvalid("Widget id must be 1..64 characters")
        if item_id in seen_ids:
            raise DashboardLayoutInvalid(f"Duplicate widget id: {item_id}")
        seen_ids.add(item_id)

        spec = CATALOG_BY_KIND.get(kind)
        if spec is None:
            raise DashboardLayoutInvalid(f"Unknown widget kind: {kind}")
        if not is_window_permitted(spec, perm_set):
            raise AuthForbidden(f"Not permitted to mount widget kind '{kind}'")
        if not spec.allow_multiple:
            if kind in seen_single_kinds:
                raise DashboardLayoutInvalid(
                    f"Widget kind '{kind}' allows only a single instance"
                )
            seen_single_kinds.add(kind)

        try:
            x = int(item["x"])
            y = int(item["y"])
            w = int(item["w"])
            h = int(item["h"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DashboardLayoutInvalid("Widget coordinates must be integers") from exc

        if x < 0 or x >= GRID_COLUMNS or y < 0:
            raise DashboardLayoutInvalid("Widget coordinates out of bounds")
        if w < spec.min_w or w > min(spec.max_w, GRID_COLUMNS - x):
            raise DashboardLayoutInvalid(
                f"Widget '{kind}' width must be within [{spec.min_w}, {min(spec.max_w, GRID_COLUMNS - x)}]"
            )
        if h < spec.min_h or h > spec.max_h:
            raise DashboardLayoutInvalid(
                f"Widget '{kind}' height must be within [{spec.min_h}, {spec.max_h}]"
            )
        if y + h > MAX_GRID_ROWS:
            raise DashboardLayoutInvalid(
                f"Widget bottom edge (y + h) must not exceed {MAX_GRID_ROWS}"
            )

        for ox, oy, ow, oh in boxes:
            if x < ox + ow and x + w > ox and y < oy + oh and y + h > oy:
                raise DashboardLayoutInvalid(
                    f"Widget '{item_id}' overlaps another widget"
                )
        boxes.append((x, y, w, h))

        raw_cfg = item.get("config")
        if raw_cfg is None:
            raw_cfg = {}
        if not isinstance(raw_cfg, dict):
            raise DashboardLayoutInvalid("Widget config must be an object")
        model_cls = _CONFIG_MODELS[kind]
        try:
            parsed_cfg = model_cls.model_validate(raw_cfg)
        except ValidationError as exc:
            raise DashboardLayoutInvalid(
                f"Invalid config for widget '{kind}': {exc.errors()[0]['msg']}"
            ) from exc

        cleaned.append(
            {
                "id": item_id,
                "kind": kind,
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "config": parsed_cfg.model_dump(exclude_none=True),
            }
        )

    return cleaned
