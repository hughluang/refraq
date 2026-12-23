"""Composition adapters for Business Domain cross-package ports."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, Literal

from backend.admin.role_store import get_role_store
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.user_store import UserRecord
from backend.channel.entity_refs import effective_call_refs, resolve
from backend.channel.stats_store import get_stats_store
from backend.channel.store import ChannelSummary, get_channel_store
from backend.core.time import utc_now
from backend.domains.service import (
    DomainRelationsPayload,
    LandscapeActivity,
    LandscapeAsset,
    LandscapeEdge,
    LandscapeEdgeKind,
    bind_domain_relations_port,
    bind_domain_transfer_port,
    bind_domain_usage_port,
)
from backend.entity.access.store import get_access_store
from backend.entity.heads import list_current_reference_attrs
from backend.entity.lifecycle import entity_list_status, is_deprecated
from backend.entity.monitoring.volume import get_volume_store
from backend.entity.management.authorization import (
    sees_every_definition as _entity_sees_every_definition,
)
from backend.entity.service import (
    _definition as _entity_definition,
    _visible_ids as _visible_entity_ids,
)
from backend.entity.store import get_entity_store

__all__ = ["bind_domain_ports"]

_ALL_ENTITY_STATUSES = frozenset({"not_serving", "serving", "deprecated"})
_PAGE_SIZE = 2000
_LANDSCAPE_ACTIVITY_WINDOW = timedelta(days=7)
_LANDSCAPE_VOLUME_WINDOW = timedelta(days=30)


def _channel_landscape_status(
    channel: ChannelSummary,
) -> Literal["active", "inactive", "draft"]:
    if channel.published_version_number is None:
        return "draft"
    return "active" if channel.active else "inactive"


def _latest_row_estimates(entity_ids: list[str], *, now: datetime) -> dict[str, int]:
    if not entity_ids:
        return {}
    since_day = (now - _LANDSCAPE_VOLUME_WINDOW).date()
    latest: dict[str, tuple[date, int]] = {}
    for snap in get_volume_store().list_for_entities(entity_ids, since_day=since_day):
        current = latest.get(snap.entity_id)
        if current is None or snap.day > current[0]:
            latest[snap.entity_id] = (snap.day, int(snap.row_estimate))
    return {entity_id: estimate for entity_id, (_day, estimate) in latest.items()}


def _load_channels_by_domain(domain_ids: frozenset[str]) -> list[Any]:
    if not domain_ids:
        return []
    ch_store = get_channel_store()
    out: list[Any] = []
    offset = 0
    while True:
        batch, _total = ch_store.list_channels(
            q=None,
            active=None,
            subject_ids=None,
            domain_ids=domain_ids,
            limit=_PAGE_SIZE,
            offset=offset,
        )
        out.extend(batch)
        if len(batch) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE
    return out


def _load_channels_by_ids(channel_ids: set[str]) -> dict[str, Any]:
    if not channel_ids:
        return {}
    ch_store = get_channel_store()
    ids_list = sorted(channel_ids)
    out: dict[str, Any] = {}
    for i in range(0, len(ids_list), _PAGE_SIZE):
        chunk = ids_list[i : i + _PAGE_SIZE]
        batch, _total = ch_store.list_channels(
            q=None,
            active=None,
            subject_ids=frozenset(chunk),
            limit=len(chunk),
            offset=0,
        )
        for ch in batch:
            out[ch.id] = ch
    return out


def _load_entities_by_ids(entity_ids: set[str]) -> list[Any]:
    if not entity_ids:
        return []
    ent_store = get_entity_store()
    ids_list = sorted(entity_ids)
    out: list[Any] = []
    for i in range(0, len(ids_list), _PAGE_SIZE):
        chunk = ids_list[i : i + _PAGE_SIZE]
        out.extend(
            ent_store.list_entity_candidates(
                q=None,
                statuses=_ALL_ENTITY_STATUSES,
                subject_ids=frozenset(chunk),
            )
        )
    return out


def _reference_visibility(
    user: UserRecord, sees_every: bool
) -> Callable[[str, str], bool]:
    definitions: dict[str, tuple[bool, set[str] | None]] = {}

    def can_see_attribute(entity_id: str, attr_name: str) -> bool:
        if sees_every:
            return True
        if entity_id not in definitions:
            visible, _physical, names = _entity_definition(user, entity_id)
            definitions[entity_id] = (visible, names)
        visible, names = definitions[entity_id]
        return visible and (names is None or attr_name in names)

    return can_see_attribute


class _DomainUsage:
    def domain_usage(self, domain_id: str) -> tuple[int, int]:
        return (
            get_entity_store().count_by_domain(domain_id),
            get_channel_store().count_by_domain(domain_id),
        )

    def domain_counts_for_user(
        self, user: object
    ) -> tuple[dict[str, tuple[int, int]], tuple[int, int]]:
        assert isinstance(user, UserRecord)
        perms = user_effective_permissions(user, get_role_store())
        ent_by_dom: dict[str, int] = {}
        ch_by_dom: dict[str, int] = {}
        uncat_ent = 0
        uncat_ch = 0

        if "entity:read" in perms:
            ent_store = get_entity_store()
            if _entity_sees_every_definition(user):
                ent_by_dom, uncat_ent = ent_store.count_by_domain_grouped()
            else:
                all_ids = ent_store.list_entity_ids()
                visible = _visible_entity_ids(user, all_ids)
                ent_by_dom, uncat_ent = ent_store.count_by_domain_grouped(
                    entity_ids=list(visible)
                )

        if "channel:read" in perms:
            ch_by_dom, uncat_ch = get_channel_store().count_by_domain_grouped()

        all_dids = set(ent_by_dom) | set(ch_by_dom)
        combined = {
            did: (ent_by_dom.get(did, 0), ch_by_dom.get(did, 0)) for did in all_dids
        }
        return combined, (uncat_ent, uncat_ch)


class _DomainTransfer:
    def reassign_entities(
        self,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Any = None,
    ) -> int:
        return get_entity_store().reassign_domain(
            source_domain_id=source_domain_id,
            target_domain_id=target_domain_id,
            now=now,
            session=session,
        )

    def reassign_channels(
        self,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Any = None,
    ) -> int:
        return get_channel_store().reassign_domain(
            source_domain_id=source_domain_id,
            target_domain_id=target_domain_id,
            now=now,
            session=session,
        )

    def domain_usage_on(
        self, domain_id: str, session: Any = None
    ) -> tuple[int, int]:
        return (
            get_entity_store().count_by_domain(domain_id, session=session),
            get_channel_store().count_by_domain(domain_id, session=session),
        )


class _DomainRelations:
    def build_relations(
        self,
        user: object,
        *,
        domain_ids: frozenset[str],
        include_entities: bool,
        include_channels: bool,
        include_isolated: bool,
    ) -> DomainRelationsPayload:
        assert isinstance(user, UserRecord)
        ent_store = get_entity_store()
        ch_store = get_channel_store()
        sees_every = _entity_sees_every_definition(user) if include_entities else False
        can_see_attribute = _reference_visibility(user, sees_every)

        in_scope_entities: list[Any] = []
        in_scope_entity_ids: set[str] = set()
        if include_entities:
            candidates = ent_store.list_entity_candidates(
                q=None,
                statuses=_ALL_ENTITY_STATUSES,
                subject_ids=None,
                domain_ids=domain_ids,
            )
            if sees_every:
                in_scope_entities = candidates
            else:
                vis_ids = set(_visible_entity_ids(user, [e.id for e in candidates]))
                in_scope_entities = [e for e in candidates if e.id in vis_ids]
            in_scope_entity_ids = {e.id for e in in_scope_entities}

        in_scope_channels: list[Any] = []
        in_scope_channel_ids: set[str] = set()
        if include_channels:
            in_scope_channels = _load_channels_by_domain(domain_ids)
            in_scope_channel_ids = {c.id for c in in_scope_channels}

        raw_ent_refs: dict[tuple[str, str, str], str | None] = {}
        outside_entity_ids: set[str] = set()
        if include_entities and in_scope_entity_ids:
            out_refs = list_current_reference_attrs(
                entity_ids=list(in_scope_entity_ids)
            )
            in_refs = list_current_reference_attrs(
                target_entity_ids=list(in_scope_entity_ids)
            )
            for ref in [*out_refs, *in_refs]:
                key = (ref.entity_id, ref.attribute_name, ref.target_entity_id)
                raw_ent_refs[key] = ref.attribute_display_name
                if ref.entity_id not in in_scope_entity_ids:
                    outside_entity_ids.add(ref.entity_id)
                if ref.target_entity_id not in in_scope_entity_ids:
                    outside_entity_ids.add(ref.target_entity_id)

        raw_ch_ent_refs: set[tuple[str, str, str]] = set()
        outside_channel_ids: set[str] = set()
        if include_entities and include_channels:
            from_in_ch = (
                resolve(channel_ids=list(in_scope_channel_ids))
                if in_scope_channel_ids
                else []
            )
            to_in_ent = (
                resolve(entity_ids=list(in_scope_entity_ids))
                if in_scope_entity_ids
                else []
            )
            for cref in [*from_in_ch, *to_in_ent]:
                raw_ch_ent_refs.add((cref.channel_id, cref.entity_id, cref.role))
                if cref.entity_id not in in_scope_entity_ids:
                    outside_entity_ids.add(cref.entity_id)
                if cref.channel_id not in in_scope_channel_ids:
                    outside_channel_ids.add(cref.channel_id)

        raw_calls: set[tuple[str, str]] = set()
        if include_channels and in_scope_channel_ids:
            out_calls = effective_call_refs(
                channel_ids=list(in_scope_channel_ids)
            )
            in_calls = effective_call_refs(
                target_channel_ids=list(in_scope_channel_ids)
            )
            for call in [*out_calls, *in_calls]:
                raw_calls.add((call.channel_id, call.target_channel_id))
                if call.channel_id not in in_scope_channel_ids:
                    outside_channel_ids.add(call.channel_id)
                if call.target_channel_id not in in_scope_channel_ids:
                    outside_channel_ids.add(call.target_channel_id)

        outside_entity_map: dict[str, Any] = {}
        if include_entities and outside_entity_ids:
            outside_candidates = _load_entities_by_ids(
                outside_entity_ids - in_scope_entity_ids
            )
            if sees_every:
                visible_outside = outside_candidates
            else:
                vis_out_ids = set(
                    _visible_entity_ids(user, [e.id for e in outside_candidates])
                )
                visible_outside = [
                    e for e in outside_candidates if e.id in vis_out_ids
                ]
            outside_entity_map = {e.id: e for e in visible_outside}

        outside_channel_map: dict[str, Any] = {}
        if include_channels and outside_channel_ids:
            outside_channel_map = _load_channels_by_ids(
                outside_channel_ids - in_scope_channel_ids
            )

        all_visible_entity_ids = in_scope_entity_ids | set(outside_entity_map)
        all_channel_ids = in_scope_channel_ids | set(outside_channel_map)

        entity_references_out: list[dict[str, Any]] = []
        connected_entity_ids: set[str] = set()
        for (src_id, attr_name, tgt_id), display_name in sorted(raw_ent_refs.items()):
            if (
                src_id not in all_visible_entity_ids
                or tgt_id not in all_visible_entity_ids
            ):
                continue
            if (
                src_id not in in_scope_entity_ids
                and tgt_id not in in_scope_entity_ids
            ):
                continue
            if not can_see_attribute(src_id, attr_name):
                continue
            entity_references_out.append(
                {
                    "entity_id": src_id,
                    "attribute_name": attr_name,
                    "attribute_display_name": display_name,
                    "target_entity_id": tgt_id,
                }
            )
            connected_entity_ids.add(src_id)
            connected_entity_ids.add(tgt_id)

        edges_out: list[dict[str, str]] = []
        connected_channel_ids: set[str] = set()
        for cid, eid, role in sorted(raw_ch_ent_refs):
            if cid not in all_channel_ids or eid not in all_visible_entity_ids:
                continue
            if cid not in in_scope_channel_ids and eid not in in_scope_entity_ids:
                continue
            edges_out.append({"channel_id": cid, "entity_id": eid, "role": role})
            connected_channel_ids.add(cid)
            connected_entity_ids.add(eid)

        channel_calls_out: list[dict[str, str]] = []
        for src_cid, tgt_cid in sorted(raw_calls):
            if src_cid not in all_channel_ids or tgt_cid not in all_channel_ids:
                continue
            if (
                src_cid not in in_scope_channel_ids
                and tgt_cid not in in_scope_channel_ids
            ):
                continue
            channel_calls_out.append(
                {"channel_id": src_cid, "target_channel_id": tgt_cid}
            )
            connected_channel_ids.add(src_cid)
            connected_channel_ids.add(tgt_cid)

        isolated_entity_count = sum(
            1 for e in in_scope_entities if e.id not in connected_entity_ids
        )
        isolated_channel_count = sum(
            1 for c in in_scope_channels if c.id not in connected_channel_ids
        )

        kept_in_entities = (
            in_scope_entities
            if include_isolated
            else [e for e in in_scope_entities if e.id in connected_entity_ids]
        )
        kept_out_entities = sorted(
            (
                e
                for eid, e in outside_entity_map.items()
                if eid in connected_entity_ids
            ),
            key=lambda e: (e.name, e.id),
        )
        ordered_entities = [*kept_in_entities, *kept_out_entities]

        entities_out: list[dict[str, Any]] = []
        for e in ordered_entities:
            versions = ent_store.list_all_versions(e.id)
            current = ent_store.current_version(e.id)
            entities_out.append(
                {
                    "id": e.id,
                    "name": e.name,
                    "table_name": e.table_name,
                    "description": e.description,
                    "domain_id": e.domain_id,
                    "in_domain": e.domain_id in domain_ids,
                    "status": entity_list_status(e, versions),
                    "publish_status": (
                        current.publish_status if current is not None else None
                    ),
                    "version": current.version if current is not None else None,
                    "attribute_count": (
                        len(current.attributes) if current is not None else 0
                    ),
                }
            )

        kept_in_channels = (
            in_scope_channels
            if include_isolated
            else [c for c in in_scope_channels if c.id in connected_channel_ids]
        )
        kept_out_channels = sorted(
            (
                c
                for cid, c in outside_channel_map.items()
                if cid in connected_channel_ids
            ),
            key=lambda c: (c.name, c.id),
        )
        ordered_channels = [*kept_in_channels, *kept_out_channels]

        channels_out: list[dict[str, Any]] = []
        if ordered_channels:
            latest_map = ch_store.latest_versions([c.id for c in ordered_channels])
            for ch in ordered_channels:
                latest = latest_map.get(ch.id)
                eff_trigger = (
                    (latest[2] if latest is not None else None)
                    or ch.published_trigger_type
                    or ch.draft_trigger_type
                )
                channels_out.append(
                    {
                        "id": ch.id,
                        "name": ch.name,
                        "description": ch.description,
                        "active": ch.active,
                        "domain_id": ch.domain_id,
                        "in_domain": ch.domain_id in domain_ids,
                        "effective_trigger_type": eff_trigger,
                        "published_version_number": ch.published_version_number,
                        "draft_ahead": ch.draft_ahead,
                        "failure_streak": ch.failure_streak,
                        "persistently_failing": ch.runs_unhealthy,
                    }
                )

        return {
            "entities": entities_out,
            "channels": channels_out,
            "edges": edges_out,
            "entity_references": entity_references_out,
            "channel_calls": channel_calls_out,
            "isolated_entity_count": isolated_entity_count,
            "isolated_channel_count": isolated_channel_count,
        }

    def build_couplings(
        self,
        user: object,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> list[dict[str, Any]]:
        assert isinstance(user, UserRecord)
        if not include_entities and not include_channels:
            return []

        sees_every = _entity_sees_every_definition(user) if include_entities else False
        can_see_attribute = _reference_visibility(user, sees_every)

        erefs = list_current_reference_attrs() if include_entities else []
        crefs = (
            resolve()
            if (include_entities and include_channels)
            else []
        )
        calls = effective_call_refs() if include_channels else []

        needed_entity_ids: set[str] = set()
        for r in erefs:
            needed_entity_ids.add(r.entity_id)
            needed_entity_ids.add(r.target_entity_id)
        for cr in crefs:
            needed_entity_ids.add(cr.entity_id)

        needed_channel_ids: set[str] = set()
        for cr in crefs:
            needed_channel_ids.add(cr.channel_id)
        for call in calls:
            needed_channel_ids.add(call.channel_id)
            needed_channel_ids.add(call.target_channel_id)

        entity_domain_by_id: dict[str, str] = {}
        if needed_entity_ids:
            candidates = _load_entities_by_ids(needed_entity_ids)
            if not sees_every:
                vis_ids = set(_visible_entity_ids(user, [e.id for e in candidates]))
                candidates = [e for e in candidates if e.id in vis_ids]
            for e in candidates:
                if e.domain_id is not None:
                    entity_domain_by_id[e.id] = e.domain_id

        channel_domain_by_id: dict[str, str] = {}
        if needed_channel_ids:
            ch_map = _load_channels_by_ids(needed_channel_ids)
            for cid, ch in ch_map.items():
                if ch.domain_id is not None:
                    channel_domain_by_id[cid] = ch.domain_id

        counts: dict[tuple[str, str], list[int]] = {}

        def _bump(src_dom: str, tgt_dom: str, idx: int) -> None:
            pair = (src_dom, tgt_dom)
            bucket = counts.get(pair)
            if bucket is None:
                bucket = [0, 0, 0, 0]
                counts[pair] = bucket
            bucket[idx] += 1

        seen_erefs: set[tuple[str, str, str]] = set()
        for r in erefs:
            key = (r.entity_id, r.attribute_name, r.target_entity_id)
            if key in seen_erefs:
                continue
            seen_erefs.add(key)
            src_dom = entity_domain_by_id.get(r.entity_id)
            tgt_dom = entity_domain_by_id.get(r.target_entity_id)
            if src_dom is None or tgt_dom is None or src_dom == tgt_dom:
                continue
            if not can_see_attribute(r.entity_id, r.attribute_name):
                continue
            _bump(src_dom, tgt_dom, 0)

        seen_crefs: set[tuple[str, str, str]] = set()
        for cr in crefs:
            key = (cr.channel_id, cr.entity_id, cr.role)
            if key in seen_crefs:
                continue
            seen_crefs.add(key)
            src_dom = channel_domain_by_id.get(cr.channel_id)
            tgt_dom = entity_domain_by_id.get(cr.entity_id)
            if src_dom is None or tgt_dom is None or src_dom == tgt_dom:
                continue
            if cr.role == "read":
                _bump(src_dom, tgt_dom, 1)
            elif cr.role == "write":
                _bump(src_dom, tgt_dom, 2)

        seen_calls: set[tuple[str, str]] = set()
        for call in calls:
            key = (call.channel_id, call.target_channel_id)
            if key in seen_calls:
                continue
            seen_calls.add(key)
            src_dom = channel_domain_by_id.get(call.channel_id)
            tgt_dom = channel_domain_by_id.get(call.target_channel_id)
            if src_dom is None or tgt_dom is None or src_dom == tgt_dom:
                continue
            _bump(src_dom, tgt_dom, 3)

        return [
            {
                "source_domain_id": src_dom,
                "target_domain_id": tgt_dom,
                "entity_reference_count": bucket[0],
                "channel_read_count": bucket[1],
                "channel_write_count": bucket[2],
                "channel_call_count": bucket[3],
            }
            for (src_dom, tgt_dom), bucket in sorted(counts.items())
        ]

    def _landscape_scope(
        self,
        user: UserRecord,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> tuple[list[Any], list[ChannelSummary], frozenset[str], bool, set[str]]:
        entities = (
            [
                entity
                for entity in get_entity_store().list_all_entities()
                if not is_deprecated(entity)
            ]
            if include_entities
            else []
        )
        channels = (
            get_channel_store().list_channel_summaries() if include_channels else []
        )
        sees_every = include_entities and _entity_sees_every_definition(user)
        entity_ids = [entity.id for entity in entities]
        visible_entity_ids = frozenset(entity_ids)
        if entity_ids and not sees_every:
            visible_entity_ids = _visible_entity_ids(user, entity_ids)
        channel_ids = {channel.id for channel in channels}
        return entities, channels, visible_entity_ids, sees_every, channel_ids

    def build_landscape(
        self,
        user: object,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> tuple[list[LandscapeAsset], list[LandscapeEdge]]:
        assert isinstance(user, UserRecord)
        entities, channels, visible_entity_ids, sees_every, channel_ids = (
            self._landscape_scope(
                user,
                include_entities=include_entities,
                include_channels=include_channels,
            )
        )
        serving_ids = (
            set(get_entity_store().serving_head_ids(visible_entity_ids))
            if visible_entity_ids
            else set()
        )

        assets: list[LandscapeAsset] = [
            {
                "id": entity.id,
                "name": entity.name,
                "description": entity.description,
                "kind": "entity",
                "domain_id": entity.domain_id,
                "status": "serving" if entity.id in serving_ids else "not_serving",
            }
            for entity in entities
            if entity.id in visible_entity_ids
        ]
        assets.extend(
            {
                "id": channel.id,
                "name": channel.name,
                "description": channel.description,
                "kind": "channel",
                "domain_id": channel.domain_id,
                "status": _channel_landscape_status(channel),
            }
            for channel in channels
        )

        # Group each directed pair and kind, retaining one label per contributing
        # attribute name even when several attributes share a display label.
        edge_attributes: dict[tuple[str, str, LandscapeEdgeKind], dict[str, str]] = {}
        if visible_entity_ids:
            can_see_attribute = _reference_visibility(user, sees_every)
            for ref in list_current_reference_attrs():
                if (
                    ref.entity_id in visible_entity_ids
                    and ref.target_entity_id in visible_entity_ids
                    and can_see_attribute(ref.entity_id, ref.attribute_name)
                ):
                    key = (ref.entity_id, ref.target_entity_id, "reference")
                    edge_attributes.setdefault(key, {})[ref.attribute_name] = (
                        ref.attribute_display_name or ref.attribute_name
                    )

        if channel_ids and visible_entity_ids:
            for ref in resolve():
                if (
                    ref.channel_id not in channel_ids
                    or ref.entity_id not in visible_entity_ids
                ):
                    continue
                edge_attributes.setdefault(
                    (ref.channel_id, ref.entity_id, ref.role), {}
                )

        if channel_ids:
            for call in effective_call_refs():
                if (
                    call.channel_id in channel_ids
                    and call.target_channel_id in channel_ids
                ):
                    edge_attributes.setdefault(
                        (call.channel_id, call.target_channel_id, "call"), {}
                    )

        edges: list[LandscapeEdge] = [
            {
                "source": source,
                "target": target,
                "kind": kind,
                "attributes": [label for _, label in sorted(attributes.items())],
            }
            for (source, target, kind), attributes in sorted(edge_attributes.items())
        ]
        return sorted(assets, key=lambda asset: asset["id"]), edges

    def build_landscape_activity(
        self,
        user: object,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> list[LandscapeActivity]:
        assert isinstance(user, UserRecord)
        _entities, _channels, visible_entity_ids, _sees_every, channel_ids = (
            self._landscape_scope(
                user,
                include_entities=include_entities,
                include_channels=include_channels,
            )
        )
        now = utc_now()
        since = now - _LANDSCAPE_ACTIVITY_WINDOW
        visible_ids = sorted(visible_entity_ids)
        calls_7d = (
            get_access_store().count_calls_by_entity(visible_ids, since=since)
            if visible_ids
            else {}
        )
        row_estimates = _latest_row_estimates(visible_ids, now=now)
        activity = (
            get_stats_store().summarize_published_activity(
                frozenset(channel_ids), since=since
            )
            if channel_ids
            else {}
        )
        rows: list[LandscapeActivity] = [
            {
                "id": entity_id,
                "calls_7d": calls_7d.get(entity_id, 0),
                "row_estimate": row_estimates.get(entity_id),
                "runs_7d": 0,
                "rows_written_7d": 0,
            }
            for entity_id in visible_ids
        ]
        rows.extend(
            {
                "id": channel_id,
                "calls_7d": 0,
                "row_estimate": None,
                "runs_7d": activity.get(channel_id, (0, 0))[0],
                "rows_written_7d": activity.get(channel_id, (0, 0))[1],
            }
            for channel_id in channel_ids
        )
        return sorted(rows, key=lambda row: row["id"])


def bind_domain_ports() -> None:
    bind_domain_usage_port(_DomainUsage())
    bind_domain_relations_port(_DomainRelations())
    bind_domain_transfer_port(_DomainTransfer())
