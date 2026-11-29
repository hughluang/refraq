"""Published port for Business Entity -> Data Channel link counts.

Entity never imports channel. Composition (main.py) binds the adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

__all__ = [
    "EntityChannelLinkPort",
    "EntityChannelLinkSummary",
    "bind_channel_link_port",
    "read_channel_link_counts",
]


@dataclass(frozen=True, slots=True)
class EntityChannelLinkSummary:
    writer_count: int = 0
    reader_count: int = 0


class EntityChannelLinkPort(Protocol):
    def counts_for_entities(
        self, entity_ids: list[str]
    ) -> dict[str, tuple[int, int]]: ...


_port: EntityChannelLinkPort | None = None


def bind_channel_link_port(port: EntityChannelLinkPort | None) -> None:
    global _port
    _port = port


def read_channel_link_counts(
    entity_ids: list[str],
) -> dict[str, EntityChannelLinkSummary]:
    if not entity_ids or _port is None:
        return {eid: EntityChannelLinkSummary() for eid in entity_ids}
    raw = _port.counts_for_entities(entity_ids)
    return {
        eid: EntityChannelLinkSummary(
            writer_count=raw.get(eid, (0, 0))[0],
            reader_count=raw.get(eid, (0, 0))[1],
        )
        for eid in entity_ids
    }
