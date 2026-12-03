"""Published port for Business Entity -> Data Channel links.

Entity never imports channel. Composition (main.py) binds the adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from backend.admin.user_store import UserRecord

__all__ = [
    "EntityChannelLinkPort",
    "EntityChannelLinkSummary",
    "EntityChannelLinkTarget",
    "bind_channel_link_port",
    "read_channel_links",
]


@dataclass(frozen=True, slots=True)
class EntityChannelLinkTarget:
    channel_id: str
    name: str | None = None
    inaccessible: bool = False
    schedule_interval_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class EntityChannelLinkSummary:
    writes: tuple[EntityChannelLinkTarget, ...] = ()
    reads: tuple[EntityChannelLinkTarget, ...] = ()

    @property
    def writer_count(self) -> int:
        return len(self.writes)

    @property
    def reader_count(self) -> int:
        return len(self.reads)


class EntityChannelLinkPort(Protocol):
    def links_for_entities(
        self, entity_ids: list[str], *, user: UserRecord | None
    ) -> dict[str, EntityChannelLinkSummary]: ...


_port: EntityChannelLinkPort | None = None


def bind_channel_link_port(port: EntityChannelLinkPort | None) -> None:
    global _port
    _port = port


def read_channel_links(
    entity_ids: list[str],
    *,
    user: UserRecord | None,
) -> dict[str, EntityChannelLinkSummary]:
    if not entity_ids or _port is None:
        return {eid: EntityChannelLinkSummary() for eid in entity_ids}
    raw = _port.links_for_entities(entity_ids, user=user)
    return {eid: raw.get(eid, EntityChannelLinkSummary()) for eid in entity_ids}
