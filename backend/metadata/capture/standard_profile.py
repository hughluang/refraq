"""Build the Debezium profile from the saved Source and observed database metadata."""

from contextlib import contextmanager
from hashlib import sha256
import json
import re
from uuid import UUID

from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool

from backend.core.secrets import decrypt_secret
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.observations import MSSQL_VERSION_SQL, ORACLE_VERSION_SQL, mysql_variables
from backend.metadata.capture.profile_support import disposed
from backend.metadata.capture.faults import classify_driver
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.source_metadata import inspect_table
from backend.metadata.sources.access import decrypt_access_blob

_SCOPE = {"postgresql": "schema", "mysql": "database", "mssql": "schema", "oracle": "owner"}
_RELATION = {
    "postgresql": """
        SELECT d.oid || ':' || c.oid FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN pg_catalog.pg_database d WHERE d.datname = current_database()
          AND n.nspname = :ns AND c.relname = :name AND c.relkind = 'r'
    """,
    "mysql": """
        SELECT CONCAT(TABLE_SCHEMA, '.', TABLE_NAME, ':', UNIX_TIMESTAMP(CREATE_TIME))
        FROM information_schema.TABLES WHERE BINARY TABLE_SCHEMA = BINARY :ns
          AND BINARY TABLE_NAME = BINARY :name AND TABLE_TYPE = 'BASE TABLE'
    """,
    "mssql": """
        SELECT CAST(DB_ID() AS varchar(20)) + ':' + CAST(t.object_id AS varchar(20))
        FROM sys.tables t JOIN sys.schemas n ON t.schema_id = n.schema_id
        WHERE n.name = :ns AND t.name = :name
    """,
    "oracle": """
        SELECT SYS_CONTEXT('USERENV', 'CON_NAME') || ':' || object_id FROM all_objects
        WHERE owner = :ns AND object_name = :name AND object_type = 'TABLE'
    """,
}


def resource_name(source, kind):
    """Stable across changes to the selected tables, display name and capture login."""
    suffix = sha256(source.id.encode()).hexdigest()[:16]
    name = f"rf_{kind}_{suffix}"
    return name.upper() if source.engine == "oracle" else name


def signal_table(source):
    access = decrypt_access_blob(source.access_ciphertext)
    namespace = access[_SCOPE[source.engine]]
    if source.engine == "oracle":
        namespace = namespace.upper()
    table = namespace + "." + resource_name(source, "signal")
    if not _REGISTRY[source.engine].profile.table_pattern.fullmatch(table):
        raise RuntimeBlocked("configured_scope_mismatch")
    return table


def selected_names(source, tables):
    signal = signal_table(source)
    namespace = signal.split(".")[0]
    pattern = _REGISTRY[source.engine].profile.table_pattern
    if not tables or len(tables) != len(set(tables)) or any(
        not pattern.fullmatch(t) or t.split(".")[0] != namespace or t.lower() == signal.lower() for t in tables
    ):
        raise RuntimeBlocked("configured_scope_mismatch")
    return sorted(tables)


def quoted_table(engine, name):
    if not _REGISTRY[engine].profile.table_pattern.fullmatch(name):
        raise RuntimeBlocked("configured_scope_mismatch")
    left, right = {"mysql": ("`", "`"), "mssql": ("[", "]")}.get(engine, ('"', '"'))
    return ".".join(left + part + right for part in name.split("."))


def relation_id(connection, engine, table):
    namespace, name = table.split(".")
    return connection.execute(text(_RELATION[engine]), {"ns": namespace, "name": name}).scalar()


@contextmanager
def source_connection(source, tls, admin=None):
    """Use the dedicated login except during an explicit, one-shot preparation request."""
    access = decrypt_access_blob(source.access_ciphertext)
    login = admin or json.loads(decrypt_secret(source.capture_credential_ciphertext))
    endpoint = dict(host=access["host"], port=access["port"], database=access.get("database"),
                    username=login["username"], password=login["password"])
    if source.engine == "postgresql":
        engine = create_engine(
            URL.create("postgresql+psycopg", **endpoint), hide_parameters=True, poolclass=NullPool,
            connect_args={**tls, "connect_timeout": 10, "options": "-c statement_timeout=10000"},
        )
        manager = disposed(engine)
    else:
        extra = {"service_name": access["service_name"]} if source.engine == "oracle" else {}
        manager = _REGISTRY[source.engine].profile.default_connect(**endpoint, tls=tls, timeout=10, **extra)
    with manager as connection:
        yield connection


