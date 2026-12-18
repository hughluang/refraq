"""Dataset expiry sealing, purge, and orphan tables."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from backend.channel.dataset_registry import (
    DatasetRecord,
    DatasetRegistry,
    get_dataset_store,
    reset_dataset_store,
)
from backend.channel.run_store import ChannelRunRecord, get_run_store
from backend.core.config import reset_settings_cache
from backend.core.time import FixedClock, set_clock, utc_now
from backend.entity.datasets import physical_relation
from backend.entity.entity_db import get_entity_engine, reset_entity_engine
from backend.tests.entity_pg import bootstrapped_entity_database
from backend.admin.system_parameters import set_parameter
from backend.jobs.store import (
    claim_for_execution,
    create_queued_job,
    get_job_store,
    mark_cancelled,
    mark_failed,
    mark_succeeded,
)
from backend.worker.parameters import assemble_system_parameters

_MAINTENANCE_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
)
_INTEGRATION_DATABASE_URL = os.getenv(
    "REFRAQ_INTEGRATION_DATABASE_URL",
    "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
)

# Independent of the retention arithmetic in production code.
_FINISHED = datetime(2026, 1, 15, 8, 30, tzinfo=timezone.utc)
_SUCCESS_EXPIRES = datetime(2026, 1, 16, 8, 30, tzinfo=timezone.utc)
_DAYS_EXPIRES = datetime(2026, 1, 16, 8, 30, tzinfo=timezone.utc)

pytestmark = pytest.mark.integration


def _postgres_available() -> bool:
    try:
        engine = create_engine(_MAINTENANCE_DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


def _reset_run_store() -> None:
    import backend.channel.run_store as run_store

    with run_store._lock:
        run_store._memory = None


@pytest.fixture
def lifecycle() -> None:
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")
    assemble_system_parameters()
    set_clock(FixedClock(_FINISHED))
    _reset_run_store()
    reset_dataset_store()
    yield
    _reset_run_store()
    reset_dataset_store()


@pytest.fixture
def sql_platform(monkeypatch: pytest.MonkeyPatch):
    """Platform registry, jobs, and runs on the integration database."""
    if not _postgres_available():
        pytest.skip("Postgres not available (start: docker compose up -d)")
    try:
        engine = create_engine(_INTEGRATION_DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
    except Exception:
        pytest.skip("platform integration database not available")
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
    monkeypatch.setenv("DATABASE_URL", _INTEGRATION_DATABASE_URL)
    from backend.admin.system_parameters import reset_parameter
    from backend.channel.models import ChannelDatasetRow, ChannelNodeExecutionRow, ChannelRunRow
    from backend.core.db import reset_db_singletons, session_scope
    from backend.core.entry import migrate_with_advisory_lock
    from backend.jobs.models import JobRow
    from backend.jobs.store import reset_job_store
    from sqlalchemy import delete

    reset_settings_cache()
    reset_db_singletons()
    reset_job_store()
    reset_dataset_store()
    _reset_run_store()
    migrate_with_advisory_lock(_INTEGRATION_DATABASE_URL)
    assemble_system_parameters()
    set_clock(FixedClock(_FINISHED))
    job_ids: list[str] = []
    try:
        yield job_ids
    finally:
        with session_scope() as session:
            session.execute(delete(ChannelDatasetRow).where(ChannelDatasetRow.id == "dsealsql1"))
            if job_ids:
                session.execute(
                    delete(ChannelNodeExecutionRow).where(
                        ChannelNodeExecutionRow.job_id.in_(job_ids)
                    )
                )
                session.execute(
                    delete(ChannelDatasetRow).where(ChannelDatasetRow.job_id.in_(job_ids))
                )
                session.execute(
                    delete(ChannelRunRow).where(ChannelRunRow.job_id.in_(job_ids))
                )
                session.execute(delete(JobRow).where(JobRow.id.in_(job_ids)))
        reset_parameter("channel_dataset_success_retention_hours", actor_user_id=None)
        reset_parameter("channel_dataset_retention_days", actor_user_id=None)
        reset_job_store()
        reset_dataset_store()
        _reset_run_store()
        reset_db_singletons()
        reset_settings_cache()


@pytest.fixture
def entity_lifecycle(lifecycle: None, monkeypatch: pytest.MonkeyPatch):
    with bootstrapped_entity_database(_MAINTENANCE_DATABASE_URL, "refraq_dslife") as urls:
        monkeypatch.setenv("ENTITY_DATABASE_URL", urls.owner_url)
        monkeypatch.setenv("ENTITY_READER_DATABASE_URL", urls.reader_url)
        reset_settings_cache()
        reset_entity_engine()
        try:
            yield
        finally:
            reset_entity_engine()
            reset_settings_cache()


def _insert_run(job_id: str, target: str, *, created_at: datetime | None = None) -> None:
    get_run_store().insert_run(
        ChannelRunRecord(
            job_id=job_id,
            channel_id="chn_lifecycle",
            target=target,
            version=1 if target == "published" else None,
            draft_revision=None if target == "published" else 1,
            graph=None,
            trigger_node_id="nd_trigger",
            ignore_checkpoints=False,
            outcome=None,
            failed_node_id=None,
            skipped_node_ids=[],
            created_at=created_at or utc_now(),
        )
    )


def _insert_dataset(job_id: str, dataset_id: str) -> None:
    get_dataset_store().save(
        DatasetRecord(
            id=dataset_id,
            job_id=job_id,
            node_id="nd_read",
            seq=1,
            relation=physical_relation(dataset_id),
            columns=[{"name": "n", "type": "bigint", "normalized_type": "integer"}],
            row_count=1,
            size_bytes=1,
            status="ready",
            created_at=utc_now(),
            expires_at=None,
        )
    )


def _succeeded_job() -> str:
    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert claim_for_execution(job.id, claimed_by="test") is not None
    assert mark_succeeded(job.id, result={"schema": "channel_run.v1"}) is not None
    return job.id


def test_succeeded_published_run_seals_success_hours(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job_id = _succeeded_job()
    _insert_run(job_id, "published")
    _insert_dataset(job_id, "dsealpub")
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    stored = get_dataset_store().get("dsealpub")
    assert stored is not None
    assert stored.expires_at == _SUCCESS_EXPIRES


def test_failed_run_seals_retention_days(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert (
        mark_failed(job.id, error_code="CHANNEL_NODE_FAILED", error_summary="failed")
        is not None
    )
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dsealfail")
    DatasetRegistry(get_dataset_store()).seal_expiry(job.id)
    stored = get_dataset_store().get("dsealfail")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_succeeded_draft_run_seals_retention_days(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job_id = _succeeded_job()
    _insert_run(job_id, "draft")
    _insert_dataset(job_id, "dsealdraft")
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    stored = get_dataset_store().get("dsealdraft")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_cancelled_run_seals_retention_days(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert mark_cancelled(job.id) is not None
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dsealcancel")
    DatasetRegistry(get_dataset_store()).seal_expiry(job.id)
    stored = get_dataset_store().get("dsealcancel")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_zero_success_hours_is_due_at_finished_at(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    set_parameter("channel_dataset_success_retention_hours", 0, actor_user_id=None)
    job_id = _succeeded_job()
    _insert_run(job_id, "published")
    _insert_dataset(job_id, "dsealzero")
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    stored = get_dataset_store().get("dsealzero")
    assert stored is not None
    assert stored.expires_at == _FINISHED


def test_second_seal_keeps_the_timestamp_after_a_parameter_change(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job_id = _succeeded_job()
    _insert_run(job_id, "published")
    _insert_dataset(job_id, "dsealonce")
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    set_parameter("channel_dataset_success_retention_hours", 1, actor_user_id=None)
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    stored = get_dataset_store().get("dsealonce")
    assert stored is not None
    assert stored.expires_at == _SUCCESS_EXPIRES


def test_non_terminal_run_stays_unsealed(lifecycle: None) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert claim_for_execution(job.id, claimed_by="test") is not None
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dsealrun")
    DatasetRegistry(get_dataset_store()).seal_expiry(job.id)
    stored = get_dataset_store().get("dsealrun")
    assert stored is not None
    assert stored.expires_at is None


def test_sql_registry_seals_success_hours_once(sql_platform: list[str]) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    job_id = _succeeded_job()
    sql_platform.append(job_id)
    # No channel run row: the target is not draft, so success hours apply.
    _insert_dataset(job_id, "dsealsql1")
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    set_parameter("channel_dataset_success_retention_hours", 1, actor_user_id=None)
    DatasetRegistry(get_dataset_store()).seal_expiry(job_id)
    stored = get_dataset_store().get("dsealsql1")
    assert stored is not None
    assert stored.expires_at == _SUCCESS_EXPIRES
    assert stored.status == "ready"


def test_retention_schedule_identity_stays_on_the_run_record_task() -> None:
    from backend.channel.parameters import RUN_RECORD_SCHEDULE_KEY, RUN_RECORD_TASK_NAME

    assert RUN_RECORD_SCHEDULE_KEY == "channel_run_record_retention"
    assert RUN_RECORD_TASK_NAME == "backend.channel.tasks.purge_run_records"


def test_purge_seals_a_terminal_dataset_the_runner_missed(entity_lifecycle: None) -> None:
    from backend.channel.tasks import purge_expired_run_records

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert (
        mark_failed(job.id, error_code="JOB_WORKER_LOST", error_summary="worker lost")
        is not None
    )
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dseallate")
    deleted = purge_expired_run_records()
    assert deleted == 0
    stored = get_dataset_store().get("dseallate")
    assert stored is not None
    assert stored.status == "ready"
    assert stored.expires_at == _DAYS_EXPIRES
    assert get_run_store().get_run(job.id) is not None


def test_reaper_seals_a_job_it_marks_worker_lost(lifecycle: None) -> None:
    from backend.worker.api import ensure_system_schedules
    from backend.worker.tasks import reap_stuck_jobs

    clock = FixedClock(_FINISHED - timedelta(seconds=120))
    set_clock(clock)
    ensure_system_schedules()
    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert claim_for_execution(job.id, claimed_by="worker-a") is not None
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dsealreap")
    clock.advance(timedelta(seconds=120))
    assert reap_stuck_jobs() == {"status": "processed", "result": {"reaped": 1}}
    stored = get_dataset_store().get("dsealreap")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_parent_run_job_seals_when_the_job_is_already_terminal(lifecycle: None) -> None:
    from backend.channel.tasks import run_job

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert mark_cancelled(job.id) is not None
    _insert_run(job.id, "published")
    _insert_dataset(job.id, "dsealparent")
    assert run_job(job.id) == {"status": "cancelled"}
    stored = get_dataset_store().get("dsealparent")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_runner_seals_when_it_cancels_a_job_without_a_run(lifecycle: None) -> None:
    from backend.channel.runner import run_channel_job

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    _insert_dataset(job.id, "dsealnorun")
    assert run_channel_job(job.id) == {"status": "cancelled"}
    stored = get_dataset_store().get("dsealnorun")
    assert stored is not None
    assert stored.expires_at == _DAYS_EXPIRES


def test_runner_seals_success_hours_after_a_published_run(lifecycle: None) -> None:
    from backend.channel.channel_run import mint_on_demand_run
    from backend.channel.ids import new_channel_id
    from backend.channel.runner import run_channel_job
    from backend.channel.store import ChannelRecord, get_channel_store

    graph = {
        "nodes": [
            {
                "id": "nd_trigger",
                "ref": "run_manually",
                "type": "trigger.manual",
                "name": "Run manually",
                "position": {"x": 0, "y": 0},
                "config": {},
                "on_error": "stop",
                "retry": None,
            }
        ],
        "edges": [],
        "settings": {
            "run_timeout_sec": None,
            "run_retry_limit": None,
            "error_channel_id": None,
        },
    }
    now = utc_now()
    channels = get_channel_store()
    created = channels.create(
        ChannelRecord(
            id=new_channel_id(),
            name="Lifecycle",
            description=None,
            active=True,
            draft_graph={"nodes": [], "edges": [], "settings": {}},
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    drafted = channels.replace_draft(created.id, base_revision=1, graph=graph, now=now)
    channels.publish_version(
        created.id,
        draft_revision=drafted.draft_revision,
        published_at=now,
        published_by_user_id="usr_test",
    )
    job, _run = mint_on_demand_run(
        channel_id=created.id,
        channel_name=created.name,
        target="published",
        ignore_checkpoints=False,
        actor_id="usr_test",
        trigger_node_id="nd_trigger",
        version=1,
        draft_revision=None,
        graph=None,
        stop_at_node_id=None,
    )
    _insert_dataset(job.id, "dsealrunok")
    assert run_channel_job(job.id) == {"status": "succeeded"}
    stored = get_dataset_store().get("dsealrunok")
    assert stored is not None
    assert stored.expires_at == _SUCCESS_EXPIRES


def _relation_exists(relation: str) -> bool:
    with get_entity_engine().connect() as conn:
        found = conn.execute(
            text("SELECT to_regclass(:name)"),
            {"name": relation},
        ).scalar_one()
    return found is not None


def _storage_exists(record: DatasetRecord) -> bool:
    if record.storage_kind == "pg_unlogged":
        return _relation_exists(record.relation)
    if not record.storage_uri:
        return False
    from pathlib import Path
    from backend.channel.dataset_storage import parse_storage_uri

    _, path = parse_storage_uri(record.storage_uri)
    return Path(path).exists()


def test_purge_drops_the_physical_table_with_a_due_run(entity_lifecycle: None) -> None:
    from backend.channel.tasks import purge_expired_run_records

    created_at = datetime(2025, 12, 15, 8, 30, tzinfo=timezone.utc)
    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
        created_at=created_at,
    )
    assert claim_for_execution(job.id, claimed_by="test") is not None
    assert mark_succeeded(job.id, result={"schema": "channel_run.v1"}) is not None
    _insert_run(job.id, "published", created_at=created_at)
    record = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job.id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    execution = get_run_store().start_execution(job.id, "nd_read")
    execution.status = "succeeded"
    execution.finished_at = _FINISHED
    execution.output = {"n": 1}
    execution.output_bytes = 1
    get_run_store().finish_execution(execution)
    assert _storage_exists(record)

    assert purge_expired_run_records() == 1
    assert get_run_store().get_run(job.id) is None
    assert get_run_store().list_executions(job.id) == []
    assert get_job_store().get(job.id) is not None
    stored = get_dataset_store().get(record.id)
    assert stored is not None
    assert stored.status == "dropped"
    assert _storage_exists(record) is False


def test_purge_drops_an_expired_dataset_while_the_run_remains(entity_lifecycle: None) -> None:
    from backend.channel.tasks import purge_expired_run_records

    job_id = _succeeded_job()
    _insert_run(job_id, "published")
    record = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job_id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    set_clock(FixedClock(datetime(2026, 1, 17, 8, 30, tzinfo=timezone.utc)))
    assert purge_expired_run_records() == 0
    stored = get_dataset_store().get(record.id)
    assert stored is not None
    assert stored.expires_at == _SUCCESS_EXPIRES
    assert stored.status == "dropped"
    assert _storage_exists(record) is False
    assert get_run_store().get_run(job_id) is not None


def test_purge_keeps_a_loading_dataset_while_the_run_is_not_terminal(
    entity_lifecycle: None,
) -> None:
    from backend.channel.tasks import purge_expired_run_records

    job = create_queued_job(
        kind="channel_run",
        input={"channel_id": "chn_lifecycle"},
        summary="lifecycle",
    )
    assert claim_for_execution(job.id, claimed_by="test") is not None
    _insert_run(job.id, "draft")
    record = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job.id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    current = get_dataset_store().get(record.id)
    assert current is not None
    current.status = "loading"
    current.expires_at = datetime(2026, 1, 14, 8, 30, tzinfo=timezone.utc)
    get_dataset_store().save(current)
    assert purge_expired_run_records() == 0
    stored = get_dataset_store().get(record.id)
    assert stored is not None
    assert stored.status == "loading"
    assert stored.expires_at == datetime(2026, 1, 14, 8, 30, tzinfo=timezone.utc)
    assert _storage_exists(record) is True


def test_purge_drops_a_loading_dataset_once_the_run_is_terminal(
    entity_lifecycle: None,
) -> None:
    from backend.channel.tasks import purge_expired_run_records

    job_id = _succeeded_job()
    _insert_run(job_id, "draft")
    record = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job_id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    current = get_dataset_store().get(record.id)
    assert current is not None
    current.status = "loading"
    current.expires_at = datetime(2026, 1, 14, 8, 30, tzinfo=timezone.utc)
    get_dataset_store().save(current)
    assert purge_expired_run_records() == 0
    stored = get_dataset_store().get(record.id)
    assert stored is not None
    assert stored.status == "dropped"
    assert _storage_exists(record) is False


def test_purge_drops_orphan_dataset_tables_and_keeps_unrelated_ones(
    entity_lifecycle: None,
) -> None:
    from backend.channel.tasks import purge_expired_run_records
    from backend.entity.datasets import create_table_from_query

    job_id = _succeeded_job()
    _insert_run(job_id, "published")
    kept = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job_id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    orphan = physical_relation("dorphan1")
    create_table_from_query(orphan, "SELECT 2 AS n")
    get_dataset_store().save(
        DatasetRecord(
            id="dorphan1",
            job_id=job_id,
            node_id="nd_read",
            seq=2,
            relation=orphan,
            columns=[],
            row_count=1,
            size_bytes=1,
            status="dropped",
            created_at=_FINISHED,
            expires_at=None,
        )
    )
    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql("CREATE TABLE channel_dataset.keep_notes (id int)")
        conn.exec_driver_sql('CREATE TABLE channel_dataset."dsXkeep" (id int)')
        conn.exec_driver_sql("CREATE TABLE entity_data.ds_decoy (id int)")
    assert purge_expired_run_records() == 0
    assert _relation_exists(orphan) is False
    assert _storage_exists(kept) is True
    assert _relation_exists('"channel_dataset"."keep_notes"') is True
    assert _relation_exists('"channel_dataset"."dsXkeep"') is True
    assert _relation_exists('"entity_data"."ds_decoy"') is True


def test_seal_unsealed_terminal_datasets_handles_missing_root_and_skips_dropped(
    lifecycle: None,
) -> None:
    from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store

    store = get_dataset_store()
    # Dropped row with null expiry should not prevent or be touched.
    store.save(
        DatasetRecord(
            id="ddrop1",
            job_id="job_missing_drop",
            root_job_id="job_missing_drop",
            node_id="nd_read",
            seq=1,
            relation=physical_relation("ddrop1"),
            columns=[],
            row_count=0,
            size_bytes=0,
            status="dropped",
            created_at=_FINISHED,
            expires_at=None,
        )
    )
    # Orphan ready row whose root and child jobs are already deleted gets sealed from created_at.
    store.save(
        DatasetRecord(
            id="dorphan_ready",
            job_id="job_gone_child",
            root_job_id="job_gone_root",
            node_id="nd_read",
            seq=1,
            relation=physical_relation("dorphan_ready"),
            columns=[],
            row_count=1,
            size_bytes=1,
            status="ready",
            created_at=_FINISHED,
            expires_at=None,
        )
    )
    # Child dataset whose root job was discarded, while child job is terminal and kept.
    child_job = _succeeded_job()
    _insert_run(child_job, "published")
    store.save(
        DatasetRecord(
            id="dchild_kept",
            job_id=child_job,
            root_job_id="job_discarded_root",
            node_id="nd_read",
            seq=1,
            relation=physical_relation("dchild_kept"),
            columns=[],
            row_count=1,
            size_bytes=1,
            status="ready",
            created_at=_FINISHED,
            expires_at=None,
        )
    )

    assert store.unsealed_job_ids() == ["job_gone_root", "job_discarded_root"] or set(
        store.unsealed_job_ids()
    ) == {"job_gone_root", "job_discarded_root"}
    DatasetRegistry(get_dataset_store()).seal_unsealed_terminal()

    dropped = store.get("ddrop1")
    assert dropped is not None
    assert dropped.expires_at is None
    orphan = store.get("dorphan_ready")
    assert orphan is not None
    assert orphan.expires_at == _DAYS_EXPIRES
    child = store.get("dchild_kept")
    assert child is not None
    assert child.expires_at == _SUCCESS_EXPIRES


def test_active_count_quota_blocks_new_dataset_but_allows_existing_buffer_append(
    entity_lifecycle: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.channel.dataset_registry import DatasetColumnSpec, DatasetQuotaExceeded

    monkeypatch.setattr(
        "backend.channel.dataset_registry.channel_dataset_max_active_count",
        lambda: 1,
    )
    registry = DatasetRegistry(get_dataset_store())
    buf = registry.get_or_create_empty_buffer(
        job_id="job_buf",
        buffer_name="items",
        node_id="nd_buf",
        seq=1,
    )
    assert buf.status == "ready"

    with pytest.raises(DatasetQuotaExceeded):
        registry.create_from_query(
            job_id="job_buf",
            node_id="nd_q",
            seq=2,
            query="SELECT 1 AS n",
        )

    appended = registry.append_buffer_chunks(
        job_id="job_buf",
        buffer_name="items",
        node_id="nd_buf",
        seq=2,
        columns=[DatasetColumnSpec("n", "integer")],
        chunks=[[(1,), (2,)]],
    )
    assert appended.row_count == 2


def test_delete_channel_drops_active_datasets(entity_lifecycle: None) -> None:
    from backend.channel.service import create_channel, delete_channel

    channel = create_channel(
        name="Temp Delete Channel",
        description=None,
        actor_user_id="usr_test",
        actor_token_id=None,
    )
    job_id = _succeeded_job()
    get_run_store().insert_run(
        ChannelRunRecord(
            job_id=job_id,
            channel_id=channel.id,
            target="draft",
            version=None,
            draft_revision=1,
            graph=None,
            trigger_node_id="nd_trigger",
            ignore_checkpoints=False,
            outcome=None,
            failed_node_id=None,
            skipped_node_ids=[],
            created_at=_FINISHED,
        )
    )
    ds = DatasetRegistry(get_dataset_store()).create_from_query(
        job_id=job_id,
        node_id="nd_read",
        seq=1,
        query="SELECT 1 AS n",
    )
    assert _storage_exists(ds) is True

    delete_channel(
        channel_id=channel.id,
        actor_user_id="usr_test",
        actor_token_id=None,
    )
    stored = get_dataset_store().get(ds.id)
    assert stored is not None
    assert stored.status == "dropped"
    assert _storage_exists(ds) is False


def _retention_row(
    dataset_id: str,
    *,
    status: str,
    created_at: datetime,
    job_id: str,
    expires_at: datetime | None = None,
) -> DatasetRecord:
    return DatasetRecord(
        id=dataset_id,
        job_id=job_id,
        node_id="nd_read",
        seq=1,
        relation=None,
        columns=[],
        row_count=0,
        size_bytes=1,
        status=status,
        created_at=created_at,
        expires_at=expires_at,
    )


def test_memory_delete_dropped_before_keeps_live_and_recent_rows() -> None:
    from backend.channel.dataset_registry import MemoryDatasetStore

    store = MemoryDatasetStore()
    cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)
    older = cutoff - timedelta(seconds=1)
    store.save(_retention_row("d_old_drop", status="dropped", created_at=older, job_id="job_mem"))
    store.save(_retention_row("d_edge_drop", status="dropped", created_at=cutoff, job_id="job_mem"))
    store.save(_retention_row("d_old_ready", status="ready", created_at=older, job_id="job_mem"))
    store.save(
        _retention_row("d_old_loading", status="loading", created_at=older, job_id="job_mem")
    )

    assert store.delete_dropped_before(cutoff) == 1
    assert store.get("d_old_drop") is None
    assert store.get("d_edge_drop") is not None
    assert store.get("d_old_ready") is not None
    assert store.get("d_old_loading") is not None


def test_sql_delete_dropped_before_keeps_live_and_recent_rows(sql_platform: list[str]) -> None:
    from backend.core.db import session_scope
    from sqlalchemy import delete

    from backend.channel.models import ChannelDatasetRow

    job_id = "job_drop_sql_keep"
    sql_platform.append(job_id)
    cutoff = datetime(1900, 1, 2, tzinfo=timezone.utc)
    older = datetime(1900, 1, 1, tzinfo=timezone.utc)
    store = get_dataset_store()
    store.save(_retention_row("d_sql_old_drop", status="dropped", created_at=older, job_id=job_id))
    store.save(_retention_row("d_sql_edge_drop", status="dropped", created_at=cutoff, job_id=job_id))
    store.save(_retention_row("d_sql_old_ready", status="ready", created_at=older, job_id=job_id))
    store.save(
        _retention_row("d_sql_old_loading", status="loading", created_at=older, job_id=job_id)
    )

    try:
        assert store.delete_dropped_before(cutoff) == 1
        assert store.get("d_sql_old_drop") is None
        assert store.get("d_sql_edge_drop") is not None
        assert store.get("d_sql_old_ready") is not None
        assert store.get("d_sql_old_loading") is not None
    finally:
        with session_scope() as session:
            session.execute(delete(ChannelDatasetRow).where(ChannelDatasetRow.job_id == job_id))


def test_purge_deletes_dropped_registry_rows_older_than_run_retention(
    entity_lifecycle: None,
) -> None:
    from backend.channel.tasks import purge_expired_run_records

    job_id = "job_purge_dropped"
    older = _FINISHED - timedelta(days=31)
    boundary = _FINISHED - timedelta(days=30)
    future = _FINISHED + timedelta(days=2)
    store = get_dataset_store()
    store.save(_retention_row("d_purge_old", status="dropped", created_at=older, job_id=job_id))
    store.save(
        _retention_row("d_purge_edge", status="dropped", created_at=boundary, job_id=job_id)
    )
    store.save(
        _retention_row(
            "d_purge_ready",
            status="ready",
            created_at=older,
            job_id=job_id,
            expires_at=future,
        )
    )
    store.save(
        _retention_row(
            "d_purge_loading",
            status="loading",
            created_at=older,
            job_id=job_id,
            expires_at=future,
        )
    )

    purge_expired_run_records()

    assert store.get("d_purge_old") is None
    edge = store.get("d_purge_edge")
    ready = store.get("d_purge_ready")
    loading = store.get("d_purge_loading")
    assert edge is not None and edge.status == "dropped"
    assert ready is not None and ready.status == "ready"
    assert loading is not None and loading.status == "loading"


def test_channel_datasets_partial_indexes_serve_store_queries(sql_platform: list[str]) -> None:
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from backend.core.db import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public' AND tablename = 'channel_datasets'
                """
            )
        ).all()
    by_name = {str(name): str(definition) for name, definition in rows}
    assert "size_bytes DESC" in by_name["ix_channel_datasets_active_size"]
    assert "WHERE" in by_name["ix_channel_datasets_active_size"]
    assert "loading" in by_name["ix_channel_datasets_active_size"]
    assert "ready" in by_name["ix_channel_datasets_active_size"]
    assert "WHERE" in by_name["ix_channel_datasets_active_expires_at"]
    assert "expires_at" in by_name["ix_channel_datasets_active_expires_at"]
    assert "dropped" in by_name["ix_channel_datasets_dropped_created_at"]
    assert "created_at" in by_name["ix_channel_datasets_dropped_created_at"]

    captured: list[object] = []

    def _capture(state: object) -> None:
        captured.append(state.statement)  # type: ignore[attr-defined]

    event.listen(Session, "do_orm_execute", _capture)
    store = get_dataset_store()
    far_past = datetime(1899, 1, 1, tzinfo=timezone.utc)
    calls = {
        "used_bytes": store.used_bytes,
        "active_count": store.active_count,
        "list_expired": lambda: store.list_expired(_FINISHED),
        "unsealed_job_ids": store.unsealed_job_ids,
        "delete_dropped_before": lambda: store.delete_dropped_before(far_past),
    }
    expected_index = {
        "used_bytes": "ix_channel_datasets_active_size",
        "active_count": "ix_channel_datasets_active_size",
        "list_expired": "ix_channel_datasets_active_expires_at",
        "unsealed_job_ids": "ix_channel_datasets_active_expires_at",
        "delete_dropped_before": "ix_channel_datasets_dropped_created_at",
    }
    engine = get_engine()
    try:
        for name, call in calls.items():
            captured.clear()
            call()
            assert captured, name
            sql = str(
                captured[-1].compile(  # type: ignore[attr-defined]
                    engine, compile_kwargs={"literal_binds": True}
                )
            )
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL enable_seqscan = off"))
                plan = "\n".join(
                    conn.execute(text("EXPLAIN " + sql)).scalars().all()
                )
            assert expected_index[name] in plan, plan
            assert "Seq Scan" not in plan, plan
    finally:
        event.remove(Session, "do_orm_execute", _capture)
