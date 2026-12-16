"""SQL the entity bootstrap emits. No database connection."""

from __future__ import annotations

from typing import cast

import pytest
from sqlalchemy.engine import Connection

from backend.entity.bootstrap import (
    BootstrapPlanError,
    LegacyRelation,
    acl_statements,
    extension_statements,
    move_statements,
    open_entity_sql_statements,
    profile_page_statements,
    retire_channel_reader_statements,
    retire_open_reader_statements,
    role_statements,
    schema_statements,
    secure_existing_table_statements,
)
from backend.entity.change_order import ensure_commit_order
from backend.entity.ddl import (
    ACL_OWNER_ROLE,
    ENTITY_OWNER_ROLE,
    ENTITY_SCHEMAS,
    EXPOSURE_OWNER_ROLE,
    OPEN_EXPOSURE_OWNER_ROLE,
    OPEN_READER_ROLE,
    READER_ROLE,
    ident,
)


class _ScalarResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _CommitOrderConnection:
    def __init__(self, *, commit_seq_exists: bool, counter_exists: bool) -> None:
        self._catalog_results = iter((commit_seq_exists, counter_exists))
        self.statements: list[str] = []

    def execute(self, _statement: object, _params: object) -> _ScalarResult:
        return _ScalarResult(next(self._catalog_results))

    def exec_driver_sql(self, statement: str) -> None:
        self.statements.append(statement)


@pytest.mark.parametrize(
    ("commit_seq_exists", "counter_exists", "backfill", "counter_seed"),
    [(True, True, False, False), (False, True, True, True), (True, False, False, True)],
)
def test_commit_order_bootstrap_reconciles_only_missing_structures(
    commit_seq_exists: bool,
    counter_exists: bool,
    backfill: bool,
    counter_seed: bool,
) -> None:
    connection = _CommitOrderConnection(
        commit_seq_exists=commit_seq_exists,
        counter_exists=counter_exists,
    )
    ensure_commit_order(cast(Connection, connection))
    assert any(statement.startswith("LOCK TABLE") for statement in connection.statements) == (
        backfill or counter_seed
    )
    assert any(
        'UPDATE "entity_change_log"."entry" AS e SET commit_seq' in statement
        for statement in connection.statements
    ) == backfill
    assert any(
        statement.startswith('INSERT INTO "entity_change_log"."commit_counter"')
        for statement in connection.statements
    ) == counter_seed


def test_role_statements_create_then_alter_and_quote_passwords() -> None:
    created = role_statements(
        owner_password="o'brien",
        reader_password="r",
        signer_password="s",
        existing=frozenset(),
    )
    assert created[0].startswith(f'CREATE ROLE "{ENTITY_OWNER_ROLE}"')
    assert "PASSWORD 'o''brien'" in created[0]
    assert "LOGIN" in created[0]
    assert "NOSUPERUSER" in created[0]
    assert "NOBYPASSRLS" in created[0]
    assert "NOINHERIT" in created[0]
    reader = next(stmt for stmt in created if stmt.startswith(f'CREATE ROLE "{READER_ROLE}"'))
    assert "LOGIN" in reader
    altered = role_statements(
        owner_password="x",
        reader_password="y",
        signer_password="s",
        existing=frozenset({ENTITY_OWNER_ROLE, READER_ROLE}),
    )
    assert altered[0].startswith(f'ALTER ROLE "{ENTITY_OWNER_ROLE}"')
    assert any("default_transaction_read_only = on" in stmt for stmt in altered)
    assert any("statement_timeout" in stmt for stmt in altered)
    with pytest.raises(BootstrapPlanError):
        role_statements(
            owner_password="a\x00b",
            reader_password="y",
            signer_password="s",
            existing=frozenset(),
        )


