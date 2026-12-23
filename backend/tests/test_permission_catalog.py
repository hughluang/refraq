"""Frozen 0137 capability oracle and 0138 preservation checks."""

import json
import os
from importlib import import_module
from itertools import product
from pathlib import Path
from typing import get_args

import pytest
import sqlalchemy as sa

from backend.admin.oauth.exchange import build_delegation_catalog
from backend.admin.permissions import (
    ALL_PERMISSIONS,
    FORBIDDEN_DELEGATED_SCOPES,
    PERMISSION_CATALOG,
    Permission,
)
from backend.admin.principal import ResourceSurface

migration = import_module("backend.alembic.versions.0138_permission_catalog")
OLD = ("entity:read", "entity:write", "metadata:read", "metadata:write", "jobs:run")
NEW = (
    "dictionary:read",
    "dictionary:write",
    "type_mapping:read",
    "type_mapping:write",
    "jobs:read",
)


def test_catalog_contract():
    assert get_args(Permission) == ALL_PERMISSIONS
    assert len(set(ALL_PERMISSIONS)) == len(PERMISSION_CATALOG) == 61
    assert ALL_PERMISSIONS[-5:] == NEW
    root = Path(__file__).parents[2]
    business = (
        (root / "docs/business-login-auth.md")
        .read_text()
        .split("## 8. Permission Evaluation Rule")[1]
        .split("Rules:")[0]
    )
    assert all(f"`{key}`" in business for key in ALL_PERMISSIONS)
    for locale in ("en-US", "zh-CN"):
        messages = json.loads(
            (
                Path(__file__).parents[2]
                / "frontend"
                / "src"
                / "locales"
                / locale
                / "common.json"
            ).read_text()
        )
        for item in PERMISSION_CATALOG:
            assert messages["roles.label." + item.key.replace(":", ".")]
            assert messages["roles.group." + item.group]
            assert messages["roles.level." + item.access_level]
            assert all(messages["roles.scope." + scope] for scope in item.scope)
    for surface in build_delegation_catalog(None)["surfaces"]:
        scopes = {s["key"]: s for s in surface["scopes"]}
        assert set(scopes).intersection(NEW) == (
            set(NEW) if surface["id"] == "api" else set()
        )
        assert {k for k, v in scopes.items() if v["read_preset"]} == {
            k for k in scopes if k.endswith(":read") or k == "query:run"
        }
        if "query:run" in scopes:
            assert scopes["query:run"]["data_access"]


def test_legacy_role_client_matrix():
    subsets = [
        [key for i, key in enumerate(OLD) if bits & (1 << i)] for bits in range(32)
    ]
    for role, client in product(subsets, repeat=2):
        # Oracle uses pre-split operation requirements independently of migration.SPLITS.
        legacy = set(role) & set(client)
        user = frozenset(migration.expanded(role))
        allowed = tuple(migration.expanded(client))
        permitted = (
            user & frozenset(allowed) & ResourceSurface.API.ceiling
        ) - FORBIDDEN_DELEGATED_SCOPES
        granted = permitted
        expected = legacy | {
            new for old, new in zip(OLD, NEW, strict=True) if old in legacy
        }
        assert granted == expected
        assert set(role) == user.difference(NEW)
        assert migration.expanded(list(allowed)) == list(allowed)
        if client:
            requested = set(client)
            assert permitted & requested == legacy
        # Previously issued scope ceilings stay frozen even after role/client expansion.
        assert user.intersection(allowed).intersection(legacy) == legacy
        for surface in ResourceSurface:
            if surface != ResourceSurface.API:
                granted_on_surface = (
                    user & frozenset(allowed) & surface.ceiling
                ) - FORBIDDEN_DELEGATED_SCOPES
                assert granted_on_surface == legacy & surface.ceiling


