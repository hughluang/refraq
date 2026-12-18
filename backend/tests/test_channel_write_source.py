"""Write Source configuration, projection and real PostgreSQL transactions."""

from decimal import Decimal
import uuid
from unittest.mock import MagicMock, PropertyMock

import pytest
from sqlalchemy import create_engine

from backend.channel.nodes import list_node_types
from backend.metadata.connectors.bulk_write import WriteBatch, _load, write_table
from backend.metadata.connectors.write_schema import (
    Target,
    WriteError,
    creation_columns,
)
from backend.metadata.source_writes import location_fingerprint
from backend.tests.channel_hooks_fake import FakeHooks

NODE = next(n for n in list_node_types() if n.type_id == "write.source")
COLS = [
    {"name": "id", "type": "integer"},
    {"name": "amount", "normalized_type": "decimal", "type": "numeric(10,2)"},
]


def batch(*chunks, count=None):
    return WriteBatch(
        COLS, sum(map(len, chunks)) if count is None else count, iter(chunks)
    )


def test_binding_follows_location_not_password():
    config = dict(host="host", port=5432, database="one", schema="public")

    def fingerprint(**kwargs):
        return location_fingerprint("id", "postgresql", {**config, **kwargs})

    assert fingerprint() == fingerprint(password="rotated")
    assert fingerprint() != fingerprint(schema="elsewhere")
    assert fingerprint() != fingerprint(host="new")


@pytest.mark.parametrize("engine", ["postgresql", "mssql", "oracle", "mysql"])
def test_ddl_and_key_validation(engine):
    columns = creation_columns(engine, COLS, ["id"])
    assert not columns[0]["nullable"]
    assert columns[1]["type"] == "DECIMAL(10,2)"
    for inputs, keys, message in [
        (COLS, ["missing"], "valid key"),
        (COLS + COLS, [], "same target column"),
        ([dict(name="x", type="unknown")], [], "safe target type"),
        ([dict(name="x")], [], "Materialize"),
        (
            [dict(name="t", type="timestamp", temporal_kind="interval")],
            [],
            "safe target type",
        ),
    ]:
        with pytest.raises(WriteError, match=message):
            creation_columns(engine, inputs, keys)


def test_selected_and_renamed_projection(monkeypatch):
    def write(source_id, fp, table, batch, **kwargs):
        assert [c["name"] for c in batch.columns] == ["id", "label"]
        assert list(batch.chunks) == [[(1, None)]]
        return {"inserted": 1, "deleted": 0, "table_created": False}

    monkeypatch.setattr("backend.channel.nodes.write.source.write_source", write)
    config = dict(
        source_id="src",
        table="test",
        target_fingerprint="fp",
        mode="append",
        source='[{"id":1,"name":null,"ignored":true}]',
        mapping_mode="selected",
        mapping=[dict(key="id", column="id"), dict(key="name", column="label")],
    )
    assert NODE.execute({"config": config}, FakeHooks()).status == "succeeded"
    config["source"] = '[{"id":1,"name":null},{"id":2}]'
    assert (
        NODE.execute({"config": config}, FakeHooks()).error_code
        == "SOURCE_WRITE_MAPPING"
    )


APPEND = dict(
    mode="append", create=False, primary_key=[], allow_empty=False, pulse=lambda: 10000
)


def test_empty_append_checks_the_input_before_reporting_success():
    target = Target("postgresql", "public", "orders")
    with pytest.raises(WriteError) as error:
        write_table(None, target, batch([(1, 2)], count=0), **APPEND)
    assert error.value.code == "SOURCE_WRITE_INCOMPLETE"


@pytest.fixture
def pg():
    from backend.tests.test_entity_data import (
        _MAINTENANCE_DATABASE_URL,
        _postgres_available,
    )

    if not _postgres_available():
        pytest.skip("Local integration Postgres unavailable")
    engine = create_engine(_MAINTENANCE_DATABASE_URL)
    schema = "ws_" + uuid.uuid4().hex
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    try:
        yield engine, Target("postgresql", schema, 'Order "test"')
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        engine.dispose()


