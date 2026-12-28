"""Preview a bounded set of Source changes, then apply the exact confirmed plan."""

import hashlib
import hmac
import json
import re
import secrets
import ssl
from tempfile import TemporaryDirectory
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import text

from backend.core.config import get_settings
from backend.core.secrets import decrypt_secret
from backend.metadata.capture.configuration import CaptureCredential
from backend.metadata.capture.control import source_control_transaction
from backend.metadata.capture.material import install
from backend.metadata.capture.observations import (
    MSSQL_CDC_SQL, ORACLE_LOGGING_SQL, mssql_instance, pg_publication_qualifies,
)
from backend.metadata.capture.runtime_store import TablePrerequisiteFailed
from backend.metadata.capture.source_metadata import inspect_table
from backend.metadata.capture.standard_profile import (
    quoted_table, relation_id, resource_name, selected_names, signal_table, source_connection,
)
from backend.metadata.sources.access import decrypt_access_blob

_Secret = Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class PreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)
    tables: list[Annotated[str, Field(min_length=3, max_length=257)]] = Field(min_length=1, max_length=200)
    admin_username: _Secret | None = None
    admin_password: _Secret | None = None
    confirm: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _credential(self):
        if bool(self.admin_username) != bool(self.admin_password):
            raise ValueError("Supply both administrator fields or neither")
        return self


class _Manual(Exception):
    """Safe instructions only. Never return database errors to the client."""


_CREATE_SIGNAL = {
    "postgresql": "(id varchar(64) PRIMARY KEY, type varchar(64) NOT NULL, data text)",
    "mysql": "(id varchar(64) PRIMARY KEY, type varchar(64) NOT NULL, data text)",
    "mssql": "(id varchar(64) PRIMARY KEY, type varchar(64) NOT NULL, data nvarchar(max))",
    "oracle": "(id varchar2(64) PRIMARY KEY, type varchar2(64) NOT NULL, data varchar2(4000))",
}
_PASSWORD_MARKER = "<generated-password>"


def _postgresql(connection, source, relations):
    name = resource_name(source, "pub")
    row = connection.execute(text(
        "SELECT puballtables, pubinsert, pubupdate, pubdelete, pubtruncate "
        "FROM pg_catalog.pg_publication WHERE pubname = :name"
    ), {"name": name}).one_or_none()
    if row is None:
        tables = ", ".join(quoted_table(source.engine, table) for table in relations)
        return [f'CREATE PUBLICATION "{name}" FOR TABLE {tables}']
    if not pg_publication_qualifies(*row):
        raise _Manual("The managed publication must use explicit tables and publish all four DML operations.")
    existing = connection.execute(text(
        "SELECT schemaname, tablename, rowfilter FROM pg_catalog.pg_publication_tables WHERE pubname = :name"
    ), {"name": name})
    covered = {f"{schema}.{table}": predicate for schema, table, predicate in existing}
    if any(covered.get(table) is not None for table in relations):
        raise _Manual("Remove row filters from the selected publication tables before capture.")
    missing = [quoted_table(source.engine, table) for table in relations if table not in covered]
    return [f'ALTER PUBLICATION "{name}" ADD TABLE ' + ", ".join(missing)] if missing else []


def _mssql(connection, relations, missing_signal):
    enabled = connection.execute(text(MSSQL_CDC_SQL)).scalar()
    if enabled is None:
        raise _Manual("The SQL Server database CDC setting is unavailable. Have the DBA check it.")
    actions = [] if enabled else ["EXEC sys.sp_cdc_enable_db"]
    for table in relations:
        if enabled and table != missing_signal:
            instances, live, captured = mssql_instance(connection, table)
            if instances:
                if len(instances) != 1 or live != captured:
                    raise _Manual(f"Have the DBA check capture instances and column coverage for {table}.")
                continue
        schema, name = table.split(".")
        actions.append(
            f"EXEC sys.sp_cdc_enable_table @source_schema = N'{schema}', @source_name = N'{name}', "
            "@role_name = NULL, @supports_net_changes = 0"
        )
    return actions


