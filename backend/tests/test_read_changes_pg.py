"""Forward change-log reads and the Read Changes node, on Postgres."""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from backend.admin.system_parameters import (
    is_registry_frozen,
    register_parameters,
    reset_parameter_registry,
)
from backend.admin.user_store import SYSTEM_USER_ID, UserRecord
from backend.channel.nodes.read.changes import NODE_TYPE
from backend.core.config import reset_settings_cache
from backend.core.time import utc_now
from backend.entity.access.records import (
    GrantRecord,
    LadderRecord,
    ProfileRecord,
    RestrictionRecord,
)
from backend.entity.access.seed import ensure_system_grant
from backend.entity.access.store import get_access_store
from backend.tests.entity_access_oracle import rebuild_entity_views
from backend.entity.ids import (
    new_access_grant_id,
    new_access_profile_id,
    new_access_restriction_id,
)
from backend.entity.parameters import ENTITY_PARAMETER_SPECS
from backend.entity.change_log import (
    SOURCE_CHANNEL_RUN,
    SOURCE_GUC,
    SUBJECT_GUC,
    ChangeLogEffective,
    ChangeLogTable,
    delete_entries,
    delete_entries_before,
    ensure_shared_relations,
    install_triggers,
    read_change_log,
    write_effective,
)
from backend.entity.change_order import map_legacy_cursor, read_purge_mark
from backend.entity.changes import (
    ChangePosition,
    capture_bound,
    inspect_change_logs,
    purge_mark,
    recording_enabled,
)
from backend.entity.history.service import read_incremental
from backend.entity.service import live_change_log
from backend.entity.ddl import ENTITY_DATA_SCHEMA, qualified_table
from backend.entity.entity_db import get_entity_engine, reset_entity_engine
from backend.entity.ids import new_entity_id
from backend.entity.lifecycle import PUBLISHED
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_stored,
)
from backend.entity.store import get_entity_store
from backend.entity.table_name import compose_physical_table_name
from backend.entity.table_port import (
    PostgresEntityTablePort,
    bind_entity_table_port,
    reset_entity_table_port,
)
from backend.tests.channel_hooks_fake import FakeHooks
from backend.tests.entity_pg import bootstrapped_entity_database

pytestmark = pytest.mark.integration

_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)

_SKU = AttributeRecord(
    name="sku",
    type="string",
    required=True,
    unique=True,
    business_key=True,
    max_length=32,
    attribute_id="att_sku",
)
_QTY = AttributeRecord(name="qty", type="integer", attribute_id="att_qty")
_PLAIN = AttributeRecord(
    name="sku",
    type="string",
    required=True,
    unique=True,
    max_length=32,
    attribute_id="att_sku",
)
_ITEM = AttributeRecord(
    name="item_code",
    type="string",
    required=True,
    unique=True,
    max_length=32,
    attribute_id="att_sku",
)
_QTY_KEY = AttributeRecord(
    name="qty",
    type="integer",
    business_key=True,
    attribute_id="att_qty",
)
_PARTIAL = {"type": "partial", "keep_first": 1, "keep_last": 1}


