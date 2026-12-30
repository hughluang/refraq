"""Standard CDC target contract. Native cases require an explicitly disposable PostgreSQL cluster."""

from dataclasses import replace
import os
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from backend.metadata.mirrors import standard_target
from backend.metadata.mirrors.application import Application
from backend.metadata.mirrors.bootstrap import install
from backend.metadata.mirrors.errors import MirrorError
from backend.metadata.mirrors.standard_target import StandardTarget
from backend.metadata.mirrors.types import Authority, PartitionIdentity, Record


AUTHORITY = Authority("src", "binding", 1, "runtime", 1, 1, "1")
PARTITION = PartitionIdentity("cluster", "topic", 0)
FENCE = dict(mirror_id="mir_" + "a" * 32, table_identity="orders", history_epoch="epoch", authority=AUTHORITY)
GENERATION = dict(**FENCE, operation_id="open", generation_id="b" * 32,
                  schema_fingerprint="schema", columns={"quantity": "numeric(19,4)", "id": "bigint"},
                  key_columns=("id",), partition_identity=PARTITION, start_offset=-1)
GID = GENERATION["generation_id"]
PUBLISH = dict(authority=AUTHORITY, operation_id="open", generation_id=GID)


def test_builtin_target_only_uses_installer_owned_connections(tmp_path, monkeypatch):
    from backend.core.config import Settings

    settings = Settings(_env_file=None, REFRAQ_STORE_BACKEND="persistent",
                        DATABASE_URL="postgresql+psycopg://manager@internal/refraq",
                        REDIS_URL="redis://unused")
    monkeypatch.delenv("REFRAQ_MIRROR_DIR", raising=False)
    monkeypatch.setattr(standard_target, "TARGET_DIRECTORY", tmp_path)
    for role in ("refraq_mirror_applier", "refraq_mirror_gateway"):
        path = tmp_path / f"{role}.url"
        path.write_text(f"postgresql+psycopg://{role}:test@internal/refraq_entity")
        path.chmod(0o600)
    policy = standard_target.standard_policy(settings)
    assert "refraq_mirror_gateway" in policy.gateway_url.get_secret_value()
    assert "refraq_mirror_applier" in policy.applier_url.get_secret_value()
    path.chmod(0o644)
    with pytest.raises(MirrorError):
        standard_target.standard_policy(settings)
    path.chmod(0o600)
    path.write_text("postgresql+psycopg://refraq_mirror_gateway:test@unrelated/refraq_entity")
    with pytest.raises(MirrorError):
        standard_target.standard_policy(settings)


def test_local_mirror_directory_override(tmp_path, monkeypatch):
    from backend.core.config import Settings

    settings = Settings(_env_file=None, REFRAQ_STORE_BACKEND="persistent",
                        DATABASE_URL="postgresql+psycopg://manager@internal/refraq",
                        REDIS_URL="redis://unused")
    monkeypatch.setenv("REFRAQ_MIRROR_DIR", str(tmp_path))
    for role in ("refraq_mirror_applier", "refraq_mirror_gateway"):
        path = tmp_path / f"{role}.url"
        path.write_text(f"postgresql+psycopg://{role}:test@internal/refraq_entity")
        path.chmod(0o600)
    policy = standard_target.standard_policy(settings)
    assert "refraq_mirror_gateway" in policy.gateway_url.get_secret_value()


@pytest.fixture
def target():
    dsn = os.getenv("REFRAQ_MIRROR_PUBLICATION_TEST_DSN")
    if not dsn:
        pytest.skip("Set REFRAQ_MIRROR_PUBLICATION_TEST_DSN to a disposable PostgreSQL target")
    db = "cdc_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as maintenance:
        maintenance.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
        engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(
            dsn, dbname=db, options="-c role=refraq_mirror_applier"))
        try:
            with psycopg.connect(dsn, dbname=db) as admin:
                install(admin)
                install(admin)
            yield StandardTarget(engine)
        finally:
            engine.dispose()
            maintenance.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(db)))


def _apply(target, authority, offset, origin, generation=GID):
    return Application(target.engine).apply_batch(
        authority=authority, generation_id=generation, partition_identity=PARTITION,
        records=[Record(offset, "orders", "1", "upsert", origin, {"id": 7}, {"quantity": offset, "id": 7})],
    )


def test_empty_snapshot_is_replayable_and_requires_exact_boundary(target):
    ref = target.prepare(**FENCE, operation_id="start")
    assert ref == target.prepare(**FENCE, operation_id="start")
    assert target.allocate(**GENERATION) == target.allocate(**GENERATION) == GID
    assert target.metadata(GID)["fence_receipt"] == ref
    assert target.observe(GID) is None
    with pytest.raises(DBAPIError):
        target.publish(**PUBLISH, end_exclusive=1)
    first = target.publish(**PUBLISH, end_exclusive=0)
    assert target.publish(**PUBLISH, end_exclusive=0) == first
    assert first["end_offset"] == -1
    assert target.observe(GID)["certificate"]["evidence"] == first


