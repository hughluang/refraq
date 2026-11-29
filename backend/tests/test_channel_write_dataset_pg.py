"""Write Entity reads a dataset on a separate owner connection."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from backend.tests.entity_pg import bootstrapped_entity_database

pytestmark = pytest.mark.integration


@pytest.fixture()
def data_client(monkeypatch: pytest.MonkeyPatch):
    from backend.tests.test_entity_data import (
        _MAINTENANCE_DATABASE_URL,
        _postgres_available,
        _serve,
    )
    from backend.worker.parameters import assemble_system_parameters

    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")
    with bootstrapped_entity_database(_MAINTENANCE_DATABASE_URL, "refraq_wdata") as urls:
        assemble_system_parameters()
        yield from _serve(monkeypatch, urls)


@pytest.fixture()
def dataset_store(data_client):
    from backend.channel.dataset_registry import get_dataset_store, reset_dataset_store

    reset_dataset_store()
    store = get_dataset_store()
    try:
        yield data_client, store
    finally:
        reset_dataset_store()


def _execute():
    from backend.channel.nodes import list_node_types

    return next(item.execute for item in list_node_types() if item.type_id == "write.entity")


def _five(result) -> tuple[int, int, int, int, int]:
    output = result.output
    return (
        output["inserted"],
        output["updated"],
        output["unchanged"],
        output["deleted"],
        output["unmatched"],
    )


def _stored(entity_id: str, user):
    from backend.entity.rows import read_rows

    rows, _total = read_rows(entity_id, filters=[], user=user, limit=20)
    return sorted((row["sku"], row["qty"], row["note"]) for row in rows)


def _run(entity_id: str, source: str, user):
    from backend.tests.channel_hooks_fake import FakeHooks

    return _execute()(
        {
            "id": "nd_write",
            "type": "write.entity",
            "config": {
                "entity_id": entity_id,
                "mode": "upsert",
                "match_key": "sku",
                "source": source,
                "mapping": [{"attribute": "sku", "key": "product_code"}],
                "on_incompatible_head": "fail",
            },
        },
        FakeHooks(user=user, run_id="run"),
    )


def _load(store, rows: list[tuple]):
    from backend.channel.dataset_registry import DatasetColumnSpec, DatasetRegistry

    return DatasetRegistry(store).create_from_chunks(
        job_id="run",
        node_id="nd_load",
        seq=1,
        columns=[
            DatasetColumnSpec("product_code", "string"),
            DatasetColumnSpec("qty", "integer"),
            DatasetColumnSpec("note", "string"),
        ],
        chunks=[rows],
    )


def test_write_entity_shares_one_channel_run_and_skips_an_equal_upsert(
    dataset_store,
) -> None:
    from backend.admin.user_store import get_user_store
    from backend.tests.channel_hooks_fake import FakeHooks
    from backend.tests.test_entity_data import (
        _LOG_ATTRIBUTES,
        _arm_change_log,
        _change_log,
    )

    (_client, _stem, physical, entity_id), _store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    _arm_change_log(entity_id, physical, recording=True)
    run_id = "job_same_run"
    hooks = FakeHooks(user=admin, run_id=run_id, channel_id="chn_hidden")

    def write(node_id: str, source: str, mode: str = "upsert"):
        return _execute()(
            {
                "id": node_id,
                "type": "write.entity",
                "config": {
                    "entity_id": entity_id,
                    "mode": mode,
                    "match_key": "sku",
                    "source": source,
                    "mapping": [
                        {"attribute": "sku", "key": "sku"},
                        {"attribute": "qty", "key": "qty"},
                        {"attribute": "note", "key": "note"},
                    ],
                    "on_incompatible_head": "fail",
                },
            },
            hooks,
        )

    inserted = write("nd_write", '[{"sku": "RUN", "qty": 1, "note": "a"}]')
    assert inserted.status == "succeeded", inserted.error_message
    assert inserted.output["inserted"] == 1
    unchanged = write("nd_other", '[{"sku": "RUN", "qty": 1, "note": "a"}]')
    assert unchanged.status == "succeeded", unchanged.error_message
    assert unchanged.output["unchanged"] == 1
    updated = write(
        "nd_other",
        '[{"sku": "RUN", "qty": 4, "note": "b"}]',
        mode="update",
    )
    assert updated.status == "succeeded", updated.error_message
    assert updated.output["updated"] == 1
    entries = _change_log(entity_id, _LOG_ATTRIBUTES)
    assert [(entry.operation, entry.source, entry.subject) for entry in entries] == [
        ("update", "channel_run", run_id),
        ("insert", "channel_run", run_id),
    ]
    same = write(
        "nd_write",
        '[{"sku": "RUN", "qty": 4, "note": "b"}]',
        mode="update",
    )
    assert same.status == "succeeded", same.error_message
    assert same.output["unchanged"] == 1
    assert _change_log(entity_id, _LOG_ATTRIBUTES) == entries
    _arm_change_log(entity_id, physical, recording=False)
    quiet = write("nd_write", '[{"sku": "QUIET", "qty": 3, "note": "z"}]')
    assert quiet.status == "succeeded", quiet.error_message
    assert quiet.output["inserted"] == 1
    assert _change_log(entity_id, _LOG_ATTRIBUTES) == entries


def test_dataset_write_matches_the_list_write(dataset_store) -> None:
    from backend.admin.user_store import get_user_store
    from backend.channel.dataset_ref import dataset_reference
    from backend.entity.rows import write_rows

    (_client, _stem, _physical, entity_id), store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    logical = [
        {"product_code": "A", "qty": 1, "note": "n"},
        {"product_code": "B", "qty": 2, "note": "m"},
    ]
    listed = _run(entity_id, json.dumps(logical), admin)
    assert listed.status == "succeeded"
    listed_rows = _stored(entity_id, admin)
    listed_counts = _five(listed)
    write_rows(
        entity_id,
        mode="delete",
        match_key="sku",
        rows=[{"sku": "A"}, {"sku": "B"}],
        user=admin,
        statement_timeout_ms=5000,
    )
    assert _stored(entity_id, admin) == []
    record = _load(store, [("A", 1, "n"), ("B", 2, "m")])
    reference = dataset_reference(
        dataset_id=record.id, columns=record.columns, count=record.row_count
    )
    lied = {**reference, "count": 0, "columns": [{"name": "other", "type": "string"}]}
    written = _run(entity_id, json.dumps(lied), admin)
    assert written.status == "succeeded", written.error_message
    assert _five(written) == listed_counts == (2, 0, 0, 0, 0)
    assert _stored(entity_id, admin) == listed_rows == [("A", 1, "n"), ("B", 2, "m")]


def test_invalid_row_in_the_last_dataset_chunk_leaves_the_target_unchanged(
    dataset_store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.admin.user_store import get_user_store

    (_client, _stem, _physical, entity_id), store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    monkeypatch.setattr("backend.entity.rows.WRITE_CHUNK_SIZE", 2)
    monkeypatch.setattr("backend.channel.nodes.write.entity.WRITE_CHUNK_SIZE", 2)
    record = _load(
        store,
        [
            ("A", 1, "n"),
            ("B", 2, "n"),
            ("C", 3, "n"),
            ("D", 4, "n"),
            (None, 5, "bad"),
        ],
    )
    result = _run(
        entity_id,
        json.dumps(
            {
                "dataset_id": record.id,
                "columns": [{"name": "product_code", "type": "string"}],
                "count": record.row_count,
            }
        ),
        admin,
    )
    assert result.status == "failed"
    assert result.error_detail["row_index"] == 5
    assert result.error_detail["reason"] == "invalid"
    assert result.error_message.startswith("Source object 5:")
    assert _stored(entity_id, admin) == []


def test_dataset_pages_use_a_readonly_owner_connection(
    dataset_store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.admin.user_store import get_user_store
    from backend.entity.data import sql as data_sql
    from backend.entity.entity_db import get_entity_engine
    from backend.entity.rows import write_rows

    (_client, _stem, _physical, entity_id), store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    monkeypatch.setattr("backend.channel.nodes.write.entity.WRITE_CHUNK_SIZE", 2)
    record = _load(
        store,
        [("A", 1, "n"), ("B", 2, "n"), ("C", 3, "n"), ("D", 4, "n"), ("E", 5, "n")],
    )
    events: list[str] = []
    read_identity: list[tuple[int, str, str]] = []
    write_pids: list[int] = []
    real_engine = get_entity_engine()

    class ProxyConn:
        def __init__(self, conn) -> None:
            self._conn = conn

        def begin(self):
            return self._conn.begin()

        def close(self):
            self._conn.close()

        def __enter__(self):
            self._conn.__enter__()
            return self

        def __exit__(self, exc_type, exc, tb):
            return self._conn.__exit__(exc_type, exc, tb)

        def execute(self, statement, *args, **kwargs):
            sql = str(getattr(statement, "text", statement))
            events.append(sql)
            result = self._conn.execute(statement, *args, **kwargs)
            if "READ ONLY" in sql.upper() and not read_identity:
                row = self._conn.execute(
                    text(
                        "SELECT pg_backend_pid(), current_user, "
                        "current_setting('transaction_read_only')"
                    )
                ).one()
                read_identity.append((int(row[0]), str(row[1]), str(row[2])))
            return result

    class ProxyEngine:
        def connect(self):
            return ProxyConn(real_engine.connect())

    real_copy = data_sql.copy_write_stage

    def copy_write_stage(conn, *args, **kwargs):
        write_pids.append(int(conn.execute(text("SELECT pg_backend_pid()")).scalar_one()))
        return real_copy(conn, *args, **kwargs)

    real_write = write_rows

    def wrapped_write(*args, **kwargs):
        assert not isinstance(kwargs["rows"], (list, tuple))
        return real_write(*args, **kwargs)

    monkeypatch.setattr("backend.entity.datasets.get_entity_engine", lambda: ProxyEngine())
    monkeypatch.setattr("backend.entity.data.sql.copy_write_stage", copy_write_stage)
    monkeypatch.setattr("backend.channel.nodes.write.entity.write_rows", wrapped_write)
    result = _run(
        entity_id,
        json.dumps(
            {
                "dataset_id": record.id,
                "columns": [{"name": "product_code", "type": "string"}],
                "count": 0,
            }
        ),
        admin,
    )
    assert result.status == "succeeded", result.error_message
    assert _five(result) == (5, 0, 0, 0, 0)
    readonly = [sql for sql in events if "SET TRANSACTION" in sql.upper()]
    assert len(readonly) == 1
    assert readonly[0].upper().count("READ ONLY") == 1
    pages = [sql for sql in events if "LIMIT" in sql]
    assert len(pages) == 3
    assert all("channel_dataset" in sql for sql in pages)
    assert read_identity == [(read_identity[0][0], "refraq_entity_owner", "on")]
    assert write_pids
    assert set(write_pids) == {write_pids[0]}
    assert write_pids[0] != read_identity[0][0]


def test_exact_numeric_dataset_and_list_write_integer_reference_and_number(
    dataset_store,
) -> None:
    import uuid
    from datetime import datetime, timezone
    from decimal import Decimal

    from backend.admin.user_store import get_user_store
    from backend.channel.dataset_ref import dataset_reference
    from backend.channel.dataset_registry import DatasetColumnSpec, DatasetRegistry
    from backend.channel.nodes import list_node_types
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.records import (
        AttributeRecord,
        BusinessEntityRecord,
        EntityVersionRecord,
        attribute_to_dict,
    )
    from backend.entity.rows import read_rows
    from backend.entity.store import get_entity_store
    from backend.entity.table_name import compose_physical_table_name as compose_physical
    from backend.entity.table_port import PostgresEntityTablePort
    from backend.tests.channel_hooks_fake import FakeHooks
    from backend.tests.entity_access_oracle import prepare_legacy_entity

    (_client, _stem, _physical, _entity_id), store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    now = datetime.now(timezone.utc)
    parent_id = new_entity_id()
    parent_version = new_version_id()
    parent_stem = f"par_{uuid.uuid4().hex[:10]}"
    parent_physical, _ = compose_physical(parent_stem, 1, parent_version)
    parent_attrs = [
        AttributeRecord(
            name="n",
            type="integer",
            required=True,
            unique=True,
            business_key=True,
        )
    ]
    child_id = new_entity_id()
    child_version = new_version_id()
    child_stem = f"num_{uuid.uuid4().hex[:10]}"
    child_physical, _ = compose_physical(child_stem, 1, child_version)
    child_attrs = [
        AttributeRecord(
            name="code",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(name="year", type="integer"),
        AttributeRecord(name="ratio", type="number"),
        AttributeRecord(
            name="parent",
            type="reference",
            target_entity_id=parent_id,
            reference_key_type="integer",
        ),
    ]
    entity_store = get_entity_store()
    entity_store.create_entity(
        BusinessEntityRecord(
            id=parent_id,
            table_name=parent_stem,
            name="Parent",
            description="",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=parent_version,
            entity_id=parent_id,
            version=1,
            attributes=list(parent_attrs),
            materialized_attributes=[attribute_to_dict(item) for item in parent_attrs],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        ),
    )
    entity_store.create_entity(
        BusinessEntityRecord(
            id=child_id,
            table_name=child_stem,
            name="Numbers",
            description="",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=child_version,
            entity_id=child_id,
            version=1,
            attributes=list(child_attrs),
            materialized_attributes=[attribute_to_dict(item) for item in child_attrs],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            reference_snapshots={"parent": {"attribute": "n", "type": "integer"}},
            created_at=now,
            updated_at=now,
        ),
    )
    port = PostgresEntityTablePort()
    port.create_physical_table("entity_data", parent_physical, parent_attrs)
    port.swap_stem_view(
        "entity_data", parent_stem, physical=parent_physical, expected_target=None
    )
    port.create_physical_table("entity_data", child_physical, child_attrs)
    port.swap_stem_view(
        "entity_data", child_stem, physical=child_physical, expected_target=None
    )
    prepare_legacy_entity(parent_id)
    prepare_legacy_entity(child_id)

    record = DatasetRegistry(store).create_from_chunks(
        job_id="run",
        node_id="nd_load",
        seq=1,
        columns=[
            DatasetColumnSpec("code", "string"),
            DatasetColumnSpec("year", "decimal"),
            DatasetColumnSpec("ratio", "decimal"),
            DatasetColumnSpec("parent", "decimal", precision=10, scale=0),
        ],
        chunks=[[("A", Decimal("2021"), Decimal("0.85"), Decimal("2021"))]],
    )
    reference = dataset_reference(
        dataset_id=record.id, columns=record.columns, count=record.row_count
    )
    hooks = FakeHooks(user=admin, run_id="run")
    execute = next(item.execute for item in list_node_types() if item.type_id == "write.entity")

    def write(source: str):
        return execute(
            {
                "id": "nd_write",
                "type": "write.entity",
                "config": {
                    "entity_id": child_id,
                    "mode": "upsert",
                    "match_key": "code",
                    "source": source,
                    "on_incompatible_head": "fail",
                },
            },
            hooks,
        )

    inserted = write(json.dumps(reference))
    assert inserted.status == "succeeded", inserted.error_message
    assert _five(inserted) == (1, 0, 0, 0, 0)
    again = write(json.dumps(reference))
    assert again.status == "succeeded", again.error_message
    assert _five(again) == (0, 0, 1, 0, 0)
    listed = write(
        json.dumps(
            [
                {
                    "code": "A",
                    "year": "2021",
                    "ratio": "0.85",
                    "parent": "2021",
                }
            ]
        )
    )
    assert listed.status == "succeeded", listed.error_message
    assert _five(listed) == (0, 0, 1, 0, 0)
    added = write(
        json.dumps(
            [
                {
                    "code": "B",
                    "year": "2021",
                    "ratio": "0.85",
                    "parent": "2021",
                }
            ]
        )
    )
    assert added.status == "succeeded", added.error_message
    assert _five(added) == (1, 0, 0, 0, 0)

    rows, _total = read_rows(
        child_id,
        filters={
            "all": [
                {"field": "year", "op": "eq", "value": "2021"},
                {"field": "ratio", "op": "eq", "value": "0.85"},
                {"field": "parent", "op": "eq", "value": "2021"},
            ]
        },
        user=admin,
        limit=20,
    )
    assert sorted(row["code"] for row in rows) == ["A", "B"]
    assert rows[0]["year"] == 2021
    assert rows[0]["parent"] == 2021
    assert rows[0]["ratio"] == float(Decimal("0.85"))

    read_entity = next(
        item.execute for item in list_node_types() if item.type_id == "read.entity"
    )
    filtered = read_entity(
        {
            "id": "nd_read",
            "type": "read.entity",
            "config": {
                "entity_id": child_id,
                "where": json.dumps(
                    {
                        "all": [
                            {"field": "year", "op": "eq", "value": "2021"},
                            {"field": "ratio", "op": "eq", "value": "0.85"},
                            {"field": "parent", "op": "eq", "value": "2021"},
                        ]
                    }
                ),
                "limit": 20,
            },
        },
        hooks,
    )
    assert filtered.status == "succeeded", filtered.error_message
    assert filtered.output["count"] == 2


def test_decimal_dataset_and_list_write_keep_exact_scale(dataset_store) -> None:
    import uuid
    from datetime import datetime, timezone
    from decimal import Decimal

    from backend.admin.user_store import get_user_store
    from backend.channel.dataset_ref import dataset_reference
    from backend.channel.dataset_registry import DatasetColumnSpec, DatasetRegistry
    from backend.channel.nodes import list_node_types
    from backend.entity.ids import new_entity_id, new_version_id
    from backend.entity.lifecycle import PUBLISHED
    from backend.entity.records import (
        AttributeRecord,
        BusinessEntityRecord,
        EntityVersionRecord,
        attribute_to_dict,
    )
    from backend.entity.rows import read_rows
    from backend.entity.store import get_entity_store
    from backend.entity.table_name import compose_physical_table_name as compose_physical
    from backend.entity.table_port import PostgresEntityTablePort
    from backend.tests.channel_hooks_fake import FakeHooks
    from backend.tests.entity_access_oracle import prepare_legacy_entity

    (_client, _stem, _physical, _entity_id), store = dataset_store
    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    now = datetime.now(timezone.utc)
    entity_id = new_entity_id()
    version_id = new_version_id()
    stem = f"dec_{uuid.uuid4().hex[:10]}"
    physical, _ = compose_physical(stem, 1, version_id)
    attrs = [
        AttributeRecord(
            name="code",
            type="string",
            required=True,
            unique=True,
            business_key=True,
            max_length=32,
        ),
        AttributeRecord(name="amount", type="decimal", precision=38, scale=10),
    ]
    get_entity_store().create_entity(
        BusinessEntityRecord(
            id=entity_id,
            table_name=stem,
            name="Amounts",
            description="",
            deprecated_at=None,
            created_at=now,
            updated_at=now,
        ),
        EntityVersionRecord(
            id=version_id,
            entity_id=entity_id,
            version=1,
            attributes=list(attrs),
            materialized_attributes=[attribute_to_dict(item) for item in attrs],
            publish_status=PUBLISHED,
            latest_reconcile_job_id=None,
            created_at=now,
            updated_at=now,
        ),
    )
    port = PostgresEntityTablePort()
    port.create_physical_table("entity_data", physical, attrs)
    port.swap_stem_view("entity_data", stem, physical=physical, expected_target=None)
    prepare_legacy_entity(entity_id)

    stored = "1234567890123456789012345678.1234567890"
    exact = Decimal(f"{stored}00")
    record = DatasetRegistry(store).create_from_chunks(
        job_id="run",
        node_id="nd_load",
        seq=1,
        columns=[
            DatasetColumnSpec("code", "string"),
            DatasetColumnSpec("amount", "decimal"),
        ],
        chunks=[[("A", exact)]],
    )
    reference = dataset_reference(
        dataset_id=record.id, columns=record.columns, count=record.row_count
    )
    hooks = FakeHooks(user=admin, run_id="run")
    execute = next(item.execute for item in list_node_types() if item.type_id == "write.entity")

    def write(source: str):
        return execute(
            {
                "id": "nd_write",
                "type": "write.entity",
                "config": {
                    "entity_id": entity_id,
                    "mode": "upsert",
                    "match_key": "code",
                    "source": source,
                    "on_incompatible_head": "fail",
                },
            },
            hooks,
        )

    inserted = write(json.dumps(reference))
    assert inserted.status == "succeeded", inserted.error_message
    assert _five(inserted) == (1, 0, 0, 0, 0)
    listed = write(json.dumps([{"code": "B", "amount": f"{stored}00"}]))
    assert listed.status == "succeeded", listed.error_message
    assert _five(listed) == (1, 0, 0, 0, 0)

    overflow = DatasetRegistry(store).create_from_chunks(
        job_id="run",
        node_id="nd_overflow",
        seq=2,
        columns=[
            DatasetColumnSpec("code", "string"),
            DatasetColumnSpec("amount", "decimal"),
        ],
        chunks=[[("C", Decimal("0.12345678901")), ("D", exact)]],
    )
    failed = write(
        json.dumps(
            dataset_reference(
                dataset_id=overflow.id,
                columns=overflow.columns,
                count=overflow.row_count,
            )
        )
    )
    assert failed.status == "failed"
    assert failed.error_message is not None
    assert "exceeds precision/scale" in failed.error_message
    rows, _total = read_rows(entity_id, filters=[], user=admin, limit=20)
    assert sorted((row["code"], row["amount"]) for row in rows) == [
        ("A", stored),
        ("B", stored),
    ]
