"""Entity-owned System Parameter declarations and typed accessors.

Keys stay flat snake_case, matching the registry. The implementation plan's
dotted names are not registered.
"""

from __future__ import annotations

from datetime import timedelta

from backend.admin.system_parameters import (
    IntConstraint,
    ParameterSpec,
    StringEnumConstraint,
    resolve_int,
    resolve_str,
)
from backend.admin.system_parameters.errors import UnregisteredParameter
from backend.core.read_gate import bind_reader_share_percent

__all__ = [
    "ENTITY_PARAMETER_SPECS",
    "access_log_retention_days",
    "entity_analyze_scale_percent",
    "entity_query_cost_threshold",
    "entity_query_lane_mode",
    "entity_query_max_rows",
    "entity_query_timeout_sec",
    "entity_reader_actor_share_percent",
    "entity_request_budget_ms",
    "entity_vacuum_scale_percent",
    "entity_version_retention_count",
    "entity_version_retention_days",
    "download_url_ttl",
    "large_query_retention",
    "large_query_storage_bytes",
    "large_query_timeout_sec",
    "max_profile_combinations",
]

_LARGE_QUERY_LIMITS = {
    "entity_large_query_timeout_sec": (1800, 5, 86400),
    "entity_large_query_file_gib": (10, 1, 10000),
    "entity_large_query_total_gib": (100, 1, 100000),
    "entity_large_query_retention_min": (60, 1, 1440),
    "entity_download_url_ttl_sec": (900, 30, 900),
}


def large_query_timeout_sec() -> int:
    return resolve_int("entity_large_query_timeout_sec").value


def large_query_storage_bytes() -> tuple[int, int]:
    """Site budget and per-file ceiling at reservation time."""
    return (
        resolve_int("entity_large_query_total_gib").value << 30,
        resolve_int("entity_large_query_file_gib").value << 30,
    )


def large_query_retention() -> timedelta:
    return timedelta(minutes=resolve_int("entity_large_query_retention_min").value)


def download_url_ttl() -> timedelta:
    return timedelta(seconds=resolve_int("entity_download_url_ttl_sec").value)