def run(pg, data, **options):
    engine, target = pg
    settings = {**APPEND, "create": True, "primary_key": ["id"], **options}
    with engine.connect() as conn:
        return write_table(conn, target, data, **settings)


@pytest.mark.integration
def test_copy_atomicity_lock_and_empty_protection(pg):
    engine, target = pg
    assert run(pg, batch())["inserted"] == 0
    assert run(pg, batch([(1, Decimal("12.34"))]))["table_created"]
    for data, code in [
        (batch(), "EMPTY"),
        (batch([(4, 1)], [(4, 2)]), "CONSTRAINT"),
        (batch([(5, 1)], count=2), "INCOMPLETE"),
    ]:
        with pytest.raises(WriteError) as error:
            run(pg, data, mode="replace")
        assert error.value.code == "SOURCE_WRITE_" + code
    with pytest.raises(WriteError, match="constraint"):
        run(pg, batch([(1, 1)]))
    with engine.begin() as conn:
        assert conn.exec_driver_sql(f"SELECT * FROM {target.sql}").all() == [
            (1, Decimal("12.34"))
        ]
        conn.exec_driver_sql(f"LOCK TABLE {target.sql} IN SHARE ROW EXCLUSIVE MODE")
        with pytest.raises(WriteError) as error:
            run(pg, batch([(2, 1)]))
        assert error.value.code == "SOURCE_WRITE_LOCK"
    assert run(pg, batch([(3, 1)], [(4, 2)]), mode="replace") == dict(
        inserted=2, deleted=1, table_created=False
    )
    assert run(pg, batch(), mode="replace", allow_empty=True)["deleted"] == 2


@pytest.mark.parametrize(
    "engine,marks", [("mysql", "%s, %s"), ("mssql", "%s, %s"), ("oracle", ":1, :2")]
)
def test_driver_batches(engine, marks):
    conn = MagicMock()
    cursor = conn.connection.driver_connection.cursor.return_value
    cursor.rowcount = 1
    target = Target(engine, "warehouse", "orders")
    chunks = [[(1, Decimal("1.20"))], [(2, None)]]

    def load():
        return _load(
            conn, target, batch(*chunks), ["INTEGER", "DECIMAL(10,2)"], lambda: 5000
        )

    assert load() == 2
    assert [call.args[1] for call in cursor.executemany.call_args_list] == chunks
    sql = cursor.executemany.call_args.args[0]
    assert sql.startswith(f"INSERT INTO {target.sql} ") and sql.endswith(
        f"VALUES ({marks})"
    )
    cursor.close.assert_called_once()

    type(cursor).rowcount = PropertyMock(side_effect=[-1, 1, -1, 0])
    assert load() is None
    with pytest.raises(WriteError) as error:
        load()
    assert error.value.code == "SOURCE_WRITE_INCOMPLETE"


@pytest.mark.integration
def test_target_roundtrip(pg, monkeypatch, tmp_path):
    from backend.metadata import source_writes

    engine, target = pg
    url = engine.url
    access = dict(
        host=url.host,
        port=url.port or 5432,
        username=url.username,
        password=url.password,
        database=url.database,
        schema=target.scope,
        ssl_mode="disable",
    )
    monkeypatch.setattr(
        source_writes, "_resolve", lambda source_id: ("postgresql", access, "fp")
    )
    run(pg, batch([(1, 1)]))
    assert source_writes.inspect_target("id", "fp", target.table)["primary_key"] == [
        "id"
    ]
    config = dict(
        source_id="id",
        table=target.table,
        target_fingerprint="fp",
        mode="replace",
        source='[{"id":2,"amount":1.25}]',
    )
    result = NODE.execute({"config": config}, FakeHooks())
    assert result.status == "succeeded" and result.output["elapsed_ms"] >= 0
    assert result.output["deleted"] == result.output["inserted"] == 1
    config["target_fingerprint"] = "old"
    assert (
        NODE.execute({"config": config}, FakeHooks()).error_code
        == "SOURCE_WRITE_CHANGED"
    )
    with engine.connect() as conn:
        assert conn.exec_driver_sql(f"SELECT * FROM {target.sql}").all() == [
            (2, Decimal("1.25"))
        ]

    _check_dataset_delivery(engine, target, monkeypatch, tmp_path)


