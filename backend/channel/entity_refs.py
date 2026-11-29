"""Published Data Channel -> Business Entity reference projections."""

from __future__ import annotations

from backend.channel.store import get_channel_store

__all__ = [
    "entity_channel_link_counts",
]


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