ENTITY_PARAMETER_SPECS: tuple[ParameterSpec, ...] = (
    *(ParameterSpec(
        key=key, constraint=IntConstraint(minimum=low, maximum=high),
        seed=seed, owner="entity", group="entity", operator_action_required=False,
        apply_note_key=f"settings.parameter.{key}.apply",
        label_key=f"settings.parameter.{key}.label",
        help_key=f"settings.parameter.{key}.help",
    ) for key, (seed, low, high) in _LARGE_QUERY_LIMITS.items()),
    ParameterSpec(
        key="max_profile_combinations",
        constraint=IntConstraint(minimum=1, maximum=1024),
        seed=64,
        owner="entity",
        group="entity_access",
        operator_action_required=False,
        apply_note_key="settings.parameter.max_profile_combinations.apply",
        label_key="settings.parameter.max_profile_combinations.label",
        help_key="settings.parameter.max_profile_combinations.help",
    ),
    ParameterSpec(
        key="access_log_retention_days",
        constraint=IntConstraint(minimum=7, maximum=3650),
        seed=90,
        owner="entity",
        group="entity_access",
        operator_action_required=False,
        apply_note_key="settings.parameter.access_log_retention_days.apply",
        label_key="settings.parameter.access_log_retention_days.label",
        help_key="settings.parameter.access_log_retention_days.help",
    ),
    ParameterSpec(
        key="entity_query_timeout_sec",
        constraint=IntConstraint(minimum=5, maximum=300),
        seed=30,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_query_timeout_sec.apply",
        label_key="settings.parameter.entity_query_timeout_sec.label",
        help_key="settings.parameter.entity_query_timeout_sec.help",
    ),
    ParameterSpec(
        key="entity_query_max_rows",
        constraint=IntConstraint(minimum=100, maximum=10_000),
        seed=1000,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_query_max_rows.apply",
        label_key="settings.parameter.entity_query_max_rows.label",
        help_key="settings.parameter.entity_query_max_rows.help",
    ),
    ParameterSpec(
        key="entity_page_limit_max",
        constraint=IntConstraint(minimum=50, maximum=10_000),
        seed=200,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_page_limit_max.apply",
        label_key="settings.parameter.entity_page_limit_max.label",
        help_key="settings.parameter.entity_page_limit_max.help",
    ),
    ParameterSpec(
        key="entity_request_budget_ms",
        constraint=IntConstraint(minimum=1000, maximum=120_000),
        seed=25_000,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_request_budget_ms.apply",
        label_key="settings.parameter.entity_request_budget_ms.label",
        help_key="settings.parameter.entity_request_budget_ms.help",
    ),
    ParameterSpec(
        key="entity_reader_actor_share_percent",
        constraint=IntConstraint(minimum=1, maximum=100),
        seed=50,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_reader_actor_share_percent.apply",
        label_key="settings.parameter.entity_reader_actor_share_percent.label",
        help_key="settings.parameter.entity_reader_actor_share_percent.help",
    ),
    ParameterSpec(
        key="entity_query_lane_mode",
        constraint=StringEnumConstraint(("off", "observe", "enforce")),
        seed="observe",
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_query_lane_mode.apply",
        label_key="settings.parameter.entity_query_lane_mode.label",
        help_key="settings.parameter.entity_query_lane_mode.help",
    ),
    ParameterSpec(
        key="entity_query_cost_threshold",
        constraint=IntConstraint(minimum=1, maximum=1_000_000_000),
        seed=100_000,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_query_cost_threshold.apply",
        label_key="settings.parameter.entity_query_cost_threshold.label",
        help_key="settings.parameter.entity_query_cost_threshold.help",
    ),
    ParameterSpec(
        key="entity_version_retention_count",
        constraint=IntConstraint(minimum=0, maximum=10),
        seed=1,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_version_retention_count.apply",
        label_key="settings.parameter.entity_version_retention_count.label",
        help_key="settings.parameter.entity_version_retention_count.help",
    ),
    ParameterSpec(
        key="entity_version_retention_days",
        constraint=IntConstraint(minimum=1, maximum=3650),
        seed=7,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_version_retention_days.apply",
        label_key="settings.parameter.entity_version_retention_days.label",
        help_key="settings.parameter.entity_version_retention_days.help",
    ),
    ParameterSpec(
        key="entity_vacuum_scale_percent",
        constraint=IntConstraint(minimum=1, maximum=20),
        seed=2,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_vacuum_scale_percent.apply",
        label_key="settings.parameter.entity_vacuum_scale_percent.label",
        help_key="settings.parameter.entity_vacuum_scale_percent.help",
    ),
    ParameterSpec(
        key="entity_analyze_scale_percent",
        constraint=IntConstraint(minimum=1, maximum=20),
        seed=1,
        owner="entity",
        group="entity",
        operator_action_required=False,
        apply_note_key="settings.parameter.entity_analyze_scale_percent.apply",
        label_key="settings.parameter.entity_analyze_scale_percent.label",
        help_key="settings.parameter.entity_analyze_scale_percent.help",
    ),
)


def max_profile_combinations() -> int:
    return resolve_int("max_profile_combinations").value


def access_log_retention_days() -> int:
    return resolve_int("access_log_retention_days").value


def entity_query_timeout_sec() -> int:
    return resolve_int("entity_query_timeout_sec").value


def entity_query_max_rows() -> int:
    return resolve_int("entity_query_max_rows").value


def _int_or(key: str, seed: int) -> int:
    try:
        return resolve_int(key).value
    except UnregisteredParameter:
        return seed


def _str_or(key: str, seed: str) -> str:
    try:
        return resolve_str(key).value
    except UnregisteredParameter:
        return seed


def entity_request_budget_ms() -> int:
    return _int_or("entity_request_budget_ms", 25_000)


def entity_reader_actor_share_percent() -> int:
    return _int_or("entity_reader_actor_share_percent", 50)


def entity_query_lane_mode() -> str:
    return _str_or("entity_query_lane_mode", "observe")


def entity_query_cost_threshold() -> int:
    return _int_or("entity_query_cost_threshold", 100_000)


def entity_version_retention_count() -> int:
    return _int_or("entity_version_retention_count", 1)


def entity_version_retention_days() -> int:
    return _int_or("entity_version_retention_days", 7)


def entity_vacuum_scale_percent() -> int:
    return _int_or("entity_vacuum_scale_percent", 2)


def entity_analyze_scale_percent() -> int:
    return _int_or("entity_analyze_scale_percent", 1)


bind_reader_share_percent(entity_reader_actor_share_percent)