def _oracle(connection, relations):
    actions = []
    for table in relations:
        owner, name = table.split(".")
        if not connection.execute(text(ORACLE_LOGGING_SQL), {"owner": owner, "name": name}).scalar():
            actions.append(f"ALTER TABLE {quoted_table('oracle', table)} ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS")
    return actions


def _new_account(connection, engine, name):
    """Never adopt or reset a login just because it has the expected name."""
    check, create = {
        "postgresql": ("SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname = :login",
                       f"""CREATE ROLE "{name}" LOGIN REPLICATION PASSWORD '{_PASSWORD_MARKER}'"""),
        "mssql": ("SELECT count(*) FROM sys.server_principals WHERE name = :login",
                  f"CREATE LOGIN [{name}] WITH PASSWORD = '{_PASSWORD_MARKER}'"),
        "mysql": ("SELECT count(*) FROM mysql.user WHERE User = :login",
                  f"CREATE USER '{name}'@'%' IDENTIFIED BY '{_PASSWORD_MARKER}' REQUIRE SSL"),
    }[engine]
    if connection.execute(text(check), {"login": name}).scalar() != 0:
        raise _Manual("The proposed capture login already exists. Save a dedicated login or ask the DBA to resolve the conflict.")
    return create


def _grants(connection, source, login, relations, new, missing_signal):
    """Only the approved scope gets table grants. No existing server login is elevated."""
    engine, signal = source.engine, relations[-1]
    schema = signal.split(".")[0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.$#@-]{0,127}", login):
        raise _Manual("Have the DBA grant read access to the selected tables and read/insert access to the signal table.")
    grants = []
    if engine == "postgresql":
        if new or not connection.execute(text(
                "SELECT has_schema_privilege(:login, :schema, 'USAGE')"), {"login": login, "schema": schema}).scalar():
            grants.append(f'GRANT USAGE ON SCHEMA "{schema}" TO "{login}"')
        for table in relations:
            needed = ["SELECT", "INSERT"] if table == signal else ["SELECT"]
            missing = [right for right in needed if new or table == missing_signal or not connection.execute(text(
                "SELECT has_table_privilege(:login, :table, :right)"
            ), {"login": login, "table": table, "right": right}).scalar()]
            if missing:
                grants.append(f'GRANT {", ".join(missing)} ON {quoted_table(engine, table)} TO "{login}"')
    elif engine == "mysql":
        # Do not guess the host part of an existing MySQL account.
        if not new and login != resource_name(source, "cdc"):
            return []
        user = f"'{login}'@'%'"
        if new:
            grants.extend([f"GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO {user}",
                           f"GRANT SELECT ON performance_schema.global_variables TO {user}"])
        for table in relations:
            needed = {"SELECT", "INSERT"} if table == signal else {"SELECT"}
            if not new and table != missing_signal:
                _, name = table.split(".")
                needed -= set(connection.execute(text(
                    "SELECT PRIVILEGE_TYPE FROM information_schema.TABLE_PRIVILEGES "
                    "WHERE GRANTEE = :grantee AND TABLE_SCHEMA = :ns AND TABLE_NAME = :name"
                ), {"grantee": user, "ns": schema, "name": name}).scalars())
            if needed:
                grants.append(f"GRANT {', '.join(sorted(needed))} ON {quoted_table(engine, table)} TO {user}")
    elif engine == "mssql":
        if new:
            database = decrypt_access_blob(source.access_ciphertext)["database"]
            if not re.fullmatch(r"[A-Za-z0-9_$#@]{1,128}", database):
                raise _Manual("Check the SQL Server database name with the DBA.")
            grants.extend([
                f"CREATE USER [{login}] FOR LOGIN [{login}]",
                f"GRANT VIEW SERVER STATE TO [{login}]",
                f"USE [msdb]\nCREATE USER [{login}] FOR LOGIN [{login}]\n"
                f"GRANT SELECT ON [dbo].[cdc_jobs] TO [{login}]\nUSE [{database}]",
                *[f"GRANT SELECT ON [cdc].[{name}] TO [{login}]" for name in
                  ("change_tables", "captured_columns", "lsn_time_mapping", "ddl_history")],
            ])
        for table in relations:
            rights = ["SELECT", "INSERT"] if table == signal else ["SELECT"]
            missing = [right for right in rights if new or table == missing_signal or not connection.execute(text(
                "SELECT count(*) FROM sys.database_permissions WHERE major_id = OBJECT_ID(:table) "
                "AND grantee_principal_id = USER_ID(:login) AND permission_name = :right "
                "AND minor_id = 0 AND state IN ('G','W')"
            ), {"table": table, "login": login, "right": right}).scalar()]
            if missing:
                grants.append(f"GRANT {', '.join(missing)} ON {quoted_table(engine, table)} TO [{login}]")
    elif missing_signal and login.upper() != schema:
        if not re.fullmatch(r"[A-Z][A-Z0-9_$#]{0,127}", login.upper()):
            raise _Manual("Ask the Oracle DBA to grant access to the signal table.")
        grants.append(f'GRANT SELECT, INSERT ON {quoted_table(engine, signal)} TO "{login.upper()}"')
    return grants


def _plan(connection, source, tables, signal, admin):
    engine = source.engine
    new = not source.capture_credential_ciphertext
    actions = []
    impacts = []
    relations = [*tables, signal]
    for table in tables:
        inspect_table(connection, engine, table)
    missing = signal if not relation_id(connection, engine, signal) else None
    if missing:
        impacts.append("signal")
        actions.append(f"CREATE TABLE {quoted_table(engine, signal)} {_CREATE_SIGNAL[engine]}")
    else:
        layout = inspect_table(connection, engine, signal)
        expected = ["ID", "TYPE", "DATA"] if engine == "oracle" else ["id", "type", "data"]
        if (list(layout["columns"]) != expected or set(layout["columns"].values()) != {"text"}
                or layout["key_columns"] != expected[:1]):
            raise _Manual(f"Existing signal table {signal} has a conflicting definition. Have the DBA inspect it.")
    before = len(actions)
    if engine == "postgresql":
        actions.extend(_postgresql(connection, source, relations))
    elif engine == "mssql":
        actions.extend(_mssql(connection, relations, missing))
    elif engine == "oracle":
        actions.extend(_oracle(connection, relations))
    if len(actions) > before:
        impacts.append(engine)
    if admin:
        if new:
            impacts.append("login")
            login = resource_name(source, "cdc")
            actions.append(_new_account(connection, engine, login))
        else:
            login = json.loads(decrypt_secret(source.capture_credential_ciphertext))["username"]
        grants = _grants(connection, source, login, relations, new, missing)
        if grants:
            impacts.append("grants")
            actions.extend(grants)
    return actions, impacts


def _digest(*values):
    body = json.dumps(values, separators=(",", ":"))
    key = get_settings().refraq_secrets_master_key
    if not key:
        raise _Manual("Set up encrypted credential storage before preparing capture.")
    return hmac.new(key.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]


def _apply(connection, source, session, actions, actor):
    generated = None
    if source.engine == "mssql":
        # SQL Server excludes sp_cdc_enable_db from explicit transactions.
        connection.commit()
        connection.execution_options(isolation_level="AUTOCOMMIT")
    complete = True
    try:
        for statement in actions:
            if _PASSWORD_MARKER in statement:
                password = "Rf!" + secrets.token_hex(24)
                login = resource_name(source, "cdc")
                # Use the native cursor for DDL with a secret so SQLAlchemy statement
                # logging and exception formatting never see a generated password.
                driver = connection.connection.driver_connection
                secret = password
                if source.engine == "postgresql":
                    secret = driver.pgconn.encrypt_password(password.encode(), login.encode(), b"scram-sha-256").decode()
                with driver.cursor() as cursor:
                    cursor.execute(statement.replace(_PASSWORD_MARKER, secret))
                generated = CaptureCredential(username=login, password=password)
            else:
                connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
        connection.commit()
    except Exception:
        # DDL on these engines may already have committed the new login.
        # Keep its credential encrypted so a failed grant can be retried.
        if not generated or source.engine not in {"mysql", "mssql"}:
            raise
        complete = False
    if generated:
        from backend.metadata.sources.service import _update_source_on
        _update_source_on(
            source, session=session, name=None, description=..., status=None, engine=None, access=...,
            capture_credential=generated, snapshot_window=..., patch_fields={"capture_credential"},
            actor_user_id=actor[0], actor_token_id=actor[1],
        )
    return complete


def _run(source, data, request, actor, session, result):
    if source.status != "active":
        raise _Manual("Enable the Source before preparing capture.")
    tables = selected_names(source, request.tables)
    signal = result["signal_table"] = signal_table(source)
    admin = None
    if request.admin_username:
        admin = dict(username=request.admin_username.get_secret_value(),
                     password=request.admin_password.get_secret_value())
    if not source.capture_credential_ciphertext:
        if source.engine == "oracle":
            raise _Manual("Have the DBA provision an Oracle mining user with CDB and PDB grants, then save the capture login.")
        if not admin:
            raise _Manual("Save a dedicated capture login or supply a one-time administrator login to create one.")
    ca = data.get("identities", {}).get("source", {}).get("ca")
    if not ca and source.engine == "postgresql":
        ca = decrypt_access_blob(source.access_ciphertext).get("ssl_root_cert")
    binding = _digest(source.id, source.engine, source.access_ciphertext, source.capture_revision,
                      actor, tables, admin and admin["username"], ca)
    if request.confirm and not hmac.compare_digest(request.confirm[:32], binding):
        raise _Manual("The Source or selection changed. Preview the actions and confirm again.")
    with TemporaryDirectory() as directory:
        path = install(directory, "source.ca", ca) if ca else None
        tls = {"ca_file": path}
        if source.engine == "postgresql":
            tls = {"sslmode": "verify-full", "sslrootcert": path or ssl.get_default_verify_paths().cafile or "system"}
        with source_connection(source, tls, admin) as connection:
            actions, impacts = _plan(connection, source, tables, signal, admin)
            result.update(actions=actions, impacts=impacts, table_count=len(tables))
            if not actions:
                result["status"] = "ready"
                return
            token = binding + _digest(binding, actions)
            if not request.confirm:
                result.update(status="preview", confirmation=token)
                return
            if not hmac.compare_digest(request.confirm, token):
                raise _Manual("The preparation plan changed. Preview the current actions and confirm again.")
            if _apply(connection, source, session, actions, actor):
                result["status"] = "applied"
            else:
                result["guidance"] = ["The login was created but some grants failed. Check privileges and preview again."]


def prepare_source(source, data, request: PreparationRequest, *, actor=(None, None)):
    """The caller authorizes the Source and table selection. Only confirmation may issue DDL."""
    result = dict(status="blocked", actions=[], guidance=[], confirmation=None, signal_table="")
    try:
        if request.confirm:
            with source_control_transaction(source.id) as (session, current):
                _run(current, data, request, actor, session, result)
        else:
            _run(source, data, request, actor, None, result)
    except _Manual as exc:
        result["guidance"] = [str(exc)]
    except TablePrerequisiteFailed as exc:
        result["guidance"] = [
            f"Check the primary key and supported column types for {exc.table} and grant access to its metadata."
        ]
    except Exception:
        result["status"] = "blocked"
        result["guidance"] = [
            "Check the source CA, login and database privileges. Preview again to check for partially applied changes."
            if request.confirm else "Check the source CA, login, selected tables and database privileges."
        ]
    return result
