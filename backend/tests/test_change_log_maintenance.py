"""Offline Change Log maintenance against a disposable entity database."""

import json
import os

import pytest
from sqlalchemy import create_engine, make_url
from sqlalchemy.exc import OperationalError

from backend.entity.change_log_maintenance import main
from backend.tests.entity_pg import bootstrapped_entity_database


def test_execute_requires_explicit_confirmation() -> None:
    with pytest.raises(SystemExit) as error:
        main(["--execute", "--database", "refraq_entity", "--free-bytes", "100"])
    assert error.value.code == 2


@pytest.mark.integration
def test_maintenance_checks_target_and_rewrites_only_on_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = os.getenv(
        "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
        "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
    )
    probe = create_engine(url)
    try:
        with probe.connect():
            pass
    except OperationalError:
        pytest.skip("Postgres not available")
    finally:
        probe.dispose()
    with bootstrapped_entity_database(url, "refraq_cl_maint") as db:
        monkeypatch.setenv("ENTITY_ADMIN_DATABASE_URL", db.admin_url)
        name = make_url(db.admin_url).database
        assert name
        engine = create_engine(db.owner_url)
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP INDEX entity_change_log.change_log_entry_commit")
            conn.exec_driver_sql(
                "CREATE INDEX change_log_entry_commit ON entity_change_log.entry "
                "(entity_id, commit_seq)"
            )
            conn.exec_driver_sql(
                "INSERT INTO entity_change_log.entry "
                "(entity_id, physical_table, operation, seq, occurred_at, image) "
                "SELECT 'e', 'p', 'insert', i, now(), '{}'::jsonb FROM generate_series(1, 100) i"
            )
        assert main([]) == 0
        before = json.loads(capsys.readouterr().out)["before"]
        assert before["predicate"] is None
        args = ["--execute", "--backup-confirmed", "--database", name, "--free-bytes"]
        space = str(before["minimum_free_bytes"] + 1024 * 1024)
        assert main([*args, "1"]) == 1
        assert main([*args, space, "--database", "wrong"]) == 1
        with engine.begin() as conn:
            conn.exec_driver_sql("SELECT 1 FROM entity_change_log.entry LIMIT 1")
            assert main([*args, space]) == 1
        assert "drain Change Log locks" in capsys.readouterr().err
        assert main([*args, space]) == 0
        first, result = map(json.loads, capsys.readouterr().out.splitlines())
        assert first["before"]["filenode"] == before["filenode"]
        assert first["before"]["predicate"] is None
        assert result["after"]["predicate"] == "(commit_seq IS NOT NULL)"
        assert result["after"]["filenode"] != before["filenode"]
        assert result["verified_rows"] == 100
        engine.dispose()