def test_schema_statements_hide_entity_data_from_the_reader() -> None:
    sql = "\n".join(schema_statements())
    for name in ENTITY_SCHEMAS:
        assert f"CREATE SCHEMA IF NOT EXISTS {ident(name)}" in sql
    assert f'REVOKE ALL ON SCHEMA "entity_data" FROM "{READER_ROLE}"' in sql
    assert f'GRANT USAGE ON SCHEMA "entity_exposure" TO "{READER_ROLE}"' in sql
    assert f'GRANT USAGE ON SCHEMA "entity_data" TO "{EXPOSURE_OWNER_ROLE}", "{OPEN_EXPOSURE_OWNER_ROLE}"' in sql
    assert f'GRANT USAGE, CREATE ON SCHEMA "entity_exposure" TO "{OPEN_EXPOSURE_OWNER_ROLE}"' in sql
    assert f'GRANT USAGE ON SCHEMA "entity_access" TO "{READER_ROLE}"' in sql
    assert f'GRANT USAGE ON SCHEMA "acl" TO "{ENTITY_OWNER_ROLE}", "{EXPOSURE_OWNER_ROLE}", "{OPEN_EXPOSURE_OWNER_ROLE}", "{READER_ROLE}"' in sql
    assert OPEN_READER_ROLE not in sql
    assert "refraq_channel_reader" not in sql
    assert 'CREATE ON SCHEMA "entity_data"' not in sql


def test_retire_channel_reader_only_when_the_role_exists() -> None:
    assert retire_channel_reader_statements(frozenset()) == []
    dropped = retire_channel_reader_statements(frozenset({"refraq_channel_reader"}))
    assert dropped == [
        'DROP OWNED BY "refraq_channel_reader"',
        'DROP ROLE "refraq_channel_reader"',
    ]


def test_acl_statements_are_definer_stable_and_fail_closed() -> None:
    sql = acl_statements(pgcrypto_schema=None)
    text = "\n".join(sql)
    assert "CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA \"acl\"" in text
    assert "pg_trgm" not in text
    assert "pg_stat_statements" not in text
    assert "slot IN (1, 2)" in text
    assert "SECURITY DEFINER STABLE PARALLEL SAFE" in text
    assert "search_path = pg_catalog, pg_temp" in text
    for fn_name in ("acl.install_key(", "acl.ensure_signing_key()"):
        body = next(stmt for stmt in sql if f"FUNCTION {fn_name}" in stmt)
        assert "PARALLEL SAFE" not in body
    for name in (
        "acl.grant_active(text)",
        "acl.rev_ok(text, integer)",
        "acl.subject_text(text)",
        "acl.subject_text_array(text)",
        "acl.mask_partial(text, integer, integer)",
        "acl.mask_email(text)",
        "acl.mask_hash(text)",
        "acl.mask_redact(text)",
    ):
        assert f"GRANT EXECUTE ON FUNCTION {name}" in text
        assert READER_ROLE in next(
            stmt for stmt in sql if stmt.startswith(f"GRANT EXECUTE ON FUNCTION {name}")
        )
    assert not any(
        stmt.startswith("GRANT EXECUTE ON FUNCTION acl.ctx_payload()") for stmt in sql
    )
    assert not any("sql_sig_ok" in stmt and stmt.startswith("CREATE ") for stmt in sql)
    assert any(stmt.startswith("DROP FUNCTION IF EXISTS acl.sql_sig_ok(") for stmt in sql)
    grant_active = next(
        stmt for stmt in sql if stmt.startswith("GRANT EXECUTE ON FUNCTION acl.grant_active(")
    )
    assert OPEN_EXPOSURE_OWNER_ROLE in grant_active
    assert READER_ROLE in grant_active
    assert f'OWNER TO "{ACL_OWNER_ROLE}"' in text
    moved = "\n".join(acl_statements(pgcrypto_schema="public"))
    assert "ALTER EXTENSION pgcrypto SET SCHEMA \"acl\"" in moved
    assert "CREATE EXTENSION" not in moved
    assert "pg_trgm" not in moved
    assert "pg_stat_statements" not in moved