@pytest.mark.integration
def test_postgres_permission_migration():
    url = os.getenv("REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL")
    if not url:
        pytest.skip("PostgreSQL integration URL required")
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL search_path TO pg_temp")
        conn.exec_driver_sql(
            "CREATE TEMP TABLE roles(id text,key text,permissions jsonb) ON COMMIT DROP"
        )
        conn.exec_driver_sql(
            "CREATE TEMP TABLE oauth_clients(id text,allowed_surfaces jsonb,allowed_scopes jsonb) ON COMMIT DROP"
        )
        conn.exec_driver_sql(
            "CREATE TEMP TABLE audit_events(id text,created_at timestamptz, resource_type text,resource_id text,action text,result text,detail jsonb) ON COMMIT DROP"
        )
        conn.execute(
            sa.text(
                """INSERT INTO roles VALUES ('1','operator','["jobs:run"]'),('2','super_admin','["jobs:run"]'),('3','custom','["entity:write"]')"""
            )
        )
        conn.execute(
            sa.text(
                """INSERT INTO oauth_clients VALUES ('1','["metadata_mcp"]','["metadata:read"]'), ('2','["metadata_mcp","api"]','["metadata:read"]')"""
            )
        )
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        assert conn.exec_driver_sql(
            "SELECT permissions,revision FROM roles ORDER BY id"
        ).all() == [
            (["jobs:run", "jobs:read"], 1),
            (["jobs:run"], 1),
            (["entity:write", "dictionary:write"], 1),
        ]
        assert conn.exec_driver_sql(
            "SELECT allowed_scopes FROM oauth_clients ORDER BY id"
        ).scalars().all() == [["metadata:read"], ["metadata:read", "type_mapping:read"]]
        event = conn.exec_driver_sql(
            "SELECT detail FROM audit_events WHERE action='permission_catalog.migrate'"
        ).scalar_one()
        assert event["roles"]["changed"] == 2
        assert event["oauth_clients"]["added"]["type_mapping:read"] == 1


@pytest.mark.integration
def test_postgres_role_and_audit_share_transaction(monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy.orm import Session
    from backend.admin import role_store, roles
    from backend.admin.errors import RoleRevisionConflict

    url = os.getenv("REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL")
    if not url:
        pytest.skip("PostgreSQL integration URL required")
    with sa.create_engine(url).begin() as conn:
        conn.exec_driver_sql("SET LOCAL search_path TO pg_temp")
        conn.exec_driver_sql("""CREATE TEMP TABLE roles(id text primary key,key text unique,
            name text,permissions jsonb,revision int,locked boolean,created_at float) ON COMMIT DROP""")
        conn.exec_driver_sql("""CREATE TEMP TABLE audit_events(id text,created_at timestamptz,
            actor_user_id text,actor_token_id text,resource_type text,resource_id text,
            action text,result text,detail jsonb) ON COMMIT DROP""")

        @contextmanager
        def isolated_session():
            with (
                Session(bind=conn, join_transaction_mode="create_savepoint") as session,
                session.begin(),
            ):
                yield session

        monkeypatch.setattr(role_store, "session_scope", isolated_session)
        store = role_store.SqlRoleStore()
        created = roles.create_role(
            store,
            key="reader",
            name="Reader",
            permissions=["jobs:read"],
            actor_user_id="actor",
        )

        def update():
            return roles.update_role(
                store,
                created.id,
                base_revision=1,
                name="Runner",
                permissions=["jobs:run"],
                actor_user_id="actor",
                actor_token_id="token",
                validate=lambda role: None,
            )

        with monkeypatch.context() as patch:

            def fail(**kwargs):
                raise RuntimeError("audit failed")

            patch.setattr(roles, "persist_audit_event", fail)
            with pytest.raises(RuntimeError, match="audit failed"):
                update()
        assert store.get_by_id(created.id) == created
        assert update().revision == 2
        with pytest.raises(RoleRevisionConflict):
            update()
        assert conn.exec_driver_sql(
            "select action,actor_token_id from audit_events order by action"
        ).all() == [("role.create", None), ("role.update", "token")]
