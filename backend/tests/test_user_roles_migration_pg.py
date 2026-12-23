"""0139 copies single-Role assignments onto user_roles without changing grants.

Skipped when the integration server is not reachable. Does not start Docker.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration

_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_BEFORE = "0138_permission_catalog"


def _postgres_available() -> bool:
    engine = create_engine(_MAINTENANCE_DATABASE_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
    finally:
        engine.dispose()


def _config(database_url: str) -> Config:
    cfg = Config(str(_BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    cfg.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    return cfg


def test_0139_preserves_single_role_assignments_and_grants() -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available")
    database = f"refraq_urole_{uuid.uuid4().hex[:8]}"
    maintenance = create_engine(_MAINTENANCE_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with maintenance.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{database}"'))
    url = make_url(_MAINTENANCE_DATABASE_URL).set(database=database)
    database_url = url.render_as_string(hide_password=False)
    engine = create_engine(database_url)
    try:
        command.upgrade(_config(database_url), _BEFORE)
        now = datetime.now(timezone.utc)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO roles (id, key, name, permissions, locked, created_at, revision) "
                    "VALUES "
                    "('role_consumer', 'data_consumer', 'Consumer', CAST(:consumer AS jsonb), false, 0, 1), "
                    "('role_manager', 'policy_manager', 'Manager', CAST(:manager AS jsonb), false, 0, 1)"
                ),
                {
                    "consumer": json.dumps(["entity:data_read"]),
                    "manager": json.dumps(["entity:access_manage_assigned"]),
                },
            )
            user_columns = {column["name"] for column in inspect(conn).get_columns("users")}
            extras = ""
            values = ""
            params: dict[str, object] = {"now": now}
            if "email" in user_columns:
                extras += ", email"
                values += ", NULL"
            if "locale" in user_columns:
                extras += ", locale"
                values += ", 'en-US'"
            conn.execute(
                text(
                    "INSERT INTO users (id, account, display_name, password_hash, role_id, "
                    f"status, identity_source, created_at{extras}) VALUES "
                    "('usr_one', 'one', 'One', 'hash', 'role_consumer', 'active', 'local', :now"
                    f"{values}), "
                    "('usr_two', 'two', 'Two', 'hash', 'role_manager', 'active', 'local', :now"
                    f"{values}), "
                    "('usr_none', 'none', 'None', 'hash', NULL, 'active', 'local', :now"
                    f"{values})"
                ),
                params,
            )
            before_grants = conn.execute(
                text("SELECT COUNT(*) FROM entity_access_grants")
            ).scalar_one()
            before_memberships = conn.execute(
                text("SELECT COUNT(*) FROM entity_memberships")
            ).scalar_one()
        command.upgrade(_config(database_url), "head")
        with engine.connect() as conn:
            columns = {column["name"] for column in inspect(conn).get_columns("users")}
            assert "role_id" not in columns
            assert "roles_revision" in columns
            assignments = {
                (row[0], row[1])
                for row in conn.execute(text("SELECT user_id, role_id FROM user_roles"))
            }
            assert assignments == {
                ("usr_one", "role_consumer"),
                ("usr_two", "role_manager"),
            }
            revisions = {
                row[0]: row[1]
                for row in conn.execute(text("SELECT id, roles_revision FROM users"))
            }
            assert revisions["usr_one"] == 1
            assert revisions["usr_none"] == 1
            after_grants = conn.execute(
                text("SELECT COUNT(*) FROM entity_access_grants")
            ).scalar_one()
            after_memberships = conn.execute(
                text("SELECT COUNT(*) FROM entity_memberships")
            ).scalar_one()
            assert after_grants == before_grants
            assert after_memberships == before_memberships
            audit = conn.execute(
                text(
                    "SELECT detail FROM audit_events WHERE action = 'user_roles.migrate'"
                )
            ).scalar_one()
            assert audit["copied"] == 2
    finally:
        engine.dispose()
        with maintenance.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": database},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        maintenance.dispose()
