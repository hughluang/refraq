"""Port the Entity publish preview uses to list incompatible write nodes.

Composition binds a Data Channel adapter. Entity does not import channel.
"""

from __future__ import annotations

from typing import Any, Protocol, Sequence

from backend.entity.access.seed import ALL_CLEAR_KEY
from backend.entity.access.store import get_access_store
from backend.entity.lifecycle import latest_published_of
from backend.entity.store import get_entity_store
from backend.entity.table_name import published_attributes

__all__ = [
    "WriteTargetPort",
    "all_clear_publish_effect",
    "bind_write_target_port",
    "change_log_publish_effect",
    "incompatible_write_nodes",
]


class WriteTargetPort(Protocol):
    def incompatible_writers(
        self, entity_id: str, attributes: Sequence[Any]
    ) -> list[dict[str, Any]]: ...


_port: WriteTargetPort | None = None


def bind_write_target_port(port: WriteTargetPort) -> None:
    global _port
    _port = port


def incompatible_write_nodes(
    entity_id: str, attributes: Sequence[Any]
) -> list[dict[str, Any]]:
    return _port.incompatible_writers(entity_id, attributes)


def all_clear_publish_effect(
    entity_id: str, attributes: Sequence[Any]
) -> dict[str, Any]:
    """Field-level all_clear impact. Does not name grant subjects or policy rows."""
    candidate_names = [
        str(item.get("name") if isinstance(item, dict) else getattr(item, "name", ""))
        for item in attributes
    ]
    candidate_names = [name for name in candidate_names if name]
    profile = get_access_store().profile_by_key(entity_id, ALL_CLEAR_KEY)
    if profile is None:
        return {
            "added_attributes": candidate_names,
            "removed_attributes": [],
            "expands_access": bool(candidate_names),
        }
    published = latest_published_of(get_entity_store().list_all_versions(entity_id))
    names_by_id = {
        attr.attribute_id: attr.name
        for attr in (published_attributes(published) if published is not None else [])
        if attr.attribute_id
    }
    covered = {
        names_by_id[column["attribute_id"]]
        for column in profile.columns
        if column.get("attribute_id") in names_by_id
    }
    added = [name for name in candidate_names if name not in covered]
    removed = [name for name in covered if name not in set(candidate_names)]
    return {
        "added_attributes": added,
        "removed_attributes": removed,
        "expands_access": bool(added),
    }


def change_log_publish_effect(
    *,
    effective_recording: bool,
    effective_retention_days: int | None,
    draft_recording: bool,
    draft_retention_days: int | None,
) -> str:
    """What this Publish will delete. ``none`` adds no confirmation sentence.

    ``delete_all`` is recording turning off. ``delete_expired`` is recording
    staying on while the window becomes shorter. Never-expire is not a window.
    """
    if effective_recording and not draft_recording:
        return "delete_all"
    if (
        effective_recording
        and draft_recording
        and _retention_is_shorter(effective_retention_days, draft_retention_days)
    ):
        return "delete_expired"
    return "none"


def _retention_is_shorter(
    effective_days: int | None, draft_days: int | None
) -> bool:
    if draft_days is None:
        return False
    if effective_days is None:
        return True
    return draft_days < effective_days
