"""ChannelEntityLinks names channels only for a caller who can read them."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from backend.admin.role_store import get_role_store
from backend.admin.roles import create_role
from backend.admin.user_store import UserRecord
from backend.channel.entity_refs import ChannelEntityLinks
from backend.channel.store import (
    ChannelRecord,
    get_channel_store,
    reset_channel_store,
)
from backend.channel.subject_displays import channel_subject_displays
from backend.core.time import utc_now
from backend.entity.channel_links import EntityChannelLinkSummary

INVOICE = "ent_invoice"
PAYMENT = "ent_payment"
IDLE = "ent_idle"


@pytest.fixture
def linked_channels() -> Iterator[None]:
    reset_channel_store()
    now = utc_now()
    store = get_channel_store()
    store.create(
        _channel(
            "ch_sync",
            "Invoice Sync",
            _write("n_write_invoice", INVOICE),
            _write("n_write_invoice_again", INVOICE),
            _write("n_write_payment", PAYMENT),
            now=now,
        )
    )
    store.create(
        _channel(
            "ch_report",
            "Aging Report",
            _read("n_read_invoice", INVOICE),
            now=now,
        )
    )
    yield
    reset_channel_store()


def test_reader_sees_named_links_for_each_entity(linked_channels: None) -> None:
    del linked_channels
    links = ChannelEntityLinks().links_for_entities(
        [INVOICE, PAYMENT, IDLE],
        user=_user(_role("channel_link_reader", ["channel:read"])),
    )

    assert set(links) == {INVOICE, PAYMENT, IDLE}
    assert _pairs(links[INVOICE].writes) == {("ch_sync", "Invoice Sync", False)}
    assert _pairs(links[INVOICE].reads) == {("ch_report", "Aging Report", False)}
    assert links[INVOICE].writer_count == 1
    assert links[INVOICE].reader_count == 1
    assert _pairs(links[PAYMENT].writes) == {("ch_sync", "Invoice Sync", False)}
    assert links[PAYMENT].reads == ()
    assert links[IDLE] == EntityChannelLinkSummary()


def test_caller_without_channel_read_gets_unnamed_targets(linked_channels: None) -> None:
    del linked_channels
    entity_ids = [INVOICE, PAYMENT, IDLE]
    readers = (
        None,
        _user(None),
        _user(_role("channel_link_blind", ["entity:read"])),
    )

    for user in readers:
        links = ChannelEntityLinks().links_for_entities(entity_ids, user=user)
        assert _pairs(links[INVOICE].writes) == {("ch_sync", None, True)}
        assert _pairs(links[INVOICE].reads) == {("ch_report", None, True)}
        assert _pairs(links[PAYMENT].writes) == {("ch_sync", None, True)}
        assert links[PAYMENT].reads == ()
        assert links[IDLE] == EntityChannelLinkSummary()


def test_channel_omitted_from_name_lookup_stays_inaccessible(
    linked_channels: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    del linked_channels

    def _drop_report(channel_ids: list[str]):
        return [
            item
            for item in channel_subject_displays(channel_ids)
            if item.id != "ch_report"
        ]

    monkeypatch.setattr(
        "backend.channel.entity_refs.channel_subject_displays", _drop_report
    )
    links = ChannelEntityLinks().links_for_entities(
        [INVOICE], user=_user(_role("channel_link_reader", ["channel:read"]))
    )

    assert _pairs(links[INVOICE].writes) == {("ch_sync", "Invoice Sync", False)}
    assert _pairs(links[INVOICE].reads) == {("ch_report", None, True)}


def test_empty_entity_ids_return_no_rows() -> None:
    assert ChannelEntityLinks().links_for_entities([], user=None) == {}


def _role(key: str, permissions: list[str]) -> str:
    roles = get_role_store()
    existing = roles.get_by_key(key)
    if existing is not None:
        return existing.id
    return create_role(roles, key=key, name=key, permissions=permissions).id


def _user(role_id: str | None, user_id: str = "usr_channel_links") -> UserRecord:
    return UserRecord(
        id=user_id,
        account=user_id,
        display_name=user_id,
        password_hash=None,
        role_ids=((role_id,) if role_id else ()),
        status="active",
    )


def _pairs(targets: tuple) -> set[tuple[str, str | None, bool]]:
    return {(item.channel_id, item.name, item.inaccessible) for item in targets}


def _channel(channel_id: str, name: str, *nodes: dict, now) -> ChannelRecord:
    return ChannelRecord(
        id=channel_id,
        name=name,
        description=None,
        active=True,
        draft_graph={
            "nodes": [
                {"id": "n_trig", "type": "trigger.manual", "config": {}},
                *nodes,
            ],
            "edges": [],
            "settings": {},
        },
        draft_revision=1,
        draft_updated_at=now,
        created_at=now,
        updated_at=now,
    )


def _write(node_id: str, entity_id: str) -> dict:
    return {"id": node_id, "type": "write.entity", "config": {"entity_id": entity_id}}


def _read(node_id: str, entity_id: str) -> dict:
    return {"id": node_id, "type": "read.entity", "config": {"entity_id": entity_id}}


def test_channel_names_follow_the_bound_principal(linked_channels: None) -> None:
    from backend.admin.principal import Principal, ResourceSurface, principal_context

    user = _user(_role("channel_link_scoped", ["channel:read"]))
    with principal_context(Principal(
        user=user, surface=ResourceSurface.API, credential_kind="oauth_delegated",
        actor_token_id="oat_scoped", effective_permissions=frozenset({"entity:read"}),
    )):
        links = ChannelEntityLinks().links_for_entities([INVOICE], user=user)
    assert _pairs(links[INVOICE].writes) == {("ch_sync", None, True)}
