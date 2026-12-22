"""Channel entity references: SQL projection, binding, cadence, and disposal."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.channel.entity_refs import (
    ChannelEntityLinks,
    project_graph,
    resolve,
)
from backend.channel.schedules import schedule_key_for
from backend.channel.service import list_channels
from backend.channel.store import ChannelRecord, get_channel_store
from backend.channel.write_targets import incompatible_writers
from backend.core.time import utc_now
from backend.entity import channel_links as channel_link_port
from backend.entity.channel_links import bind_channel_link_port, guard_entity_disposal
from backend.entity.errors import EntityInUse
from backend.entity.heads import (
    resolve_entity_ids_by_table_names,
    resolve_relation_names_by_entity_ids,
)
from backend.entity.monitoring.pillars import PillarContext, _read_freshness, _read_lineage
from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
from backend.entity.store import get_entity_store
from backend.entity.table_name import compose_physical_table_name
from backend.worker.schedules import ScheduledTaskRecord, get_schedule_store


def _graph(*nodes: dict) -> dict:
    return {"nodes": list(nodes), "edges": []}


def _sql_node(
    sql: str,
    *,
    node_type: str = "read.sql",
    kind: str = "entity",
    datasets: dict | None = None,
) -> dict:
    config: dict = {"source": {"kind": kind}, "sql": sql}
    if datasets is not None:
        config["datasets"] = datasets
    return {"id": "sql", "type": node_type, "config": config}


def _explicit(node_type: str, entity_id: str) -> dict:
    return {
        "id": node_type,
        "type": node_type,
        "config": {"entity_id": entity_id},
    }


def _pairs(sql: str, **kwargs) -> set[tuple[str, str]]:
    return set(project_graph(_graph(_sql_node(sql, **kwargs))).sql)


def _channel(channel_id: str, graph: dict) -> ChannelRecord:
    now = utc_now()
    return get_channel_store().create(
        ChannelRecord(
            id=channel_id,
            name=channel_id,
            description=None,
            active=False,
            draft_graph=graph,
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )


def _entity(
    entity_id: str,
    table_name: str,
    *,
    version_id: str | None = None,
    publish_status: str = "unpublished",
    materialized: list | None = None,
    deprecated: bool = False,
) -> tuple[BusinessEntityRecord, EntityVersionRecord]:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    entity = BusinessEntityRecord(
        id=entity_id,
        table_name=table_name,
        name=table_name,
        description="",
        deprecated_at=now if deprecated else None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=version_id or f"ver_{entity_id}",
        entity_id=entity_id,
        version=1,
        attributes=[],
        materialized_attributes=list(materialized or []),
        publish_status=publish_status,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    return get_entity_store().create_entity(entity, version)


def test_project_graph_classifies_entity_database_sql() -> None:
    assert _pairs("SELECT * FROM orders o JOIN customers c ON o.id = c.id") == {
        ("orders", "read"),
        ("customers", "read"),
    }
    assert _pairs("SELECT * FROM (SELECT * FROM orders) s") == {("orders", "read")}
    assert _pairs("SELECT * FROM orders UNION SELECT * FROM customers") == {
        ("orders", "read"),
        ("customers", "read"),
    }
    assert _pairs('SELECT * FROM entity_data."Orders"') == {("Orders", "read")}
    assert _pairs("SELECT * FROM Orders") == {("orders", "read")}
    assert _pairs("SELECT * FROM entity_data.orders") == {("orders", "read")}
    assert _pairs("SELECT * FROM source_mirror.orders") == set()
    assert _pairs("SELECT * FROM public.orders") == set()
    assert _pairs(
        "INSERT INTO orders (id) SELECT id FROM customers"
    ) == {("orders", "write"), ("customers", "read")}
    assert ("orders", "write") in _pairs(
        "INSERT INTO orders (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )
    assert _pairs(
        "UPDATE orders SET name = customers.name FROM customers WHERE orders.id = customers.id"
    ) == {("orders", "write"), ("customers", "read")}
    assert _pairs(
        "DELETE FROM orders USING customers WHERE orders.id = customers.id"
    ) == {("orders", "write"), ("customers", "read")}
    assert _pairs(
        "MERGE INTO orders USING customers ON orders.id = customers.id "
        "WHEN MATCHED THEN DELETE"
    ) == {("orders", "write"), ("customers", "read")}
    assert _pairs("TRUNCATE orders, customers") == {
        ("orders", "write"),
        ("customers", "write"),
    }
    assert _pairs(
        "WITH moved AS (INSERT INTO orders (id) VALUES (1) RETURNING id) "
        "SELECT id FROM moved"
    ) == {("orders", "write")}
    assert _pairs(
        "WITH gone AS (DELETE FROM orders WHERE id = 1 RETURNING id) "
        "SELECT id FROM gone"
    ) == {("orders", "write")}
    assert _pairs(
        "UPDATE orders SET name = customers.name FROM customers "
        "WHERE orders.id = customers.id RETURNING orders.id"
    ) == {("orders", "write"), ("customers", "read")}
    assert _pairs(
        "INSERT INTO orders (id) SELECT id FROM customers",
        node_type="volume.dataset_query",
    ) == {("customers", "read")}
    assert _pairs("WITH recent AS (SELECT * FROM orders) SELECT * FROM recent") == {
        ("orders", "read")
    }
    assert _pairs(
        "WITH orders AS (SELECT id FROM orders) SELECT id FROM orders"
    ) == {("orders", "read")}
    assert _pairs(
        "WITH RECURSIVE orders AS (SELECT id FROM orders) SELECT id FROM orders"
    ) == set()
    assert _pairs(
        "SELECT * FROM staging JOIN orders ON true",
        datasets={"Staging": {"node_id": "n", "port": "main"}},
    ) == {("orders", "read")}
    assert _pairs("SELECT * FROM orders WHERE id = %s AND code = %(code)s") == {
        ("orders", "read")
    }
    assert _pairs("SELECT * FROM orders WHERE id = {{ value }}") == {("orders", "read")}
    assert _pairs("SELECT * FROM orders {{ extra }}") == {("orders", "read")}
    assert _pairs("SELECT * FROM {{ tbl }}") == set()
    assert _pairs("SELECT * FROM orders -- JOIN customers\n") == {("orders", "read")}
    assert _pairs("SELECT * FROM orders /* JOIN customers */") == {("orders", "read")}
    assert _pairs("SELECT $q${{ tbl }}$q$ FROM orders") == {("orders", "read")}
    assert _pairs("SELEC * FROM orders") == set()
    assert _pairs("SELECT * FROM orders", kind="source") == set()

    mixed = project_graph(
        _graph(
            _explicit("write.entity", "ent_w"),
            _explicit("read.entity", "ent_r"),
            _sql_node("SELECT * FROM orders"),
        )
    )
    assert mixed.explicit == {("ent_w", "write"), ("ent_r", "read")}
    assert mixed.sql == {("orders", "read")}


def test_resolve_binds_sql_names_to_the_entity_that_exists_now() -> None:
    _channel("ch_sql", _graph(_sql_node("SELECT * FROM orders")))
    assert resolve(channel_ids=["ch_sql"]) == []

    entity, _version = _entity("ent_orders", "orders")
    edges = resolve(channel_ids=["ch_sql"])
    assert [(edge.entity_id, edge.role, edge.source, edge.scope) for edge in edges] == [
        ("ent_orders", "read", "sql", "draft")
    ]

    get_entity_store().delete_entity(entity.id)
    assert resolve(channel_ids=["ch_sql"]) == []

    _entity("ent_orders_2", "orders")
    rebound = resolve(entity_ids=["ent_orders_2"])
    assert [(edge.entity_id, edge.source) for edge in rebound] == [
        ("ent_orders_2", "sql")
    ]

    explicit = _channel(
        "ch_explicit",
        _graph(_explicit("write.entity", "ent_gone"), _sql_node("SELECT * FROM missing")),
    )
    assert explicit.id == "ch_explicit"
    kept = resolve(channel_ids=["ch_explicit"])
    assert [(edge.entity_id, edge.source) for edge in kept] == [("ent_gone", "explicit")]


def test_physical_version_names_bind_only_when_they_match_the_version() -> None:
    version_id = "abcdef0123456789"
    entity, version = _entity(
        "ent_phys",
        "orders",
        version_id=version_id,
        publish_status="published",
        materialized=[{"name": "id"}],
    )
    physical, _comment = compose_physical_table_name(
        entity.table_name, version.version, version.id
    )
    _channel("ch_phys", _graph(_sql_node(f"SELECT * FROM {physical}")))
    assert resolve_entity_ids_by_table_names([physical, entity.table_name]) == {
        physical: entity.id,
        entity.table_name: entity.id,
    }
    assert resolve(channel_ids=["ch_phys"])[0].entity_id == entity.id
    wrong = f"orders__v2__{version_id}"
    assert wrong not in resolve_entity_ids_by_table_names([wrong])
    names = resolve_relation_names_by_entity_ids([entity.id])[entity.id]
    assert entity.table_name in names
    assert physical in names


def test_effective_scope_filters_both_projections() -> None:
    store = get_channel_store()
    created = _channel("ch_scope", _graph(_sql_node("SELECT * FROM orders")))
    now = utc_now()
    store.publish_version(
        created.id,
        draft_revision=created.draft_revision,
        published_at=now,
        published_by_user_id="usr_1",
    )
    store.replace_draft(
        created.id,
        base_revision=created.draft_revision,
        graph=_graph(_sql_node("SELECT * FROM customers")),
        now=now,
    )
    _entity("ent_orders", "orders")
    _entity("ent_customers", "customers")

    effective = resolve(channel_ids=["ch_scope"])
    assert [(edge.entity_id, edge.scope) for edge in effective] == [
        ("ent_orders", "published")
    ]
    assert resolve(channel_ids=["ch_scope"], scope="draft")[0].entity_id == "ent_customers"

    orders, _total = list_channels(
        q=None, active=None, entity_id="ent_orders", limit=50, offset=0
    )
    customers, _ignored = list_channels(
        q=None, active=None, entity_id="ent_customers", limit=50, offset=0
    )
    assert [row.id for row, _latest in orders] == ["ch_scope"]
    assert customers == []

    both = _channel(
        "ch_both",
        _graph(
            _explicit("write.entity", "ent_orders"),
            _sql_node("INSERT INTO orders (id) VALUES (1)"),
        ),
    )
    assert both.id == "ch_both"
    preferred = resolve(channel_ids=["ch_both"], entity_ids=["ent_orders"])
    assert [(edge.role, edge.source) for edge in preferred] == [("write", "explicit")]


def test_sql_only_writes_do_not_set_freshness_cadence() -> None:
    _entity("ent_orders", "orders")
    explicit = _channel("ch_writer", _graph(_explicit("write.entity", "ent_orders")))
    sql_writer = _channel(
        "ch_sql_writer",
        _graph(_sql_node("INSERT INTO orders (id) VALUES (1)")),
    )
    now = utc_now()
    for channel_id in (explicit.id, sql_writer.id):
        get_schedule_store().upsert(
            ScheduledTaskRecord(
                id=f"sched_{channel_id}",
                key=schedule_key_for(channel_id),
                name=channel_id,
                enabled=True,
                interval_seconds=3600,
                cron=None,
                task_name="channel_run",
                created_at=now,
                updated_at=now,
            )
        )
    summary = ChannelEntityLinks().links_for_entities(["ent_orders"], user=None)[
        "ent_orders"
    ]
    by_channel = {target.channel_id: target for target in summary.writes}
    assert by_channel["ch_writer"].sql_only is False
    assert by_channel["ch_writer"].schedule_interval_seconds == 3600
    assert by_channel["ch_sql_writer"].sql_only is True
    assert by_channel["ch_sql_writer"].schedule_interval_seconds is None

    ctx = PillarContext(
        now=now,
        entities=[get_entity_store().get_entity("ent_orders")],
        versions_by_entity={},
        current_by_entity={},
        pending_view_ids=set(),
        p95_by_entity_ms={},
        last_write_ok_by_entity={},
        channel_links={"ent_orders": summary},
        volumes_by_entity={},
        inbound_refs_by_entity={},
        counts_by_entity={},
    )
    freshness = _read_freshness(ctx)["ent_orders"]
    lineage = _read_lineage(ctx)["ent_orders"]
    assert freshness.reason_code == "NEVER_WRITTEN"
    assert lineage.detail["writers"] == 2
    assert lineage.status == "healthy"


def test_disposal_uses_explicit_links_for_delete_and_any_link_for_drop() -> None:
    entity, version = _entity("ent_orders", "orders")
    _channel("ch_sql", _graph(_sql_node("SELECT * FROM orders")))
    previous = channel_link_port._port
    bind_channel_link_port(ChannelEntityLinks())
    try:
        guard_entity_disposal(entity, [version], mode="delete")
        _channel("ch_named", _graph(_explicit("read.entity", entity.id)))
        with pytest.raises(EntityInUse):
            guard_entity_disposal(entity, [version], mode="delete")
    finally:
        bind_channel_link_port(previous)

    live, live_version = _entity(
        "ent_live",
        "live_orders",
        version_id="abcdef0123456789",
        publish_status="published",
        materialized=[{"name": "id"}],
        deprecated=True,
    )
    _channel("ch_drop", _graph(_sql_node("SELECT * FROM live_orders")))
    previous = channel_link_port._port
    bind_channel_link_port(ChannelEntityLinks())
    try:
        with pytest.raises(EntityInUse):
            guard_entity_disposal(
                live, [live_version], mode="drop", version_id=live_version.id
            )
    finally:
        bind_channel_link_port(previous)


def test_incompatible_writers_ignores_sql_only_channels() -> None:
    _channel(
        "ch_sql_only",
        _graph(_sql_node("INSERT INTO orders (id) VALUES (1)")),
    )
    store = get_channel_store()
    now = utc_now()
    created = store.get("ch_sql_only")
    assert created is not None
    store.publish_version(
        created.id,
        draft_revision=created.draft_revision,
        published_at=now,
        published_by_user_id="usr_1",
    )
    _entity("ent_orders", "orders", publish_status="published", materialized=[{"name": "id"}])
    assert incompatible_writers(
        "ent_orders",
        [{"name": "id", "unique": True, "business_key": True}],
    ) == []