def _facts(connection, source, access):
    if source.engine == "postgresql":
        return dict(server_version_num=int(connection.execute(text("SHOW server_version_num")).scalar()),
                    slot=resource_name(source, "slot"), publication=resource_name(source, "pub"))
    # A standard installation requires observable, positive log retention. It has no
    # operator-specified storage budget and never changes server retention settings.
    facts = {"minimum_retention_seconds": 1}
    if source.engine == "mssql":
        facts["server_version"] = connection.execute(text(MSSQL_VERSION_SQL)).scalar()
    elif source.engine == "mysql":
        variables = mysql_variables(connection)
        server_id = int(variables["server_id"])
        connector_id = int(sha256(source.id.encode()).hexdigest()[:8], 16) or 1
        if connector_id == server_id:
            connector_id = connector_id % (2**32 - 1) + 1
        facts.update(server_version=variables["version"], server_uuid=variables["server_uuid"],
                     source_server_id=server_id, connector_server_id=connector_id,
                     lineage_mode={"ON": "gtid", "OFF": "file"}[variables["gtid_mode"]],
                     maximum_binlog_files=None, maximum_binlog_bytes=None)
    else:
        pdb, cdb = connection.execute(text(
            "SELECT SYS_CONTEXT('USERENV','CON_NAME'), SYS_CONTEXT('USERENV','DB_NAME') FROM dual"
        )).one()
        facts.update(server_version=connection.execute(text(ORACLE_VERSION_SQL)).scalar(),
                     service_name=access["service_name"], database=pdb, cdb=cdb)
    return facts


def build_profile(source, tables, transport, tls, history, notification_partition):
    try:
        tables = selected_names(source, tables)
        access = decrypt_access_blob(source.access_ciphertext)
        scope = dict(source_id=source.id, host=access["host"], port=access["port"],
                     database=access.get("database"), tables=tables, connector_name=transport["connector_name"],
                     topic_prefix=transport["topic_prefix"])
        if source.engine != "postgresql":
            scope["history"] = history.get("history", history)
        signal = signal_table(source)
        with source_connection(source, tls) as connection:
            scope.update(_facts(connection, source, access))
            identity = relation_id(connection, source.engine, signal)
        if not identity:
            raise RuntimeBlocked("capture_signal_missing")
        scope["snapshot"] = dict(signal_table=signal, signal_relation_identity=identity,
                                 notification_topic=scope["topic_prefix"] + ".notifications",
                                 notification_partition=notification_partition)
        profile = _REGISTRY[source.engine].profile(scope=scope, tls=tls)
        profile.validate_source(source)
        return profile
    except RuntimeBlocked:
        raise
    except Exception as exc:
        raise RuntimeBlocked(classify_driver(exc)) from None


def _check_endpoint(profile, source):
    if (profile.scope["source_id"] != source.id or profile.engine_code != source.engine
            or not profile._access_matches(decrypt_access_blob(source.access_ciphertext))):
        raise RuntimeBlocked("configured_scope_mismatch")


def table_metadata(profile, source):
    try:
        _check_endpoint(profile, source)
        with source_connection(source, profile.tls) as connection:
            return {table: inspect_table(connection, source.engine, table) for table in profile.scope["tables"]}
    except RuntimeBlocked:
        raise
    except Exception:
        raise RuntimeBlocked("capture_metadata_unavailable") from None


def submit_signal(profile, source, signal):
    """Only retry the exact same operation. A conflicting row must never be overwritten."""
    try:
        _check_endpoint(profile, source)
        snapshot = profile.snapshot
        table = signal_table(source)
        if (snapshot["signal_table"] != table or str(UUID(signal["id"])) != signal["id"]
                or set(signal) != {"id", "type", "data"} or signal["type"] != "execute-snapshot"
                or not any(signal["data"] == {"type": "incremental",
                                              "data-collections": [re.escape(profile.collection_id(name))]}
                           for name in profile.scope["tables"])):
            raise RuntimeBlocked("capture_signal_invalid")
        name = quoted_table(source.engine, table)
        read = text(f"SELECT type, data FROM {name} WHERE id = :id")
        params = dict(id=signal["id"], kind=signal["type"], data=json.dumps(signal["data"], separators=(",", ":")))
        with source_connection(source, profile.tls) as connection:
            if relation_id(connection, source.engine, table) != snapshot["signal_relation_identity"]:
                raise RuntimeBlocked("capture_signal_changed")
            existing = connection.execute(read, params).one_or_none()
            if existing is None:
                connection.execute(text(f"INSERT INTO {name} (id, type, data) VALUES (:id, :kind, :data)"), params)
                existing = connection.execute(read, params).one()
            if existing[0] != signal["type"] or json.loads(existing[1]) != signal["data"]:
                raise RuntimeBlocked("snapshot_receipt_conflict")
            connection.commit()
        return signal
    except RuntimeBlocked:
        raise
    except Exception:
        # A lost commit response is retried with the same UUID and primary key.
        raise RuntimeBlocked("capture_signal_unconfirmed") from None
