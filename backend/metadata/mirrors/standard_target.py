"""Restricted PostgreSQL access for the built-in Source Mirror target."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path

from pydantic import SecretStr
from sqlalchemy import make_url, text

from backend.core.config import MIRROR_TARGET_ROLES, database_target
from backend.metadata.capture.runtime_store import protected_read
from backend.metadata.mirrors.errors import MirrorError


TARGET_DIRECTORY = Path("/run/refraq-mirror")
RUNTIME_DIRECTORY = Path("/run/refraq-capture")
RUNTIME_ROLE = "refraq_capture_runtime"


def configured_directory(variable, default):
    """Return a host directory from process env, or the site default."""
    value = os.environ.get(variable, "").strip()
    return Path(value) if value else Path(default)


def target_directory():
    return configured_directory("REFRAQ_MIRROR_DIR", TARGET_DIRECTORY)


def runtime_directory():
    return configured_directory("REFRAQ_CAPTURE_LOGIN_DIR", RUNTIME_DIRECTORY)


@dataclass(frozen=True)
class _ProvisionedTarget:
    gateway_url: SecretStr
    applier_url: SecretStr
    timeout_ms: int = 10000
    connect_timeout_seconds: int = 5


def standard_policy(settings):
    """Use only installer-owned connections on the same cluster as Management."""
    directory = target_directory()
    if settings.store_backend != "persistent" or not directory.exists():
        return None
    try:
        management = database_target(settings.database_url)
        urls = []
        for role in MIRROR_TARGET_ROLES:
            value = protected_read(directory / f"{role}.url").decode()
            url = make_url(value)
            if (
                url.drivername != "postgresql+psycopg" or url.username != role or not url.password
                or database_target(value) != (*management[:2], "refraq_entity")
                or url.database == management[2] or set(url.query) - {"sslmode", "sslrootcert"}
            ):
                raise ValueError
            urls.append(SecretStr(value))
        return _ProvisionedTarget(*urls)
    except Exception:
        raise MirrorError("MIRROR_READ_UNAVAILABLE", 503) from None


def _encode(value):
    return json.dumps(value, default=asdict, allow_nan=False)


class StandardTarget:
    """One target transaction per call. Only the restricted applier can call these functions."""

    def __init__(self, engine):
        self.engine = engine

    def _call(self, statement, **params):
        with self.engine.begin() as connection:
            return connection.execute(text(statement), params).scalar_one()

    def prepare(self, *, mirror_id, table_identity, history_epoch, operation_id, authority):
        request = dict(mirror_id=mirror_id, table_identity=table_identity, history_epoch=history_epoch,
                       operation_id=operation_id, authority=authority)
        return self._call("SELECT source_mirror_state.prepare_standard(CAST(:request AS jsonb))",
                          request=_encode(request))

    def allocate(self, *, mirror_id, generation_id, authority, table_identity, history_epoch, operation_id,
                 schema_fingerprint, columns, key_columns, partition_identity, start_offset):
        if type(start_offset) is not int:
            raise ValueError("Invalid start offset")
        request = dict(mirror_id=mirror_id, generation_id=generation_id, authority=authority,
                       table_identity=table_identity, history_epoch=history_epoch, operation_id=operation_id,
                       schema_fingerprint=schema_fingerprint, columns=list(columns.items()), key_columns=key_columns,
                       partition_identity=partition_identity, start_offset=start_offset)
        return self._call("SELECT source_mirror_state.allocate_standard(CAST(:request AS jsonb))",
                          request=_encode(request))

    def metadata(self, generation_id):
        return self._call("SELECT source_mirror_state.delivery_metadata(:generation)", generation=generation_id)

    def publish(self, *, authority, generation_id, operation_id, end_exclusive):
        if type(end_exclusive) is not int or end_exclusive < 0:
            raise ValueError("Invalid end offset")
        return self._call(
            "SELECT source_mirror_state.publish_standard(:operation, CAST(:authority AS jsonb), :generation, :boundary)",
            operation=operation_id, authority=_encode(authority), generation=generation_id, boundary=end_exclusive,
        )

    def observe(self, generation_id):
        return self._call("SELECT source_mirror_state.observe_standard(:generation)", generation=generation_id)

    def row_count(self, mirror_id):
        with self.engine.begin() as connection:
            connection.execute(text("SET LOCAL statement_timeout = '3s'"))
            return connection.execute(
                text("SELECT source_mirror_state.diagnostic_row_count(:mirror)"), {"mirror": mirror_id},
            ).scalar_one()
