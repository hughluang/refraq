"""Offline checks for standard CDC database profiles and previewed Source setup."""

from contextlib import nullcontext
import json
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from backend.core.config import get_settings
from backend.core.secrets import encrypt_secret
from backend.metadata.capture import source_preparation as prep, standard_profile as standard
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.runtime_store import RuntimeBlocked, TablePrerequisiteFailed
from backend.metadata.capture.source_metadata import inspect_table

SCOPES = {"postgresql": "public", "mysql": "shop", "mssql": "dbo", "oracle": "SHOP"}


@pytest.fixture(autouse=True)
def _offline_key(monkeypatch):
    monkeypatch.setenv("REFRAQ_SECRETS_MASTER_KEY", "offline-capture-test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def source(engine="postgresql", *, stored=True):
    access = dict(host="db.test", port=5432, database="shop", schema=SCOPES[engine])
    if engine == "oracle":
        access = dict(host="db.test", port=1521, service_name="shop.test", owner="SHOP")
    credential = encrypt_secret(json.dumps({"username": "capture", "password": "offline"})) if stored else None
    return SimpleNamespace(id="test-source", engine=engine, status="active", capture_revision=1,
                           access_ciphertext=encrypt_secret(json.dumps(access)),
                           capture_credential_ciphertext=credential)


class Result:
    def __init__(self, *rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)

    def scalar(self):
        return self.rows[0][0] if self.rows else None

    def one(self):
        assert len(self.rows) == 1
        return self.rows[0]

    def one_or_none(self):
        return self.one() if self.rows else None


class Catalog:
    """Strict fake. Unexpected statements, including writes during a preview, fail the test."""
    def __init__(self):
        self.applied = []

    def execute(self, statement, params=None):
        sql = str(statement)
        if sql.startswith("SHOW server_version_num"):
            return Result((160002,))
        if "ProductVersion" in sql:
            return Result(("16",))
        if "product_component_version" in sql:
            return Result(("21",))
        if "SYS_CONTEXT('USERENV','DB_NAME')" in sql:
            return Result(("PDB", "CDB"))
        if "pg_catalog.pg_publication WHERE" in sql:
            return Result()
        if "sys.databases" in sql or "pg_catalog.pg_roles" in sql or "mysql.user" in sql or "sys.server_principals" in sql:
            return Result((0,))
        if "all_log_groups" in sql:
            return Result((0,))
        raise AssertionError(sql)

    def exec_driver_sql(self, statement, **kwargs):
        self.applied.append(statement)

    def commit(self):
        self.applied.append("commit")


def table_for(engine):
    return SCOPES[engine] + (".ORDERS" if engine == "oracle" else ".orders")


@pytest.mark.parametrize("engine", SCOPES)
def test_observed_profile_is_stable_and_selects_the_exact_scope(monkeypatch, engine):
    src = source(engine)
    monkeypatch.setattr(standard, "source_connection", lambda *args: nullcontext(Catalog()))
    monkeypatch.setattr(standard, "relation_id", lambda *_: "15:42")
    monkeypatch.setattr(standard, "mysql_variables", lambda _: {
        "server_uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "server_id": "21",
        "gtid_mode": "ON", "version": "8.4",
    })
    validated = []
    monkeypatch.setattr(_REGISTRY[engine].profile, "validate_source", lambda profile, value: validated.append(value))
    tls = ({"sslmode": "verify-full", "sslrootcert": "/test/ca"} if engine == "postgresql" else
           {"ca_file": "/test/ca", "truststore": "/test/source.p12",
            "truststore_password": "${file:/test/source.properties:password}"})
    table = table_for(engine)
    kwargs = dict(source=src, tables=[table], transport=dict(topic_prefix="orders", connector_name="orders"),
                  tls=tls, history={"history": {"bootstrap_servers": "kafka:9092", "security": {
                      "security.protocol": "SSL", "ssl.truststore.location": "/test/history.p12",
                      "ssl.truststore.password": "${file:/test/history.properties:password}"}}},
                  notification_partition={"partition": 0})
    profile = standard.build_profile(**kwargs)
    assert profile.scope == standard.build_profile(**kwargs).scope
    assert validated == [src, src]
    config = profile.configuration({"published_scope": [
        {"qualified_table": table, "included": True}, {"qualified_table": "other.orders", "included": False},
    ]}, src, {"username": "file-user", "password": "file-password"})
    assert config["table.include.list"] == ",".join(map(re.escape, (table, standard.signal_table(src))))
    assert config["notification.sink.topic.name"] == "orders.notifications"
    assert config["snapshot.mode"] == "no_data"
    assert "offline" not in json.dumps(config)
    if engine != "postgresql":
        assert config["schema.history.internal.producer.ssl.truststore.location"] == "/test/history.p12"


@pytest.mark.parametrize("engine,native,target", [
    ("postgresql", "int4", "integer"), ("mysql", "bigint unsigned", "numeric(20,0)"),
    ("mssql", "uniqueidentifier", "uuid"), ("oracle", "NUMBER", "numeric(24,4)"),
])
def test_primary_key_order_and_supported_types(engine, native, target):
    rows = [("b", native, 24, 4, 2, False), ("a", native, 24, 4, 1, False)]
    connection = SimpleNamespace(execute=lambda *_: rows)
    assert inspect_table(connection, engine, table_for(engine)) == {
        "columns": {"b": target, "a": target}, "key_columns": ["a", "b"]
    }
    rows.pop()
    with pytest.raises(TablePrerequisiteFailed):
        inspect_table(connection, engine, table_for(engine))
    rows[0] = ("a", "unsupported", None, None, 1, False)
    with pytest.raises(TablePrerequisiteFailed):
        inspect_table(connection, engine, table_for(engine))


def test_one_signal_per_operation_and_conflicting_receipt_is_refused(monkeypatch):
    src = source()
    src.access_ciphertext = encrypt_secret(json.dumps(dict(schema="main")))
    name = standard.signal_table(src)
    table = "main.orders"
    profile = SimpleNamespace(snapshot={"signal_table": name, "signal_relation_identity": "db:1"},
                              tls={}, scope={"source_id": src.id, "tables": [table]}, engine_code="postgresql",
                              _access_matches=lambda _: True, collection_id=lambda t: t)
    signal = {"id": str(uuid4()), "type": "execute-snapshot",
              "data": {"type": "incremental", "data-collections": [re.escape(table)]}}
    db = create_engine("sqlite://")
    monkeypatch.setattr(standard, "source_connection", lambda *_: db.connect())
    monkeypatch.setattr(standard, "relation_id", lambda *_: "db:1")
    with db.begin() as conn:
        conn.execute(text(f"CREATE TABLE {name} (id text PRIMARY KEY, type text, data text)"))
    assert standard.submit_signal(profile, src, signal) == signal
    assert standard.submit_signal(profile, src, signal) == signal
    with db.begin() as conn:
        assert conn.execute(text(f"SELECT count(*) FROM {name}")).scalar() == 1
        conn.execute(text(f"UPDATE {name} SET data = '{{}}'"))
    with pytest.raises(RuntimeBlocked, match="snapshot_receipt_conflict"):
        standard.submit_signal(profile, src, signal)
    with pytest.raises(RuntimeBlocked, match="capture_signal_invalid"):
        standard.submit_signal(profile, src, {**signal, "data": {}})
    db.dispose()


@pytest.fixture
def catalog(monkeypatch):
    conn = Catalog()
    monkeypatch.setattr(prep, "source_connection", lambda *_: nullcontext(conn))
    monkeypatch.setattr(prep, "relation_id", lambda *_: None)
    monkeypatch.setattr(prep, "inspect_table", lambda *_: {"columns": {"id": "integer"}, "key_columns": ["id"]})
    return conn


@pytest.mark.parametrize("engine,expected", [
    ("postgresql", "CREATE PUBLICATION"), ("mysql", "GRANT REPLICATION SLAVE"),
    ("mssql", "EXEC sys.sp_cdc_enable_db"), ("oracle", "SUPPLEMENTAL LOG DATA"),
])
def test_preview_is_read_only_and_omits_secrets(catalog, engine, expected):
    src = source(engine, stored=engine == "oracle")
    request = prep.PreparationRequest(tables=[table_for(engine)], admin_username="operator", admin_password="test-value")
    result = prep.prepare_source(src, {}, request)
    assert result["status"] == "preview" and len(result["confirmation"]) == 64
    assert "test-value" not in json.dumps(result) and "operator" not in json.dumps(result)
    assert result["table_count"] == 1 and "signal" in result["impacts"]
    assert ("login" in result["impacts"]) == (engine != "oracle")
    assert "CREATE TABLE" in result["actions"][0] and expected in " ".join(result["actions"])
    assert catalog.applied == []


def test_changed_selection_or_actor_cannot_confirm_plan(catalog, monkeypatch):
    src = source()
    request = prep.PreparationRequest(tables=["public.orders"])
    token = prep.prepare_source(src, {}, request)["confirmation"]
    request = request.model_copy(update={"confirm": token})
    monkeypatch.setattr(prep, "source_control_transaction", lambda _: nullcontext((None, src)))
    for tables, actor in [(["public.items"], (None, None)), (request.tables, ("other", None))]:
        result = prep.prepare_source(src, {}, request.model_copy(update={"tables": tables}), actor=actor)
        assert result["status"] == "blocked" and catalog.applied == []
    result = prep.prepare_source(src, {}, request)
    assert result["status"] == "applied"
    assert catalog.applied == [*result["actions"], "commit"]


def test_untrusted_tables_and_missing_admin_cannot_provision(catalog):
    src = source(stored=False)
    for table in ("public.orders", "wrong.orders", "public.a;drop", standard.signal_table(src)):
        result = prep.prepare_source(src, {}, prep.PreparationRequest(tables=[table]))
        assert result["status"] == "blocked" and not result["actions"]
    with pytest.raises(ValidationError):
        prep.PreparationRequest(tables=["public.orders"], admin_password="unpaired")
    assert catalog.applied == []


@pytest.mark.parametrize("engine", SCOPES)
def test_connect_references_only_published_provider_files(engine, tmp_path):
    from backend.metadata.capture.credential_protocol import Authority
    from backend.metadata.capture.test_credential_receiver import remote
    from backend.metadata.capture.test_runtime import command
    from backend.metadata.capture.installation import provider_files, rewrite_connect_config
    from backend.tests.test_mirror_setup import identity

    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    delivery, published = remote(shared)
    cmd = dict(command(), kind="reconcile", source_id="test-source")
    name = Authority.from_command(cmd).connector + "_" + "b" * 32
    bundle = tmp_path / name
    bundle.mkdir(mode=0o700)
    cert = identity()
    tls, history, refs, dest = provider_files(
        bundle, source(engine), _REGISTRY[engine], {"identities": {"history": cert}},
        {"identities": {"source": {"ca": cert["ca"]}}}, {"bootstrap_servers": "broker:9093"}, name)
    delivery.publish({"cluster_id": "cluster"}, cmd, bundle, engine, 1, applied=False)
    assert dest == "/etc/connect/secrets/refraq/published/" + name
    config = {"database.user": refs["username"], "database.password": refs["password"]}
    if engine != "postgresql":
        for role in ("producer", "consumer"):
            for key, value in history["history"]["security"].items():
                config["schema.history.internal." + role + "." + key] = value
    config = rewrite_connect_config(config, _REGISTRY[engine], dest)
    assert str(bundle) not in json.dumps(config)
    assert "offline" not in json.dumps(config) and "BEGIN" not in json.dumps(config)
    paths = [v.split(dest + "/")[1].split(":")[0] for v in config.values() if dest in v]
    assert "login.properties" in paths
    assert ("source.ca" if engine == "postgresql" else "source.p12") in paths
    if engine != "postgresql":
        assert {"history.p12", "identity.p12", "history.properties"} <= set(paths)
    assert all((published / name / key).is_file() for key in paths)
