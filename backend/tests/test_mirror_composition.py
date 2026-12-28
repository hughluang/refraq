"""Offline restricted-engine assembly and catalog contracts."""

from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from backend.admin.console import CONSOLE_MODULE_CATALOG, build_navigation
from backend.core.config import MirrorTargetSettings, Settings
from backend.metadata.mirrors import bootstrap, composition
from backend.metadata.mirrors.errors import MirrorError


def policy(**changes):
    values = dict(
        gateway_url="postgresql+psycopg://refraq_mirror_gateway:private@target/mirrors?sslmode=verify-full",
        applier_url="postgresql+psycopg://refraq_mirror_applier:private@target/mirrors?sslmode=verify-full",
        timeout_ms=1200, connect_timeout_seconds=2,
    )
    return MirrorTargetSettings(**(values | changes))


def settings(*, backend="persistent"):
    return Settings(_env_file=None, REFRAQ_STORE_BACKEND=backend,
                    DATABASE_URL="postgresql+psycopg://manager:private@management/refraq",
                    REDIS_URL="redis://unused")


def test_absent_config_and_memory_never_construct_engine(monkeypatch):
    monkeypatch.setattr(composition, "site_setup", lambda **_: (0, {}))
    monkeypatch.setattr(composition, "create_engine", lambda *a, **k: pytest.fail("Unexpected target connection"))
    assert composition.compose_mirrors(settings()) is None
    assert composition.compose_mirrors(settings(backend="memory")) is None


def test_diagnostics_binds_the_composed_store_for_fleet_reads(monkeypatch):
    from backend.metadata.mirrors.store import MemoryMirrorStore

    mirror_store = MemoryMirrorStore()
    source_store = SimpleNamespace(capture_lock=None, capture_bindings={}, list_sources=lambda: ([], 0),
                                   get_source=lambda *_: None, mirror_setup={})
    monkeypatch.setattr(composition, "storage", lambda: mirror_store)
    monkeypatch.setattr(composition, "get_source_store", lambda: source_store)
    monkeypatch.setattr(composition, "get_catalog_store", lambda: SimpleNamespace(get_object=lambda *_: None))
    store, fleet_reads = composition.compose_diagnostics(settings(backend="memory"), transaction=None)
    store.update("progress", "retained", lambda _: {"observed_at": "2026-12-28T05:30:00Z"})
    assert store.read("progress", "retained")["observed_at"] == "2026-12-28T05:30:00Z"
    assert set(fleet_reads) == {"inventory", "overview", "sources"}


@pytest.mark.parametrize("changes", [
    {"gateway_url": "postgresql+psycopg://owner:private@target/mirrors?sslmode=verify-full"},
    {"applier_url": "postgresql+psycopg://refraq_mirror_applier:private@other/mirrors?sslmode=verify-full"},
    {"gateway_url": "postgresql+psycopg://refraq_mirror_gateway:private@target/mirrors?sslmode=require"},
    {"gateway_url": "postgresql+psycopg://refraq_mirror_gateway:private@target/mirrors?sslmode=verify-full&options=-crole=owner"},
    {"timeout_ms": 0}, {"connect_timeout_seconds": 0},
])
def test_invalid_policy_fails_without_secret_in_error(changes):
    with pytest.raises(ValidationError) as caught:
        policy(**changes)
    assert "private" not in str(caught.value)


class Connection:
    connection = None

    def __init__(self):
        self.connection = self
        self.driver_connection = self


class Engine:
    def __init__(self):
        self.disposed = False

    @contextmanager
    def connect(self):
        yield Connection()

    def dispose(self):
        self.disposed = True


def test_validated_history_target(monkeypatch):
    engines, roles, options = [], [], []

    def create(url, **kwargs):
        engine = Engine()
        engines.append(engine)
        options.append(kwargs)
        return engine

    monkeypatch.setattr(composition, "create_engine", create)
    monkeypatch.setattr(composition, "validate_target", lambda connection, *, expected_role: roles.append(expected_role))
    monkeypatch.setattr(composition.SqlHistoryTarget, "validate", lambda self: None)
    adapters = composition.compose_policy(settings(), policy())
    assert isinstance(adapters.history_target, composition.SqlHistoryTarget)
    assert roles == ["refraq_mirror_gateway", "refraq_mirror_applier"]
    assert all(item["hide_parameters"] and not item["echo"] for item in options)
    assert all(item["connect_args"]["connect_timeout"] == 2 for item in options)
    assert "statement_timeout=1200" in options[0]["connect_args"]["options"]
    adapters.close()
    assert all(engine.disposed for engine in engines)
    with pytest.raises(MirrorError):
        with adapters.gateway.begin():
            pytest.fail("Closed target must stay unavailable")


