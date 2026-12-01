"""Published Data Channel -> Business Entity and Channel call reference projections."""

from __future__ import annotations

from collections.abc import Sequence

from backend.channel.store import (
    ChannelCallRef,
    ChannelEntityRef,
    get_channel_store,
)

__all__ = [
    "ChannelCallRef",
    "ChannelEntityRef",
    "effective_call_refs",
    "effective_entity_refs",
    "entity_channel_link_counts",
]


def effective_entity_refs(
    *,
    channel_ids: Sequence[str] | None = None,
    entity_ids: Sequence[str] | None = None,
) -> list[ChannelEntityRef]:
    """Return channel-entity refs under effective scope (published if published, else draft)."""
    return get_channel_store().list_effective_entity_refs(
        channel_ids=channel_ids,
        entity_ids=entity_ids,
    )


def effective_call_refs(
    *,
    channel_ids: Sequence[str] | None = None,
    target_channel_ids: Sequence[str] | None = None,
) -> list[ChannelCallRef]:
    """Return channel-call refs under effective scope (published if published, else draft)."""
    return get_channel_store().list_effective_call_refs(
        channel_ids=channel_ids,
        target_channel_ids=target_channel_ids,
    )


def entity_channel_link_counts(
    entity_ids: list[str],
) -> dict[str, tuple[int, int]]:
    """Return {entity_id: (writer_channel_count, reader_channel_count)}."""
    if not entity_ids:
        return {}
    refs = get_channel_store().list_entity_refs(entity_ids=entity_ids)
    writers: dict[str, set[str]] = {eid: set() for eid in entity_ids}
    readers: dict[str, set[str]] = {eid: set() for eid in entity_ids}
    for ref in refs:
        if ref.role == "write":
            writers.setdefault(ref.entity_id, set()).add(ref.channel_id)
        elif ref.role == "read":
            readers.setdefault(ref.entity_id, set()).add(ref.channel_id)
    return {
        eid: (len(writers.get(eid, set())), len(readers.get(eid, set())))
        for eid in entity_ids
    }
