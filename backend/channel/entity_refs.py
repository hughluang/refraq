"""Published Data Channel -> Business Entity and Channel call reference projections.

``ChannelEntityLinks`` is the adapter composition binds to the Entity channel-link
port. Entity never imports this module.
"""

from __future__ import annotations

from collections.abc import Sequence

from backend.admin.deps import resolve_user_permissions
from backend.admin.role_store import get_role_store
from backend.admin.user_store import UserRecord
from backend.channel.schedules import schedule_key_for
from backend.channel.store import (
    ChannelCallRef,
    ChannelEntityRef,
    get_channel_store,
)
from backend.channel.subject_displays import channel_subject_displays
from backend.entity.channel_links import (
    EntityChannelLinkSummary,
    EntityChannelLinkTarget,
)
from backend.worker.schedules import get_schedule_store

__all__ = [
    "ChannelCallRef",
    "ChannelEntityLinks",
    "ChannelEntityRef",
    "effective_call_refs",
    "effective_entity_refs",
    "entity_channel_link_ids",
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


def entity_channel_link_ids(
    entity_ids: list[str],
) -> dict[str, tuple[list[str], list[str]]]:
    """Return effective-scope channel ids for each entity.

    Each list is unique channel ids for that role, in first-seen order.
    Effective scope is the published graph when a version exists, otherwise the draft.
    """
    if not entity_ids:
        return {}
    refs = get_channel_store().list_effective_entity_refs(entity_ids=entity_ids)
    writes: dict[str, list[str]] = {eid: [] for eid in entity_ids}
    reads: dict[str, list[str]] = {eid: [] for eid in entity_ids}
    seen_writes: dict[str, set[str]] = {eid: set() for eid in entity_ids}
    seen_reads: dict[str, set[str]] = {eid: set() for eid in entity_ids}
    wanted = set(entity_ids)
    for ref in refs:
        if ref.entity_id not in wanted:
            continue
        if ref.role == "write":
            bucket, seen = writes, seen_writes
        elif ref.role == "read":
            bucket, seen = reads, seen_reads
        else:
            continue
        if ref.channel_id in seen[ref.entity_id]:
            continue
        seen[ref.entity_id].add(ref.channel_id)
        bucket[ref.entity_id].append(ref.channel_id)
    return {eid: (writes[eid], reads[eid]) for eid in entity_ids}


class ChannelEntityLinks:
    """Effective write and read channels for Entity list and detail.

    ``channel:read`` is decided here. Without it, every target is unnamed and
    inaccessible. With it, a channel that still exists carries its name; a
    missing channel stays inaccessible.
    """

    def links_for_entities(
        self, entity_ids: list[str], *, user: UserRecord | None
    ) -> dict[str, EntityChannelLinkSummary]:
        can_read = (
            user is not None
            and "channel:read" in resolve_user_permissions(user, get_role_store())
        )
        raw = entity_channel_link_ids(entity_ids)
        names: dict[str, str] = {}
        if can_read and entity_ids:
            ordered: list[str] = []
            seen: set[str] = set()
            for entity_id in entity_ids:
                write_ids, read_ids = raw.get(entity_id, ([], []))
                for channel_id in (*write_ids, *read_ids):
                    if channel_id not in seen:
                        seen.add(channel_id)
                        ordered.append(channel_id)
            for item in channel_subject_displays(ordered):
                names[item.id] = item.name

        write_cadence: dict[str, int | None] = {}
        if entity_ids:
            sched_store = get_schedule_store()
            seen_writes: set[str] = set()
            for entity_id in entity_ids:
                for cid in raw.get(entity_id, ([], []))[0]:
                    if cid in seen_writes:
                        continue
                    seen_writes.add(cid)
                    rec = sched_store.get_by_key(schedule_key_for(cid))
                    if rec is not None and rec.enabled:
                        write_cadence[cid] = rec.interval_seconds

        def targets(channel_ids: list[str], *, include_cadence: bool) -> tuple[EntityChannelLinkTarget, ...]:
            built: list[EntityChannelLinkTarget] = []
            for channel_id in channel_ids:
                cadence = write_cadence.get(channel_id) if include_cadence else None
                name = names.get(channel_id) if can_read else None
                if name is None:
                    built.append(
                        EntityChannelLinkTarget(
                            channel_id=channel_id,
                            inaccessible=True,
                            schedule_interval_seconds=cadence,
                        )
                    )
                else:
                    built.append(
                        EntityChannelLinkTarget(
                            channel_id=channel_id,
                            name=name,
                            inaccessible=False,
                            schedule_interval_seconds=cadence,
                        )
                    )
            return tuple(built)

        return {
            entity_id: EntityChannelLinkSummary(
                writes=targets(raw.get(entity_id, ([], []))[0], include_cadence=True),
                reads=targets(raw.get(entity_id, ([], []))[1], include_cadence=False),
            )
            for entity_id in entity_ids
        }