def test_invalid_target_disposes_and_redacts(monkeypatch):
    engine = Engine()
    monkeypatch.setattr(composition, "create_engine", lambda *a, **k: engine)

    def invalid(*args, **kwargs):
        raise ValueError("private credential row image")

    monkeypatch.setattr(composition, "validate_target", invalid)
    with pytest.raises(MirrorError) as caught:
        composition.compose_policy(settings(), policy())
    assert engine.disposed
    assert caught.value.code == "MIRROR_READ_UNAVAILABLE"
    assert "private" not in str(caught.value)


def test_bootstrap_and_history_version_checks_are_actually_executed(monkeypatch):
    calls = []

    class Cursor:
        def __init__(self, row):
            self.row = row

        def fetchone(self):
            return self.row

        def scalar_one(self):
            return self.row[0]

    class ValidConnection(Connection):
        def __init__(self, role):
            super().__init__()
            self.role = role

        def execute(self, statement, parameters=None):
            sql = str(statement)
            calls.append(sql)
            if sql == "SELECT current_user":
                return Cursor((self.role,))
            if "FROM pg_roles" in sql:
                return Cursor((False,) * 5)
            return Cursor((bootstrap.VERSION if "target_version()" in sql else 1,))

    class ValidEngine(Engine):
        def __init__(self, role):
            super().__init__()
            self.connection = ValidConnection(role)

        @contextmanager
        def connect(self):
            yield self.connection

        begin = connect

    roles = iter(("refraq_mirror_gateway", "refraq_mirror_applier"))
    monkeypatch.setattr(composition, "create_engine", lambda *a, **k: ValidEngine(next(roles)))
    adapters = composition.compose_policy(settings(), policy())
    assert calls.count("SELECT current_user") == 2
    assert calls.count("SELECT source_mirror_state.target_version()") == 2
    assert "SELECT source_mirror_state.history_version()" in calls
    adapters.close()


def test_serving_sql_errors_do_not_escape():
    class Broken(Engine):
        @contextmanager
        def begin(self):
            raise OperationalError("private row SQL", {"secret": "private"}, Exception("private driver"))
            yield

    with pytest.raises(MirrorError) as caught:
        with composition._ServingEngine(Broken()).begin():
            pass
    assert "private" not in str(caught.value)
    assert caught.value.__suppress_context__


def test_catalog_matches_frontend_and_permission_filtered_navigation():
    identities = {item.id: item for item in CONSOLE_MODULE_CATALOG}
    mirror = identities["mirrors"]
    assert mirror.icon == "database"
    assert asdict(mirror.routes) == dict(list="/console/mirrors", show="/console/mirrors/:id", create=None, edit=None,
                                       aliases=({"path": "/console/mirrors/diagnostics", "action": "list"},
                                                {"path": "/console/mirrors/inventory", "action": "list"},
                                                {"path": "/console/mirrors/setup", "action": "list"}))
    assert mirror.actions.show == "metadata:read" and "settings:read" in mirror.actions.list
    assert mirror.actions.edit == mirror.actions.delete == "sources:write"
    assert identities["settings"].routes.aliases[0].path == "/console/settings/notification-channel"
    assert identities["settings"].routes.aliases[0].action == "list"
    assert build_navigation(["sources:write"]).sections
    (section,) = build_navigation(["metadata:read"]).sections
    assert section.id == "data-products"
    (workspace,) = section.workspaces
    assert workspace.id == "data-access"
    assert workspace.route == "/console/catalog"
    assert "mirrors" in [module.id for module in workspace.modules]
    generated = (Path(__file__).resolve().parents[2] / "frontend/src/features/console/module-identity/generated-catalog.ts").read_text()
    assert '"id": "mirrors"' in generated
    assert '"show": "/console/mirrors/:id"' in generated
