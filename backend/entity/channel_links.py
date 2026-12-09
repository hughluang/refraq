"""Published port for Business Entity -> Data Channel links.

Entity never imports channel. Composition (main.py) binds the adapter.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.entity.errors import EntityInUse
from backend.entity.lifecycle import latest_published_of
from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
from backend.entity.state import derive_entity_state
from backend.entity.table_name import occupies_live_table

__all__ = [
    "EntityChannelLinkPort",
    "EntityChannelLinkSummary",
    "EntityChannelLinkTarget",
    "bind_channel_link_port",
    "NullEntityChannelLinks",
    "guard_entity_disposal",
    "read_channel_links",
]


@dataclass(frozen=True, slots=True)
class EntityChannelLinkTarget:
    channel_id: str
    name: str | None = None
    inaccessible: bool = False
    schedule_interval_seconds: int | None = None
    sql_only: bool = False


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


class NullEntityChannelLinks:
    """Bound where Data Channel links are not part of the process (Entity MCP)."""

    def links_for_entities(
        self, entity_ids: list[str], *, user: UserRecord | None
    ) -> dict[str, EntityChannelLinkSummary]:
        del user
        return {entity_id: EntityChannelLinkSummary() for entity_id in entity_ids}


def read_channel_links(
    entity_ids: list[str],
    *,
    user: UserRecord | None,
) -> dict[str, EntityChannelLinkSummary]:
    if not entity_ids:
        return {}
    if _port is None:
        if get_settings().store_backend == "persistent":
            raise RuntimeError("Entity channel-link port is not bound")
        return {eid: EntityChannelLinkSummary() for eid in entity_ids}
    raw = _port.links_for_entities(entity_ids, user=user)
    return {eid: raw.get(eid, EntityChannelLinkSummary()) for eid in entity_ids}


def guard_entity_disposal(
    entity: BusinessEntityRecord,
    versions: Sequence[EntityVersionRecord],
    *,
    mode: Literal["delete", "drop"],
    version_id: str | None = None,
) -> None:
    """Refuse a never-published delete or a live-head drop while a channel references the Entity.

    An empty superseded table may still be dropped.
    """
    summary = read_channel_links([entity.id], user=None).get(
        entity.id, EntityChannelLinkSummary()
    )
    if mode == "delete":
        explicit = any(
            not target.sql_only for target in (*summary.writes, *summary.reads)
        )
        if not explicit:
            return
        state = derive_entity_state(entity, versions)
        if state.list_status == "not_serving":
            raise EntityInUse()
        return
    if summary.writer_count + summary.reader_count == 0:
        return
    if mode == "drop" and version_id is not None:
        latest = latest_published_of(versions)
        target = next((v for v in versions if v.id == version_id), None)
        if target is not None and occupies_live_table(target, latest):
            raise EntityInUse()