def test_extension_statements_put_pg_trgm_in_entity_data() -> None:
    fresh = extension_statements(pg_trgm_schema=None)
    assert fresh[0] == 'CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA "entity_data"'
    assert "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" in fresh[1]
    assert "EXCEPTION WHEN OTHERS THEN NULL" in fresh[1]

    relocated = extension_statements(pg_trgm_schema="public")
    assert relocated[0] == 'ALTER EXTENSION pg_trgm SET SCHEMA "entity_data"'
    assert "pg_stat_statements" in relocated[1]
    assert "pgcrypto" not in "\n".join(relocated)

    settled = extension_statements(pg_trgm_schema="entity_data")
    assert settled == [
        "DO $refraq_ext$ BEGIN "
        "CREATE EXTENSION IF NOT EXISTS pg_stat_statements; "
        "EXCEPTION WHEN OTHERS THEN NULL; END $refraq_ext$"
    ]


def test_profile_page_is_definer_and_granted_only_to_the_reader() -> None:
    sql = profile_page_statements()
    text = "\n".join(sql)
    assert "SECURITY DEFINER" in text
    assert "search_path = pg_catalog, pg_temp" in text
    assert f'OWNER TO "{EXPOSURE_OWNER_ROLE}"' in text
    assert "p_limit IS NULL OR p_limit < 1 THEN" in text
    assert "p_limit >" not in text
    assert "p_offset < 0" in text
    assert "p_offset >" not in text
    assert any(
        stmt.startswith("GRANT EXECUTE ON FUNCTION entity_access.profile_page(")
        and "text, text)" in stmt
        and READER_ROLE in stmt
        for stmt in sql
    )
    granted_count = [
        stmt
        for stmt in sql
        if stmt.startswith("GRANT EXECUTE ON FUNCTION entity_access.profile_count(")
    ]
    assert len(granted_count) == 1
    assert READER_ROLE in granted_count[0]
    assert not any(
        stmt.startswith("GRANT EXECUTE ON FUNCTION entity_access.profile_page_sql")
        or stmt.startswith("GRANT EXECUTE ON FUNCTION entity_access.profile_count_sql")
        or stmt.startswith("GRANT EXECUTE ON FUNCTION entity_access.profile_filter")
        for stmt in sql
    )


def test_open_entity_sql_is_retired() -> None:
    sql = open_entity_sql_statements()
    assert sql == [
        "DROP FUNCTION IF EXISTS entity_access.open_entity_sql(text, text, text[], integer, text, bigint, bytea)",
        "DROP FUNCTION IF EXISTS entity_access.open_entity_sql(text, text, text[], text, bigint, bytea)",
    ]
    assert retire_open_reader_statements(frozenset()) == []
    assert retire_open_reader_statements(frozenset({OPEN_READER_ROLE})) == [
        f'DROP OWNED BY "{OPEN_READER_ROLE}"',
        f'DROP ROLE "{OPEN_READER_ROLE}"',
    ]


def test_move_and_secure_statements() -> None:
    assert move_statements("entity_data", [LegacyRelation("t", "r")], occupied=frozenset()) == []
    with pytest.raises(BootstrapPlanError, match="already holds"):
        move_statements(
            "public",
            [LegacyRelation("widget__v1__0123456789abcdef", "r")],
            occupied=frozenset({"widget__v1__0123456789abcdef"}),
        )
    moved = move_statements(
        "public",
        [
            LegacyRelation("stem", "v"),
            LegacyRelation("stem__v1__0123456789abcdef", "r"),
        ],
        occupied=frozenset(),
    )
    assert moved[0].startswith("ALTER TABLE")
    assert moved[1].startswith("ALTER VIEW")
    secured = "\n".join(
        secure_existing_table_statements(["stem__v1__0123456789abcdef"], ["stem"])
    )
    assert "ENABLE ROW LEVEL SECURITY" in secured
    assert "FORCE ROW LEVEL SECURITY" in secured
    assert 'TO "refraq_exposure_owner" USING (true)' in secured
    assert 'FOR ALL TO "refraq_entity_owner"' in secured
    assert 'OWNER TO "refraq_entity_owner"' in secured
    assert f'GRANT SELECT ON "entity_data"."stem__v1__0123456789abcdef" TO "{OPEN_EXPOSURE_OWNER_ROLE}"' in secured
    assert "refraq_open_exposure_owner\" USING (true)" not in secured