def test_scope_change_fences_old_writer_preserving_committed_history(target):
    target.prepare(**FENCE, operation_id="start")
    target.allocate(**GENERATION)
    _apply(target, AUTHORITY, 0, "baseline")
    with pytest.raises(DBAPIError):
        target.publish(**PUBLISH, end_exclusive=0)
    first = target.publish(**PUBLISH, end_exclusive=1)
    new = replace(AUTHORITY, control_revision=2)
    ref = target.prepare(**dict(FENCE, authority=new), operation_id="change")
    with pytest.raises(DBAPIError):
        target.prepare(**FENCE, operation_id="start")
    with pytest.raises(DBAPIError):
        _apply(target, AUTHORITY, 1, "live")
    with pytest.raises(DBAPIError):
        _apply(target, new, 2, "live")
    for _ in range(2):
        _apply(target, new, 1, "live")
    observation = target.observe(GID)
    assert observation["certificate"]["evidence"] == first
    assert observation["allocation"]["fence_receipt"] == ref
    assert observation["history_bound"]["upper_bound"]["commit_seq"] == 1
    assert target.metadata(GID)["applied_offset"] == 1


def test_restricted_target_rejects_foreign_bindings_and_unsupported_types(target):
    with pytest.raises(DBAPIError):
        target.allocate(**GENERATION)
    target.prepare(**FENCE, operation_id="start")
    with pytest.raises(DBAPIError):
        target.prepare(**dict(FENCE, table_identity="another"), operation_id="start")
    for changed in (dict(columns={"id": "varchar(255)"}), dict(key_columns=["unknown"]),
                    dict(partition_identity=replace(PARTITION, partition=1))):
        with pytest.raises(DBAPIError):
            target.allocate(**dict(GENERATION, **changed))
    target.allocate(**GENERATION)
    with pytest.raises(DBAPIError):
        target.allocate(**dict(GENERATION, start_offset=0))
    with target.engine.begin() as db:
        assert not db.execute(text(
            "SELECT has_table_privilege(current_user,'source_mirror_state.mirrors','UPDATE')"
        )).scalar_one()
        assert not db.execute(text(
            "SELECT has_function_privilege('refraq_mirror_gateway', "
            "'source_mirror_state.allocate_standard(jsonb)','EXECUTE')"
        )).scalar_one()


def test_published_generation_refuses_same_epoch_allocate(target):
    target.prepare(**FENCE, operation_id="start")
    target.allocate(**GENERATION)
    _apply(target, AUTHORITY, 0, "baseline")
    target.publish(**PUBLISH, end_exclusive=1)
    new = replace(AUTHORITY, control_revision=2)
    target.prepare(**dict(FENCE, authority=new), operation_id="resume")
    with pytest.raises(DBAPIError):
        target.allocate(**dict(GENERATION, authority=new, generation_id="d" * 32, operation_id="reopen"))


def test_reopening_replaces_history_only_at_publication(target):
    target.prepare(**FENCE, operation_id="start")
    target.allocate(**GENERATION)
    _apply(target, AUTHORITY, 0, "baseline")
    target.publish(**PUBLISH, end_exclusive=1)
    _apply(target, AUTHORITY, 1, "live")
    new = replace(AUTHORITY, control_revision=2)
    next_generation = "c" * 32
    old = dict(FENCE, authority=new, operation_id="resume")
    ref = target.prepare(**old)
    allocation = dict(GENERATION, authority=new, generation_id=next_generation, operation_id="reopen",
                      history_epoch="fresh", start_offset=1)
    target.allocate(**allocation)
    _apply(target, new, 2, "baseline", next_generation)
    _apply(target, new, 3, "live", next_generation)
    assert target.observe(next_generation) is None
    assert target.observe(GID)["history_bound"]["upper_bound"]["commit_seq"] == 1
    assert target.metadata(next_generation)["history_epoch"] == "fresh"
    publication = dict(authority=new, generation_id=next_generation, operation_id="reopen", end_exclusive=4)
    target.publish(**publication)
    assert target.prepare(**old) == target.prepare(**dict(old, history_epoch="fresh")) == ref
    assert target.allocate(**allocation) == next_generation
    assert target.publish(**publication)["history_epoch"] == "fresh"
    assert target.observe(GID) is None
    current = target.observe(next_generation)
    assert current["history_bound"]["history_epoch"] == "fresh"
    assert current["history_bound"]["upper_bound"]["commit_seq"] == 1
    assert current["allocation"]["fence_receipt"] == ref
    with pytest.raises(DBAPIError):
        _apply(target, new, 2, "live")
