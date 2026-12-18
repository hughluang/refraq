"""Concurrent inbound transactions on a fresh PostgreSQL database."""

import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.channel import inbound_response
from backend.channel.channel_run import set_dispatcher
from backend.channel.inbound_credentials import (
    InboundCredentialRecord,
    get_inbound_credential_store,
    reset_inbound_credential_store,
)
from backend.channel.models import ChannelRow, ChannelVersionRow, InboundPathRow
from backend.channel.routers.hooks import inbound_runtime, router
from backend.channel.run_store import get_run_store
from backend.core.config import reset_settings_cache
from backend.core.db import reset_db_singletons, session_scope
from backend.core.entry import migrate_with_advisory_lock
from backend.core.errors import AppError
from backend.core.time import utc_now
from backend.jobs.store import (
    append_job_log,
    claim_queued,
    create_queued_job,
    get_job_store,
    mark_cancelled,
    new_job_id,
)
from backend.main import app_error_handler

pytestmark = pytest.mark.integration


@pytest.fixture
def database(monkeypatch):
    url = os.environ.get("REFRAQ_INTEGRATION_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set REFRAQ_INTEGRATION_DATABASE_URL to run the PostgreSQL contract"
        )
    name = "inbound_" + uuid.uuid4().hex
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        target = make_url(url).set(database=name).render_as_string(hide_password=False)
        monkeypatch.setenv("DATABASE_URL", target)
        monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
        monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/1")
        monkeypatch.setenv("REFRAQ_SECRETS_MASTER_KEY", "inbound-fixture-key")
        reset_settings_cache()
        reset_inbound_credential_store()
        migrate_with_advisory_lock(target)
        yield target
    finally:
        reset_db_singletons()
        reset_settings_cache()
        reset_inbound_credential_store()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def test_log_append_preserves_cancellation_and_all_lines(database):
    job = create_queued_job(kind="fixture", input={})
    assert claim_queued(job.id) is not None
    with ThreadPoolExecutor(6) as pool:
        updates = [
            pool.submit(append_job_log, job.id, level="info", message=str(i))
            for i in range(20)
        ]
        cancelled = mark_cancelled(job.id)
        for result in updates:
            result.result()
    final = get_job_store().get(job.id)
    assert final.status == "cancelled" and final.finished_at == cancelled.finished_at
    assert sorted(
        int(line.split()[-1]) for line in final.log_body.splitlines()
    ) == list(range(20))


@pytest.fixture
def published(database):
    now = utc_now()
    get_inbound_credential_store().create(
        InboundCredentialRecord(
            id="cred",
            name="test",
            credential_type="token",
            config={"location": "header", "name": "X-Test"},
            secret="fixture",
            created_at=now,
            updated_at=now,
        )
    )
    graph = {
        "nodes": [
            {
                "type": "trigger.inbound",
                "id": "trigger",
                "config": {
                    "path": "test",
                    "credential_id": "cred",
                    "max_in_flight": 1,
                    "event_id": {"from": "body", "key": "id"},
                    "response": {"mode": "respond_node", "wait_sec": 8},
                },
            }
        ]
    }
    with session_scope() as db:
        db.add(
            ChannelRow(
                id="ch",
                name="test",
                active=True,
                draft_graph=graph,
                draft_revision=1,
                draft_updated_at=now,
                updated_at=now,
                created_at=now,
            )
        )
        db.flush()
        db.add(
            ChannelVersionRow(
                channel_id="ch",
                number=1,
                graph=graph,
                published_at=now,
                published_by_user_id="fixture",
            )
        )
        db.add(InboundPathRow(channel_id="ch", path="test", node_id="trigger"))


