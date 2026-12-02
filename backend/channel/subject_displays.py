"""Short Channel rows for the Tag subject page. Missing ids are omitted."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from backend.channel.store import get_channel_store

__all__ = ["ChannelSubjectDisplay", "channel_subject_displays"]

_LOOKUP_CHUNK = 2000


@dataclass(frozen=True, slots=True)
class ChannelSubjectDisplay:
    id: str
    name: str
    active: bool


def channel_subject_displays(channel_ids: Sequence[str]) -> list[ChannelSubjectDisplay]:
    if not channel_ids:
        return []
    unique: list[str] = []
    seen: set[str] = set()
    for channel_id in channel_ids:
        if channel_id not in seen:
            seen.add(channel_id)
            unique.append(channel_id)
    store = get_channel_store()
    names: dict[str, tuple[str, bool]] = {}
    for start in range(0, len(unique), _LOOKUP_CHUNK):
        chunk = unique[start : start + _LOOKUP_CHUNK]
        records, _total = store.list_channels(
            q=None,
            active=None,
            subject_ids=frozenset(chunk),
            limit=len(chunk),
            offset=0,
        )
        for record in records:
            names[record.id] = (record.name, record.active)
    found: list[ChannelSubjectDisplay] = []
    for channel_id in channel_ids:
        row = names.get(channel_id)
        if row is None:
            continue
        name, active = row
        found.append(ChannelSubjectDisplay(id=channel_id, name=name, active=active))
    return found