def _postgres_available() -> bool:
    try:
        engine = create_engine(_MAINTENANCE_DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def change_log_database():
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")
    with bootstrapped_entity_database(_MAINTENANCE_DATABASE_URL, "refraq_rchg") as urls:
        previous = os.environ.get("ENTITY_DATABASE_URL")
        os.environ["ENTITY_DATABASE_URL"] = urls.owner_url
        reset_settings_cache()
        reset_entity_engine()
        registered_here = not is_registry_frozen()
        if registered_here:
            register_parameters(
                ENTITY_PARAMETER_SPECS, group_order=("entity_access", "entity")
            )
        try:
            yield urls
        finally:
            if registered_here:
                reset_parameter_registry()
            reset_entity_engine()
            if previous is None:
                os.environ.pop("ENTITY_DATABASE_URL", None)
            else:
                os.environ["ENTITY_DATABASE_URL"] = previous
            reset_settings_cache()


def _relation(table: str) -> str:
    return qualified_table(ENTITY_DATA_SCHEMA, table)


def _insert(conn: Connection, table: str, sku: str, qty: int | None = None) -> int:
    row_id = conn.execute(
        text(
            f"INSERT INTO {_relation(table)} (sku, qty) "
            "VALUES (:sku, :qty) RETURNING row_id"
        ),
        {"sku": sku, "qty": qty},
    ).scalar_one()
    return int(row_id)


def _update_qty(conn: Connection, table: str, sku: str, qty: int) -> None:
    conn.execute(
        text(f"UPDATE {_relation(table)} SET qty = :qty WHERE sku = :sku"),
        {"sku": sku, "qty": qty},
    )


def _delete(conn: Connection, table: str, sku: str) -> None:
    conn.execute(
        text(f"DELETE FROM {_relation(table)} WHERE sku = :sku"),
        {"sku": sku},
    )


def _arm(
    engine: Engine,
    *,
    recording: bool = True,
    attributes: list[AttributeRecord] | None = None,
) -> tuple[str, str]:
    entity_id = new_entity_id()
    version_id = uuid.uuid4().hex[:16]
    stem = f"m{uuid.uuid4().hex[:8]}"
    attrs = list(attributes or [_SKU, _QTY])
    table, _comment = compose_physical_table_name(stem, 1, version_id)
    PostgresEntityTablePort().create_physical_table(ENTITY_DATA_SCHEMA, table, attrs)
    now = datetime.now(timezone.utc)
    get_entity_store().create_entity(
        BusinessEntityRecord(
            id=entity_id,
            table_name=stem,
            name="Orders",
            description="",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=version_id,
            entity_id=entity_id,
            version=1,
            attributes=attrs,
            materialized_attributes=[attribute_to_stored(item) for item in attrs],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        ),
    )
    ensure_system_grant(entity_id, attrs)
    rebuild_entity_views(entity_id)
    with engine.begin() as conn:
        ensure_shared_relations(conn)
        write_effective(
            conn,
            ChangeLogEffective(
                entity_id=entity_id,
                recording=recording,
                retention_days=None,
                applied_version_id=version_id,
            ),
        )
        install_triggers(conn, entity_id, [table])
    return entity_id, table


def _table(table: str) -> ChangeLogTable:
    return ChangeLogTable(
        physical_table=_relation(table),
        attributes=(_SKU, _QTY),
        reference_snapshots={},
        business_key="sku",
    )


def test_an_open_transaction_does_not_hide_later_committed_rows(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    held = engine.connect()
    held_tx = held.begin()
    try:
        _insert(held, table, "early")
        with engine.begin() as conn:
            _insert(conn, table, "later")
        bound = capture_bound(entity_id)
        page = read_incremental(entity_id, after=None, bound=bound, limit=100)
        assert [entry.after.values["sku"] for entry in page.events] == ["later"]
        assert page.has_more is False
        held_tx.commit()
    finally:
        held.close()
    frozen = read_incremental(entity_id, after=page.progress, bound=bound, limit=100)
    assert frozen.events == []
    resumed = read_incremental(
        entity_id, after=page.progress, bound=capture_bound(entity_id), limit=100
    )
    assert [entry.after.values["sku"] for entry in resumed.events] == ["early"]
    assert resumed.progress == ChangePosition(commit_seq=2, seq=1)


def test_an_open_write_does_not_block_the_checkpoint_read(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    bind_entity_table_port(PostgresEntityTablePort())
    held = engine.connect()
    held_tx = held.begin()
    try:
        _insert(held, table, "early")
        with engine.begin() as conn:
            _insert(conn, table, "later")
        assert recording_enabled(entity_id) is True
        assert purge_mark(entity_id) is None
        assert live_change_log(entity_id) == (True, None)
        bound = capture_bound(entity_id)
        hidden = read_incremental(entity_id, after=None, bound=bound, limit=100)
        assert [entry.after.values["sku"] for entry in hidden.events] == ["later"]
        assert hidden.has_more is False
        result = NODE_TYPE.execute(_node(entity_id), _hooks(bound))
        assert result.status == "succeeded"
        assert result.output["count"] == 1
        with engine.begin() as conn:
            listed = read_change_log(conn, entity_id, [_table(table)])
        assert [item.after["sku"] for item in listed.items] == ["later"]
        held_tx.commit()
    finally:
        held.close()
        reset_entity_table_port()
    bound = capture_bound(entity_id)
    visible = read_incremental(entity_id, after=None, bound=bound, limit=100)
    assert [entry.after.values["sku"] for entry in visible.events] == ["later", "early"]


def test_a_rolled_back_sequence_does_not_block_the_next_read(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    held = engine.connect()
    held_tx = held.begin()
    try:
        _insert(held, table, "gone")
        held.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        held_tx.rollback()
    finally:
        held.close()
    with engine.begin() as conn:
        _insert(conn, table, "kept")
    page = read_incremental(
        entity_id, after=None, bound=capture_bound(entity_id), limit=100
    )
    assert [entry.after.values["sku"] for entry in page.events] == ["kept"]
    assert page.progress == ChangePosition(commit_seq=1, seq=2)
    with engine.begin() as conn:
        _insert(conn, table, "after")
    page = read_incremental(
        entity_id, after=None, bound=capture_bound(entity_id), limit=100
    )
    assert [entry.after.values["sku"] for entry in page.events] == ["kept", "after"]
    assert [entry.commit_seq for entry in page.events] == [1, 2]


def test_an_open_xid_does_not_hide_a_committed_row(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    held = engine.connect()
    held_tx = held.begin()
    try:
        held.execute(text("SELECT pg_current_xact_id()"))
        with engine.begin() as conn:
            _insert(conn, table, "visible")
        page = read_incremental(
            entity_id, after=None, bound=capture_bound(entity_id), limit=100
        )
        assert [entry.after.values["sku"] for entry in page.events] == ["visible"]
        held_tx.rollback()
    finally:
        held.close()


def test_commit_sequences_are_per_entity(change_log_database) -> None:
    engine = get_entity_engine()
    left_id, left = _arm(engine)
    right_id, right = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, left, "left")
        _insert(conn, right, "right")
    assert capture_bound(left_id) == 1
    assert capture_bound(right_id) == 1
    with engine.begin() as conn:
        _insert(conn, right, "right-again")
    assert capture_bound(left_id) == 1
    assert capture_bound(right_id) == 2


def test_bulk_commit_appends_once_without_updating_entries(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {_relation(table)} (sku) "
                "SELECT i::text FROM generate_series(1, 10000) AS i"
            )
        )
        # Run the deferred trigger while transaction-local stats are still visible.
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        stats = conn.execute(
            text(
                "SELECT n_tup_ins, n_tup_upd FROM pg_stat_xact_user_tables "
                "WHERE relid = 'entity_change_log.entry'::regclass"
            )
        ).one()
        assert tuple(stats) == (10_000, 0)
        commits = conn.execute(
            text(
                "SELECT commit_seq FROM entity_change_log.commit_order "
                "WHERE entity_id = :entity_id"
            ),
            {"entity_id": entity_id},
        ).scalars().all()
        assert commits == [1]
    page = read_incremental(
        entity_id, after=ChangePosition(1, 9_999), bound=capture_bound(entity_id), limit=1
    )
    assert page.progress == ChangePosition(1, 10_000)
    assert page.has_more is False


def test_immediate_constraints_reuse_one_position_for_the_transaction(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "first")
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        _insert(conn, table, "second")
        assert capture_bound(entity_id) == 0
    first, last = ChangePosition(1, 1), ChangePosition(1, 2)
    cursors = {(entity_id, first), (entity_id, last)}
    state = inspect_change_logs([entity_id], cursors=cursors)[entity_id]
    assert state.capture_bound == 1
    assert state.remaining_commits(first) == 1
    assert state.remaining_commits(last) == 0
    page = read_incremental(entity_id, after=first, bound=1, limit=1)
    assert page.progress == last
    assert [event.after.values["sku"] for event in page.events] == ["second"]
    with engine.begin() as conn:
        _insert(conn, table, "third")
    state = inspect_change_logs([entity_id], cursors=cursors)[entity_id]
    assert state.capture_bound == 2
    assert state.remaining_commits(first) == 2
    assert state.remaining_commits(last) == 1


def test_first_bootstrap_numbers_legacy_entries_once_per_entity(change_log_database) -> None:
    # Closing this connection rolls back the simulated pre-commit-sequence layout.
    with get_entity_engine().connect() as conn:
        conn.exec_driver_sql(
            "DROP TRIGGER change_log_note_commit ON entity_change_log.entry"
        )
        conn.exec_driver_sql("ALTER TABLE entity_change_log.entry DROP COLUMN commit_seq")
        conn.exec_driver_sql(
            "INSERT INTO entity_change_log.entry "
            "(entity_id, physical_table, operation, seq, occurred_at, image, xact) "
            "SELECT entity_id, 'p', 'insert', seq, now(), '{}'::jsonb, xid::xid8 "
            "FROM (VALUES ('old_a', 1, '12'), ('old_a', 3, '11'), "
            "             ('old_a', 2, '11'), ('old_b', 7, '12')) AS v(entity_id, seq, xid)"
        )
        ensure_shared_relations(conn)
        positions = text(
            "SELECT entity_id, seq, commit_seq, ctid::text FROM entity_change_log.entry "
            "WHERE entity_id IN ('old_a', 'old_b') ORDER BY entity_id, commit_seq"
        )
        numbered = conn.execute(positions).all()
        assert [row[:3] for row in numbered] == [
            ("old_a", 2, 1), ("old_a", 3, 2), ("old_a", 1, 3), ("old_b", 7, 1)
        ]
        ensure_shared_relations(conn)
        assert conn.execute(positions).all() == numbered


def test_legacy_checkpoint_resumes_across_upgrade_without_rewriting_entries(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    params = {"entity_id": entity_id}
    versions = text(
        "SELECT seq, commit_seq, xmin::text FROM entity_change_log.entry "
        "WHERE entity_id = :entity_id ORDER BY seq"
    )
    with engine.begin() as conn:
        _insert(conn, table, "legacy-1")
        _insert(conn, table, "legacy-2")
    with engine.begin() as conn:
        # Recreate the old layout: two inline positions for one transaction.
        conn.execute(
            text(
                "DELETE FROM entity_change_log.commit_order "
                "WHERE entity_id = :entity_id"
            ),
            params,
        )
        conn.execute(
            text(
                "UPDATE entity_change_log.entry SET commit_seq = seq "
                "WHERE entity_id = :entity_id"
            ),
            params,
        )
        conn.execute(
            text(
                "UPDATE entity_change_log.commit_counter SET last_seq = 2 "
                "WHERE entity_id = :entity_id"
            ),
            params,
        )
        legacy = conn.execute(versions, params).all()
    with engine.begin() as conn:
        ensure_shared_relations(conn)
    assert capture_bound(entity_id) == 2
    with engine.begin() as conn:
        _insert(conn, table, "mapped-1")
        _insert(conn, table, "mapped-2")
    with engine.begin() as conn:
        before = conn.execute(versions, params).all()
        assert before[:2] == legacy
        assert [row.commit_seq for row in before] == [1, 2, None, None]
        ensure_shared_relations(conn)
        assert conn.execute(versions, params).all() == before
    bound = capture_bound(entity_id)
    assert bound == 3
    page = read_incremental(entity_id, after=ChangePosition(1, 1), bound=bound, limit=2)
    assert [(e.commit_seq, e.sequence) for e in page.events] == [(2, 2), (3, 3)]
    assert page.has_more is True
    tail = read_incremental(entity_id, after=page.progress, bound=bound, limit=2)
    assert [(e.commit_seq, e.sequence) for e in tail.events] == [(3, 4)]
    assert tail.has_more is False
    with engine.begin() as conn:
        delete_entries(conn, entity_id)
        assert read_purge_mark(conn, entity_id) == (3, 4)


def test_partial_retention_preserves_the_commit_until_its_last_entry_is_deleted(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "expired")
        _insert(conn, table, "retained")
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE entity_change_log.entry "
                "SET occurred_at = transaction_timestamp() - interval '2 days' "
                "WHERE entity_id = :entity_id AND seq = 1"
            ),
            {"entity_id": entity_id},
        )
        delete_entries_before(conn, entity_id, utc_now() - timedelta(days=1))
        assert read_purge_mark(conn, entity_id) == (1, 1)
    page = read_incremental(
        entity_id, after=ChangePosition(1, 1), bound=capture_bound(entity_id), limit=1
    )
    assert page.progress == ChangePosition(1, 2)
    assert [event.after.values["sku"] for event in page.events] == ["retained"]
    with engine.begin() as conn:
        delete_entries(conn, entity_id)
        assert read_purge_mark(conn, entity_id) == (1, 2)
        assert conn.execute(
            text("SELECT 1 FROM entity_change_log.commit_order WHERE entity_id = :entity_id"),
            {"entity_id": entity_id},
        ).first() is None
    assert capture_bound(entity_id) == 0
    with engine.begin() as conn:
        _insert(conn, table, "new")
    assert capture_bound(entity_id) == 2


def test_inspect_change_logs_matches_capture_bound_across_empty_and_purged_entities(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    empty_id, _empty = _arm(engine)
    active_id, active = _arm(engine)
    purged_id, purged = _arm(engine)

    with engine.begin() as conn:
        _insert(conn, active, "a1")
    with engine.begin() as conn:
        _insert(conn, active, "a2")
    with engine.begin() as conn:
        _insert(conn, purged, "p1")
    with engine.begin() as conn:
        cutoff = conn.execute(text("SELECT transaction_timestamp()")).scalar_one()
        _insert(conn, purged, "p2")
    with engine.begin() as conn:
        delete_entries_before(conn, purged_id, cutoff)

    inspected = inspect_change_logs([empty_id, active_id, purged_id])
    assert inspected[empty_id].capture_bound == capture_bound(empty_id) == 0
    assert inspected[active_id].capture_bound == capture_bound(active_id) == 2
    assert inspected[purged_id].capture_bound == capture_bound(purged_id) == 2
    assert inspected[purged_id].purge_mark == ChangePosition(commit_seq=1, seq=1)


def test_a_legacy_cursor_maps_onto_the_commit_sequence(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "old")
    with engine.begin() as conn:
        _insert(conn, table, "new")
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT xact::text::bigint, seq "
                "FROM entity_change_log.entry "
                "WHERE entity_id = :entity_id ORDER BY seq"
            ),
            {"entity_id": entity_id},
        ).all()
        kept = map_legacy_cursor(conn, entity_id, int(rows[1][0]), int(rows[1][1]))
        assert kept == (2, 2)
        delete_entries(conn, entity_id)
        behind = map_legacy_cursor(conn, entity_id, int(rows[0][0]), int(rows[0][1]))
        same = map_legacy_cursor(conn, entity_id, int(rows[1][0]), int(rows[1][1]))
        mark = read_purge_mark(conn, entity_id)
    assert mark == (2, 2)
    assert same == mark
    assert behind < mark


def test_purge_mark_records_the_greatest_deleted_position(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "old")
    with engine.begin() as conn:
        _insert(conn, table, "new")
    with engine.begin() as conn:
        delete_entries_before(conn, entity_id, utc_now() - timedelta(days=1))
        assert read_purge_mark(conn, entity_id) is None
        delete_entries(conn, entity_id)
        assert read_purge_mark(conn, entity_id) == (2, 2)
        delete_entries_before(conn, entity_id, utc_now() + timedelta(days=1))
        assert read_purge_mark(conn, entity_id) == (2, 2)


def _node(entity_id: str, **config: object) -> dict[str, object]:
    body = {"entity_id": entity_id, "limit": 1000, "shape": "entries"}
    body.update(config)
    return {"id": "nd_read", "type": "read.changes", "config": body}


def _hooks(bound: int) -> FakeHooks:
    hooks = FakeHooks(run_id="run_1", channel_id="chn_1")
    hooks.checkpoints.bound_value = bound
    return hooks


def test_read_changes_pages_and_folds_one_execution(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        so001 = _insert(conn, table, "SO001")
        _update_qty(conn, table, "SO001", 2)
        _insert(conn, table, "SO002")
        _delete(conn, table, "SO002")
    bound = capture_bound(entity_id)
    hooks = _hooks(bound)
    hooks.user = UserRecord(
        id="usr_not_the_reader",
        account="outsider",
        display_name="Outsider",
        password_hash=None,
        role_ids=(),
        status="active",
        identity_source="local",
    )
    first = NODE_TYPE.execute(_node(entity_id, limit=1), hooks)
    assert first.status == "succeeded"
    assert first.output["has_more"] is True
    assert first.output["count"] == 1
    opened = first.output["entries"][0]
    assert opened["operation"] == "insert"
    assert opened["before"] == {"state": "absent"}
    assert opened["after"]["state"] == "visible"
    assert opened["after"]["values"]["sku"] == "SO001"
    assert opened["after"]["values"]["row_id"] == so001
    assert opened["version_number"] == 1
    assert table in opened["physical_table"]
    assert "business_key" not in opened
    assert "row_id" not in opened
    second = NODE_TYPE.execute(_node(entity_id, limit=10), hooks)
    assert second.output["has_more"] is False
    assert [item["operation"] for item in second.output["entries"]] == [
        "update",
        "insert",
        "delete",
    ]
    net = NODE_TYPE.execute(_node(entity_id, shape="net", limit=10), hooks)
    # The same hooks already proposed past the page, so this execution sees nothing.
    assert net.output["entries"] == []
    assert net.output["last_sequence"] is None
    fresh = _hooks(bound)
    folded = NODE_TYPE.execute(_node(entity_id, shape="net"), fresh)
    assert folded.status == "succeeded"
    assert folded.output["count"] == 1
    kept = folded.output["entries"][0]
    assert kept["operation"] == "insert"
    assert kept["business_key"] == "SO001"
    assert kept["before"] == {"state": "absent"}
    assert kept["after"]["state"] == "visible"
    assert kept["after"]["values"]["sku"] == "SO001"
    assert kept["after"]["values"]["qty"] == 2
    assert kept["after"]["values"]["row_id"] == so001
    assert kept["first_sequence"] != kept["last_sequence"]
    again = NODE_TYPE.execute(_node(entity_id, shape="net"), fresh)
    assert again.output["entries"] == []
    assert again.output["last_sequence"] is None


def test_source_filter_hides_rows_without_leaving_them_behind(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "user-row")
        conn.execute(
            text("SELECT set_config(:name, :value, true)"),
            {"name": SOURCE_GUC, "value": SOURCE_CHANNEL_RUN},
        )
        conn.execute(
            text("SELECT set_config(:name, :value, true)"),
            {"name": SUBJECT_GUC, "value": "run_9"},
        )
        _insert(conn, table, "channel-row")
    hooks = _hooks(capture_bound(entity_id))
    node = _node(entity_id, sources=["channel_run"], limit=1)
    filtered = NODE_TYPE.execute(node, hooks)
    assert filtered.status == "succeeded"
    assert filtered.output["entries"] == []
    assert filtered.output["has_more"] is True
    assert hooks.checkpoints.proposed("nd_read", entity_id) == ChangePosition(
        commit_seq=1, seq=1
    )
    result = NODE_TYPE.execute(node, hooks)
    assert result.status == "succeeded"
    assert [
        item["after"]["values"]["sku"] for item in result.output["entries"]
    ] == ["channel-row"]
    assert result.output["last_sequence"] == result.output["entries"][0]["sequence"]
    again = NODE_TYPE.execute(_node(entity_id, sources=["channel_run"]), hooks)
    assert again.output["entries"] == []
    assert again.output["has_more"] is False


def test_recording_off_and_an_invalid_cursor(change_log_database) -> None:
    engine = get_entity_engine()
    quiet_id, _table = _arm(engine, recording=False)
    off = NODE_TYPE.execute(_node(quiet_id), _hooks(1))
    assert off.status == "failed"
    assert off.error_code == "CHANNEL_CHANGE_LOG_OFF"

    entity_id, table = _arm(engine)
    with engine.begin() as conn:
        _insert(conn, table, "kept")
        _insert(conn, table, "dropped")
    with engine.begin() as conn:
        delete_entries_before(conn, entity_id, utc_now() + timedelta(days=1))
    hooks = _hooks(capture_bound(entity_id))
    hooks.checkpoints.durable_positions[("nd_read", entity_id)] = ChangePosition(
        commit_seq=1, seq=1
    )
    invalid = NODE_TYPE.execute(_node(entity_id), hooks)
    assert invalid.status == "failed"
    assert invalid.error_code == "CHANNEL_CHECKPOINT_INVALID"

    hooks.ignore_checkpoints = True
    recovered = NODE_TYPE.execute(_node(entity_id), hooks)
    assert recovered.status == "succeeded"
    assert recovered.output["entries"] == []
    assert recovered.output["last_sequence"] is None


def _restrict(
    entity_id: str,
    *,
    row_rule: dict[str, object] | None = None,
    deny_columns: list[str] | None = None,
) -> None:
    now = utc_now()
    store = get_access_store()
    store.insert_restriction(
        RestrictionRecord(
            id=new_access_restriction_id(),
            entity_id=entity_id,
            applies_to={"mode": "all"},
            row_rule=row_rule,
            deny_columns=list(deny_columns or []),
            ceilings=[],
            actions=["read"],
            created_at=now,
            updated_at=now,
        )
    )
    store.set_revision(entity_id, store.revision(entity_id) + 1)
    rebuild_entity_views(entity_id)


def _mask_ladder(entity_id: str) -> None:
    now = utc_now()
    store = get_access_store()
    store.save_ladder(
        LadderRecord(
            entity_id=entity_id,
            attribute_id="att_sku",
            levels=[
                {"key": "clear", "mode": "clear"},
                {"key": "masked", "mode": _PARTIAL},
            ],
            updated_at=now,
        )
    )
    store.set_revision(entity_id, store.revision(entity_id) + 1)


def _system_row_rule(entity_id: str, row_rule: dict[str, object] | None) -> None:
    now = utc_now()
    store = get_access_store()
    for grant in store.grants(entity_id):
        if grant.subject_type == "user" and grant.subject_id == SYSTEM_USER_ID:
            store.update_grant(replace(grant, row_rule=row_rule, updated_at=now))
    store.set_revision(entity_id, store.revision(entity_id) + 1)


def _mask_grant(entity_id: str, row_rule: dict[str, object] | None) -> None:
    now = utc_now()
    store = get_access_store()
    profile_id = new_access_profile_id()
    store.insert_profile(
        ProfileRecord(
            id=profile_id,
            entity_id=entity_id,
            key="sku_masked",
            name="SKU masked",
            description=None,
            columns=[
                {"attribute_id": "att_sku", "level": "masked"},
                {"attribute_id": "att_qty", "level": "clear"},
            ],
            created_at=now,
            updated_at=now,
        )
    )
    store.insert_grant(
        GrantRecord(
            id=new_access_grant_id(),
            entity_id=entity_id,
            subject_type="user",
            subject_id=SYSTEM_USER_ID,
            profile_id=profile_id,
            row_rule=row_rule,
            actions=["read"],
            status="active",
            valid_until=None,
            created_at=now,
            updated_at=now,
        )
    )
    store.set_revision(entity_id, store.revision(entity_id) + 1)
    rebuild_entity_views(entity_id)


def _publish_successor(entity_id: str, attributes: list[AttributeRecord]) -> None:
    entity = get_entity_store().get_entity(entity_id)
    assert entity is not None
    version_id = uuid.uuid4().hex[:16]
    now = datetime.now(timezone.utc)
    table, _comment = compose_physical_table_name(entity.table_name, 2, version_id)
    PostgresEntityTablePort().create_physical_table(ENTITY_DATA_SCHEMA, table, attributes)
    get_entity_store().create_version(
        EntityVersionRecord(
            id=version_id,
            entity_id=entity_id,
            version=2,
            attributes=attributes,
            materialized_attributes=[attribute_to_stored(item) for item in attributes],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        )
    )
    ensure_system_grant(entity_id, attributes)
    rebuild_entity_views(entity_id)


def test_an_unreadable_event_advances_without_becoming_output(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _restrict(entity_id, row_rule={"eq": {"attr": "att_qty", "value": 9}})
    with engine.begin() as conn:
        _insert(conn, table, "hidden", qty=1)
        _insert(conn, table, "shown", qty=9)
    hooks = _hooks(capture_bound(entity_id))
    hidden = NODE_TYPE.execute(_node(entity_id, limit=1), hooks)
    assert hidden.status == "succeeded"
    assert hidden.output["entries"] == []
    assert hidden.output["count"] == 0
    assert hidden.output["has_more"] is True
    assert isinstance(hidden.output["last_sequence"], int)
    shown = NODE_TYPE.execute(_node(entity_id, limit=1), hooks)
    assert shown.output["count"] == 1
    assert shown.output["entries"][0]["after"]["values"]["sku"] == "shown"
    assert shown.output["entries"][0]["after"]["values"]["qty"] == 9
    assert shown.output["has_more"] is False


def test_an_equal_projected_update_is_still_emitted(change_log_database) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _restrict(entity_id, deny_columns=["att_qty"])
    with engine.begin() as conn:
        _insert(conn, table, "EQ", qty=1)
        _update_qty(conn, table, "EQ", 5)
    result = NODE_TYPE.execute(_node(entity_id), _hooks(capture_bound(entity_id)))
    assert result.status == "succeeded"
    update = next(item for item in result.output["entries"] if item["operation"] == "update")
    assert update["before"]["state"] == "visible"
    assert update["after"]["state"] == "visible"
    assert update["before"]["values"] == update["after"]["values"]
    assert update["after"]["values"]["sku"] == "EQ"
    assert "qty" not in update["after"]["values"]


def test_net_grouping_fails_when_the_business_key_is_outside_the_shape(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _restrict(entity_id, deny_columns=["att_sku"])
    with engine.begin() as conn:
        _insert(conn, table, "HIDDEN", qty=1)
    hooks = _hooks(capture_bound(entity_id))
    failed = NODE_TYPE.execute(_node(entity_id, shape="net"), hooks)
    assert failed.status == "failed"
    assert failed.error_code == "CHANNEL_CHANGE_LOG_GROUPING_UNSAFE"
    assert failed.error_message == "Net grouping has no clear projected identity."
    seen = NODE_TYPE.execute(_node(entity_id, shape="entries"), hooks)
    assert seen.status == "succeeded"
    assert seen.output["count"] == 1
    assert "sku" not in seen.output["entries"][0]["after"]["values"]


def test_net_grouping_uses_row_id_when_the_head_declares_no_business_key(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine, attributes=[_PLAIN, _QTY])
    with engine.begin() as conn:
        kept = _insert(conn, table, "KEEP")
        _update_qty(conn, table, "KEEP", 2)
        _insert(conn, table, "GONE")
        _delete(conn, table, "GONE")
    result = NODE_TYPE.execute(
        _node(entity_id, shape="net"),
        _hooks(capture_bound(entity_id)),
    )
    assert result.status == "succeeded"
    assert result.output["count"] == 1
    item = result.output["entries"][0]
    assert item["operation"] == "insert"
    assert item["business_key"] is None
    assert item["row_id"] == kept
    assert item["before"] == {"state": "absent"}
    assert item["after"]["values"]["sku"] == "KEEP"
    assert item["after"]["values"]["qty"] == 2
    assert item["after"]["values"]["row_id"] == kept


def test_net_grouping_fails_when_the_business_key_is_masked(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _mask_ladder(entity_id)
    _system_row_rule(entity_id, {"eq": {"attr": "att_qty", "value": 9}})
    _mask_grant(entity_id, {"eq": {"attr": "att_qty", "value": 1}})
    with engine.begin() as conn:
        _insert(conn, table, "abcdef", qty=1)
    hooks = _hooks(capture_bound(entity_id))
    failed = NODE_TYPE.execute(_node(entity_id, shape="net"), hooks)
    assert failed.status == "failed"
    assert failed.error_code == "CHANNEL_CHANGE_LOG_GROUPING_UNSAFE"
    assert failed.error_message == "Net grouping has no clear projected identity."
    seen = NODE_TYPE.execute(_node(entity_id, shape="entries"), hooks)
    assert seen.status == "succeeded"
    assert seen.output["count"] == 1
    values = seen.output["entries"][0]["after"]["values"]
    assert values["sku"] == "a****f"
    assert set(values) <= {"row_id", "sku", "qty", "__withheld"}


def test_a_clear_grant_keeps_the_business_key_when_another_grant_masks(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _mask_ladder(entity_id)
    _mask_grant(entity_id, None)
    with engine.begin() as conn:
        _insert(conn, table, "abcdef", qty=1)
    result = NODE_TYPE.execute(
        _node(entity_id, shape="net"),
        _hooks(capture_bound(entity_id)),
    )
    assert result.status == "succeeded"
    assert result.output["count"] == 1
    item = result.output["entries"][0]
    assert item["business_key"] == "abcdef"
    assert item["after"]["values"]["sku"] == "abcdef"


def test_net_grouping_uses_the_version_key_when_the_head_key_differs(
    change_log_database,
) -> None:
    engine = get_entity_engine()
    entity_id, table = _arm(engine)
    _publish_successor(entity_id, [_ITEM, _QTY_KEY])
    with engine.begin() as conn:
        _insert(conn, table, "ALPHA", qty=1)
        _insert(conn, table, "BETA", qty=1)
    result = NODE_TYPE.execute(
        _node(entity_id, shape="net"),
        _hooks(capture_bound(entity_id)),
    )
    assert result.status == "succeeded"
    assert result.output["count"] == 2
    keys = {item["business_key"] for item in result.output["entries"]}
    assert keys == {"ALPHA", "BETA"}
    for item in result.output["entries"]:
        assert item["operation"] == "insert"
        assert item["after"]["values"]["item_code"] == item["business_key"]
        assert "sku" not in item["after"]["values"]