def _check_dataset_delivery(engine, target, monkeypatch, tmp_path):
    from backend.channel.dataset_ref import dataset_reference
    from backend.channel.dataset_registry import (
        DatasetRegistry,
        MemoryDatasetStore,
        DatasetColumnSpec,
    )
    from backend.channel.dataset_storage.local import LocalFileDatasetStorage

    store = MemoryDatasetStore()
    monkeypatch.setattr(
        "backend.channel.dataset_registry._limit_bytes", lambda: 10000000
    )
    monkeypatch.setattr(
        "backend.channel.dataset_registry.channel_dataset_max_active_count", lambda: 10
    )
    storage = LocalFileDatasetStorage(tmp_path.as_uri())
    monkeypatch.setattr(
        "backend.channel.nodes.write.source.get_dataset_store", lambda: store
    )
    monkeypatch.setattr(
        "backend.channel.nodes.write.source.get_dataset_storage", lambda: storage
    )
    record = DatasetRegistry(store, storage).create_from_chunks(
        job_id="run",
        node_id="input",
        seq=1,
        columns=[
            DatasetColumnSpec("id", "integer"),
            DatasetColumnSpec("value", "decimal", 10, 2),
        ],
        chunks=[[(i, Decimal("3.40")) for i in range(2001)]],
    )
    ref = dataset_reference(
        dataset_id=record.id, columns=record.columns, count=record.row_count
    )
    hooks = FakeHooks(evaluate=lambda _: ref)
    config = dict(
        source_id="id",
        table="typed",
        target_fingerprint="fp",
        mode="append",
        source="{{ self.input.output.dataset }}",
        create_if_missing=True,
        primary_key=["id"],
    )
    result = NODE.execute({"config": config}, hooks)
    assert result.status == "succeeded", result.error_code
    assert result.output["inserted"] == 2001 and result.output["table_created"]
    storage.delete(record.storage_uri)
    config.update(mode="replace", allow_empty_replace=True)
    assert (
        NODE.execute({"config": config}, hooks).error_code
        == "CHANNEL_DATASET_UNAVAILABLE"
    )
    with engine.connect() as conn:
        assert conn.exec_driver_sql(
            f"SELECT count(*),min(value) FROM {target.scope}.typed"
        ).one() == (2001, Decimal("3.40"))


@pytest.mark.integration
def test_invalid_replace_and_uncertain_commit(pg, monkeypatch):
    engine, target = pg
    run(pg, batch([(1, 1)]))
    for data, reason in [
        (batch([(2, 1)], count=0), "INCOMPLETE"),
        (batch([(2, Decimal("1.201"))]), "TYPE"),
    ]:
        with pytest.raises(WriteError) as error:
            run(pg, data, mode="replace", allow_empty=True)
        assert error.value.code == "SOURCE_WRITE_" + reason

    def stopped():
        raise WriteError("STOPPED", "Cancelled")

    with pytest.raises(WriteError, match="Cancelled"):
        run(pg, batch([(2, 2)]), pulse=stopped)
    with engine.connect() as conn:
        assert conn.exec_driver_sql(f"SELECT id FROM {target.sql}").scalar() == 1

        def lost():
            raise OSError("private driver text")

        monkeypatch.setattr(conn, "commit", lost)
        with pytest.raises(WriteError) as error:
            write_table(conn, target, batch([(2, 2)]), **APPEND)
        assert error.value.code == "SOURCE_WRITE_COMMIT_UNKNOWN"
        assert "private" not in str(error.value)