@pytest.mark.parametrize("lose_listener", [False, True])
def test_concurrent_admission_notification_and_replay(
    published, lose_listener, monkeypatch
):
    # Observe registration so the answer cannot be found by the initial read.
    waiting = threading.Event()
    read = inbound_response._read

    def observe_read(*args):
        result = read(*args)
        if result[1] > 0:
            waiting.set()
        return result

    monkeypatch.setattr(inbound_response, "_read", observe_read)
    app = FastAPI(lifespan=inbound_runtime)
    app.include_router(router)
    app.add_exception_handler(AppError, app_error_handler)
    ready = threading.Event()
    running = []

    def deliver(job_id):
        job = claim_queued(job_id)
        assert get_run_store().get_run(job_id).trigger_input == job.input["request"]
        running.append(job)
        ready.set()

    previous = set_dispatcher(deliver)
    try:
        with TestClient(app) as client, ThreadPoolExecutor(4) as workers:

            def post(key):
                return client.post(
                    "/hooks/test", json={"id": key}, headers={"X-Test": "fixture"}
                )

            calls = [workers.submit(post, i) for i in ("a", "b", "c")]
            assert ready.wait(3) and waiting.wait(3)
            (job,) = running
            key = job.input["request"]["event_id"]
            repeat = post(key)
            assert repeat.status_code == 503 and repeat.json()["code"] == "HTTP_ERROR"
            answer = {
                "status": 201,
                "headers": {"Content-Type": "text/plain"},
                "body": "won",
            }
            # A failed transaction cannot publish an answer or an observable wake.
            with session_scope() as db:
                db.execute(
                    text("""ALTER TABLE channel_inbound_dedup ADD CONSTRAINT reject_answer
                                 CHECK (state <> 'answered')""")
                )
            from sqlalchemy.exc import IntegrityError

            with pytest.raises(IntegrityError):
                inbound_response.respond(job.id, dict(answer, body="rolled back"))
            assert post(key).status_code == 503
            with session_scope() as db:
                db.execute(
                    text(
                        "ALTER TABLE channel_inbound_dedup DROP CONSTRAINT reject_answer"
                    )
                )
            if lose_listener:
                # Only connections to this test's disposable database are eligible.
                with session_scope() as db:
                    assert db.scalar(
                        text("""
                        SELECT pg_terminate_backend(pid, 1000) FROM pg_stat_activity
                        WHERE datname = current_database() AND query = 'LISTEN refraq_inbound'
                    """)
                    )
                time.sleep(0.1)
            assert inbound_response.respond(job.id, answer)
            assert not inbound_response.respond(job.id, dict(answer, body="second"))
            replies = [call.result(timeout=3) for call in calls]
            assert sorted(r.status_code for r in replies) == [201, 503, 503]
            assert all(
                r.json()["code"] == "CHANNEL_INBOUND_BUSY"
                for r in replies
                if r.status_code == 503
            )
            assert next(r.text for r in replies if r.status_code == 201) == "won"
            assert post(key).text == "won"
            assert len(running) == 1
    finally:
        set_dispatcher(previous)


def test_migration_rebuilds_only_proven_inbound_inputs(database, published):
    from alembic import command
    from backend.channel.channel_run import mint_inbound_run, mint_followup_run
    from backend.core.upgrade import _alembic_config

    request = {"body": {"sample": False}, "received_at": "2026-12-17T12:00:00Z"}
    with session_scope() as session:
        original, _ = mint_inbound_run(
            job_id=new_job_id(),
            session=session,
            channel_id="ch",
            channel_name="test",
            path="test",
            trigger_node_id="trigger",
            request=request,
        )
    parent = original
    ids = [original.id]
    for _ in range(2):
        parent, _ = mint_followup_run(
            channel_id="ch",
            channel_name="test",
            trigger_kind="retry",
            trigger_ref=parent.id,
            trigger_node="trigger",
            version=1,
            job_input={"retry_of_job_id": parent.id, "channel_id": "ch"},
        )
        ids.append(parent.id)
    with session_scope() as db:
        db.execute(
            text("UPDATE jobs SET trigger_kind='user' WHERE id=:id"), {"id": parent.id}
        )
    reset_db_singletons()
    command.downgrade(_alembic_config(database), "0130_channel_query_facts")
    migrate_with_advisory_lock(database)
    assert [get_run_store().get_run(i).trigger_input for i in ids] == [
        request,
        request,
        None,
    ]


def test_failed_admission_rolls_back_all_records_and_same_key_races_once(published):
    from sqlalchemy.exc import IntegrityError

    app = FastAPI(lifespan=inbound_runtime)
    app.include_router(router)
    app.add_exception_handler(AppError, app_error_handler)
    taken = threading.Event()
    release = threading.Event()

    def deliver(job_id):
        assert claim_queued(job_id)
        taken.set()
        assert release.wait(5)
        assert inbound_response.respond(
            job_id, {"status": 200, "headers": {}, "body": "answer"}
        )

    previous = set_dispatcher(deliver)
    try:
        with TestClient(app) as client, ThreadPoolExecutor(3) as workers:

            def post():
                return client.post(
                    "/hooks/test", json={"id": "one"}, headers={"X-Test": "fixture"}
                )

            with session_scope() as db:
                db.execute(
                    text(
                        "ALTER TABLE jobs ADD CONSTRAINT reject_job CHECK (trigger_kind <> 'inbound')"
                    )
                )
            with pytest.raises(IntegrityError):
                post()
            with session_scope() as db:
                for table in (
                    "channel_runs",
                    "jobs",
                    "channel_inbound_dedup",
                    "channel_inbound_responses",
                ):
                    assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
                db.execute(text("ALTER TABLE jobs DROP CONSTRAINT reject_job"))
            assert not taken.is_set()

            from concurrent.futures import as_completed

            calls = [workers.submit(post) for _ in range(3)]
            try:
                assert taken.wait(3)
                results = as_completed(calls, timeout=3)
                for _ in range(2):
                    duplicate = next(results).result()
                    assert (
                        duplicate.status_code == 503
                        and duplicate.json()["code"] == "HTTP_ERROR"
                    )
            finally:
                release.set()
            assert next(results).result().text == "answer"
            assert post().text == "answer"
            assert get_job_store().list(kind="channel_run")[1] == 1
    finally:
        set_dispatcher(previous)
