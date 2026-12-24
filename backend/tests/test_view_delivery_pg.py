"""Cross-session view Job admission in a private PostgreSQL schema."""

import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from backend.entity.access.jobs import enqueue_view_job
from backend.entity.access.models import (
    AccessGrantRow,
    AccessProfileRow,
    AccessRestrictionRow,
    PresentationLadderRow,
    ProfileViewBindingRow,
)
from backend.entity.access.plan import make_head
from backend.entity.access.views import build_views, finish_view_job
from backend.entity.parameters import ENTITY_PARAMETER_SPECS
from backend.admin.system_parameters import is_registry_frozen, register_parameters
from backend.entity.access.store import get_access_store, reset_access_store
from backend.entity.kinds import KIND_ACCESS_VIEWS
from backend.jobs.admission import sweep_admitted_jobs
from backend.jobs.models import JobRow
from backend.jobs.store import (
    claim_queued,
    create_queued_job,
    get_job_store,
    reset_job_store,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def database(monkeypatch):
    url = os.getenv(
        "REFRAQ_INTEGRATION_DATABASE_URL",
        "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
    )
    schema = "test_views_" + uuid4().hex
    engine = create_engine(
        url,
        connect_args={"options": f"-c search_path={schema} -c statement_timeout=5000"},
    )
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    except OperationalError:
        if "REFRAQ_INTEGRATION_DATABASE_URL" in os.environ:
            raise
        pytest.skip("Integration PostgreSQL is unavailable")
    migration = importlib.import_module(
        "backend.alembic.versions.0140_view_generations"
    )
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE business_entities (id text PRIMARY KEY)")
            conn.exec_driver_sql("INSERT INTO business_entities VALUES ('customer')")
            conn.exec_driver_sql(
                "CREATE TABLE entity_access_revisions (entity_id text PRIMARY KEY, "
                "revision integer NOT NULL, views_revision integer NOT NULL)"
            )
            conn.exec_driver_sql(
                "INSERT INTO entity_access_revisions VALUES ('customer', 1, 1)"
            )
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            for model in (
                JobRow,
                AccessProfileRow,
                AccessGrantRow,
                AccessRestrictionRow,
                PresentationLadderRow,
                ProfileViewBindingRow,
            ):
                model.__table__.create(conn)
            conn.exec_driver_sql(
                "INSERT INTO entity_access_profiles "
                "(id,entity_id,key,name,columns,created_at,updated_at) "
                "VALUES ('profile','customer','sales','Sales','[]',now(),now())"
            )
        factory = sessionmaker(bind=engine, autoflush=False)
        for module in (
            "backend.jobs.store",
            "backend.entity.access.store",
            "backend.jobs.admission",
        ):
            monkeypatch.setattr(module + ".session_scope", factory.begin)
            monkeypatch.setattr(
                module + ".get_settings",
                lambda: SimpleNamespace(store_backend="persistent"),
            )
        reset_access_store()
        reset_job_store()
        yield
        with engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
    finally:
        reset_access_store()
        reset_job_store()
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        engine.dispose()


def test_concurrent_requests_share_one_job_and_delivery(database, monkeypatch):
    delivered = []
    monkeypatch.setattr(
        "backend.entity.access.jobs.dispatch_entity_job",
        lambda job: delivered.append(job.id),
    )
    gate = Barrier(4, timeout=10)

    def request(_):
        gate.wait()
        return enqueue_view_job(
            "customer",
            policy_revision=1,
            trigger_kind="system",
            trigger_ref=None,
            created_by=None,
            label="customer",
        ).id

    with ThreadPoolExecutor(4) as pool:
        jobs = list(pool.map(request, range(4)))
    assert jobs == delivered * 4
    assert get_job_store().list(kind=KIND_ACCESS_VIEWS)[1] == 1
    progress = get_access_store().view_progress(["customer"])["customer"]
    assert (progress.requested, progress.applied) == (1, 0)
    assert sweep_admitted_jobs() == 0


def test_legacy_queued_job_is_swept_once(database, monkeypatch):
    delivered = []
    monkeypatch.setattr(
        "backend.entity.access.jobs.dispatch_entity_job",
        lambda job: delivered.append(job.id),
    )
    job = create_queued_job(
        kind=KIND_ACCESS_VIEWS, input={"entity_id": "customer", "policy_revision": 1}
    )
    assert sweep_admitted_jobs() == 1
    assert sweep_admitted_jobs() == 0
    assert delivered == [job.id]


def test_completion_and_successor_rollback_together(database, monkeypatch):
    if not is_registry_frozen():
        register_parameters(ENTITY_PARAMETER_SPECS, group_order=("entity_access",))
    head = make_head(
        entity_id="customer",
        table_name="customer",
        version_id="version",
        version=None,
        attributes=(),
        physical="customer_1",
    )
    monkeypatch.setattr("backend.entity.access.views.load_head", lambda eid: head)
    monkeypatch.setattr(
        "backend.entity.access.jobs.dispatch_entity_job", lambda job: job.id
    )
    job = enqueue_view_job(
        "customer",
        policy_revision=1,
        trigger_kind="system",
        trigger_ref=None,
        created_by=None,
        label="customer",
    )
    assert claim_queued(job.id)
    build = build_views("customer")
    store = get_access_store()
    store.set_revision("customer", 2)

    def interrupt(**kwargs):
        raise RuntimeError("successor insert failed")

    with monkeypatch.context() as scoped:
        scoped.setattr("backend.entity.access.jobs.create_queued_job", interrupt)
        with pytest.raises(RuntimeError, match="successor insert failed"):
            finish_view_job(job.id, build)
    assert get_job_store().get(job.id).status == "running"
    assert not store.bindings("customer")
    assert store.view_progress(["customer"])["customer"].applied == 0

    successor = finish_view_job(job.id, build)
    assert successor and successor.status == "queued"
    assert get_job_store().get(job.id).status == "succeeded"
    assert store.view_progress(["customer"])["customer"].pending
    assert claim_queued(successor.id)
    assert finish_view_job(successor.id, build_views("customer")) is None
    assert len(store.bindings("customer")) == 4
    assert not store.view_progress(["customer"])["customer"].pending


def test_sweep_refreshes_after_concurrent_first_delivery(database, monkeypatch):
    from backend.jobs import admission

    job = create_queued_job(
        kind=KIND_ACCESS_VIEWS, input={"entity_id": "customer", "policy_revision": 1}
    )
    delivered = []
    monkeypatch.setattr(
        "backend.entity.access.jobs.dispatch_entity_job",
        lambda job: delivered.append(job.id),
    )
    lock = admission._acquire_xact_lock

    def first_delivery_before_lock(session, name):
        # The sweep already selected this row. A separate session wins admission.
        monkeypatch.setattr(admission, "_acquire_xact_lock", lock)
        assert admission.admit_job(job.id)
        lock(session, name)

    monkeypatch.setattr(admission, "_acquire_xact_lock", first_delivery_before_lock)
    assert sweep_admitted_jobs() == 0
    assert delivered == [job.id]
