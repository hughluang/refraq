"""Tests for deepened call usage ledger, Metadata service health, signals, and RBAC."""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.host.errors import HostSeriesUnavailable  # noqa: E402
from backend.admin.role_store import RoleRecord, get_role_store, reset_role_store  # noqa: E402
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.service_health import (  # noqa: E402
    ProcessLivenessSnapshot,
    collect_service_health_signals,
    observe_call_usage,
    redact_actors,
    reset_call_usage_store,
    slo_attainment,
    summarize_call_usage,
)
from backend.admin.user_store import get_user_store, reset_user_store  # noqa: E402
from backend.core.config import reset_settings_cache  # noqa: E402
from backend.core.telemetry import CallObservation  # noqa: E402
from backend.core.time import utc_now  # noqa: E402
from backend.main import app  # noqa: E402
from backend.metadata.mcp_catalog import classify_outcome  # noqa: E402
from backend.metadata.service_health import (  # noqa: E402
    MetadataViewer,
    assess_metadata_service,
    collect_metadata_service_signals,
)


class _FakeProm:
    def __init__(
        self,
        *,
        fail: bool = False,
        vector_searches: int = 12,
        lexical_searches: int = 3,
        vector_errors: dict[str, int] | None = None,
        embed_p95_sec: float | None = 0.045,
        slots_occupied: int = 2,
        slots_limit: int = 16,
        rejects: dict[str, int] | None = None,
    ) -> None:
        self.fail = fail
        self.vector_searches = vector_searches
        self.lexical_searches = lexical_searches
        self.vector_errors = vector_errors or {}
        self.embed_p95_sec = embed_p95_sec
        self.slots_occupied = slots_occupied
        self.slots_limit = slots_limit
        self.rejects = rejects or {}

    def query_instant(self, query: str, *, time: int | None = None) -> dict:
        del time
        if self.fail:
            raise HostSeriesUnavailable("prometheus down")
        if 'outcome="vector"' in query:
            return {"data": {"result": [{"metric": {}, "value": [0, str(self.vector_searches)]}]}}
        if 'outcome="lexical"' in query:
            return {"data": {"result": [{"metric": {}, "value": [0, str(self.lexical_searches)]}]}}
        if "refraq_catalog_search_vector_errors_total" in query:
            return {
                "data": {
                    "result": [
                        {"metric": {"reason": k}, "value": [0, str(v)]}
                        for k, v in self.vector_errors.items()
                    ]
                }
            }
        if "refraq_catalog_neighbor_seconds_bucket" in query:
            if self.embed_p95_sec is None:
                return {"data": {"result": []}}
            return {"data": {"result": [{"metric": {}, "value": [0, str(self.embed_p95_sec)]}]}}
        if "refraq_admission_slots_occupied" in query:
            return {"data": {"result": [{"metric": {}, "value": [0, str(self.slots_occupied)]}]}}
        if "refraq_admission_slots_limit" in query:
            return {"data": {"result": [{"metric": {}, "value": [0, str(self.slots_limit)]}]}}
        if "refraq_capacity_rejects_total" in query:
            return {
                "data": {
                    "result": [
                        {"metric": {"code": k}, "value": [0, str(v)]}
                        for k, v in self.rejects.items()
                    ]
                }
            }
        if "refraq_mcp_tool_calls_total" in query:
            return {
                "data": {
                    "result": [
                        {"metric": {"surface": "entity_mcp"}, "value": [0, "0"]},
                        {"metric": {"surface": "metadata_mcp"}, "value": [0, "100"]},
                    ]
                }
            }
        return {"data": {"result": []}}


@pytest.fixture(autouse=True)
def _clean_stores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
    reset_settings_cache()
    reset_call_usage_store()
    reset_user_store()
    reset_role_store()
    seed_roles(get_role_store())


def _obs(
    *,
    surface: str,
    target: str,
    code: str = "ok",
    status: int = 200,
    duration_ms: int = 40,
    user_id: str = "usr_1",
    token_id: str = "pat_1",
    hours_ago: int = 0,
) -> None:
    observe_call_usage(
        CallObservation(
            created_at=utc_now() - timedelta(hours=hours_ago),
            request_id="req_1",
            process="mcp" if surface == "metadata_mcp" else "api",
            surface=surface,
            target=target,
            kind="mcp_tool" if surface == "metadata_mcp" else "http",
            method=None if surface == "metadata_mcp" else "POST",
            status_code=status,
            code=code,
            message=None,
            duration_ms=duration_ms,
            user_id=user_id,
            actor_token_id=token_id,
            credential_kind="pat",
        )
    )


def test_summarize_call_usage_slo_and_redaction() -> None:
    now = utc_now()
    for _ in range(18):
        _obs(surface="metadata_mcp", target="search_objects", duration_ms=40)
    _obs(
        surface="metadata_mcp",
        target="search_objects",
        code="CATALOG_OBJECT_NOT_FOUND",
        duration_ms=90,
    )
    _obs(
        surface="metadata_mcp",
        target="run_sql",
        code="PLATFORM_TIMEOUT",
        duration_ms=12000,
    )
    _obs(
        surface="api",
        target="/catalog/objects/search",
        code="ok",
        duration_ms=80,
        hours_ago=2,
    )
    _obs(
        surface="api",
        target="/unrelated/route",
        code="INTERNAL_ERROR",
        status=500,
        duration_ms=100,
    )

    summary = summarize_call_usage(
        {"metadata_mcp": None, "api": {"/catalog/objects/search"}},
        now - timedelta(hours=3),
        classify=classify_outcome,
        until=now,
    )
    assert summary.total == 21
    assert summary.errors == 2
    assert summary.service_errors == 1
    assert summary.caller_rejects == 1
    assert summary.p95_ms == 100
    assert len(summary.hourly) == 4
    assert sum(p.calls for p in summary.hourly) == 21

    slo = slo_attainment(summary, availability_target=0.995, latency_target_ms=2000)
    assert slo.budget_exhausted is True
    assert slo.error_budget_remaining == 0.0
    assert slo.latency_compliant is True

    hidden = redact_actors(summary.actors, reveal=False)
    assert hidden[0].anonymized is True
    assert hidden[0].user_label == "Consumer #1"
    assert hidden[0].pat_id is None

    shown = redact_actors(summary.actors, reveal=True, label_lookup=lambda ids: {ids[0]: "Alice"})
    assert shown[0].anonymized is False
    assert shown[0].user_label == "Alice"
    assert shown[0].pat_id == "pat_1"


def test_assess_metadata_service_statuses_and_prom_fallback() -> None:
    viewer_ops = MetadataViewer(user_id="u1", can_see_identities=True)
    viewer_reader = MetadataViewer(user_id="u2", can_see_identities=False)

    for _ in range(25):
        _obs(surface="metadata_mcp", target="search_objects", code="ok", duration_ms=45)
        _obs(surface="api", target="/sources/{source_id}/query", code="QUERY_NOT_READONLY", status=400, duration_ms=30)

    ok_res = assess_metadata_service(
        viewer_ops,
        "1h",
        prom=_FakeProm(),  # type: ignore[arg-type]
        liveness=ProcessLivenessSnapshot(probe_status="ready", probe_target="127.0.0.1:8001", prom_up=True),
    )
    assert ok_res.total_calls == 50
    assert ok_res.service_errors == 0
    assert ok_res.caller_rejects == 25
    assert "METADATA_SERVICE_HIGH_ERROR_RATE" not in ok_res.reasons
    assert "METADATA_SEARCH_LEXICAL_FALLBACK" in ok_res.reasons  # no embedding model configured in test
    assert ok_res.dependencies.prom_available is True
    assert ok_res.dependencies.embedding_service is not None
    assert ok_res.dependencies.embedding_service.vector_ratio == 0.8
    assert ok_res.clients[0].anonymized is False

    redacted_res = assess_metadata_service(
        viewer_reader,
        "1h",
        prom=_FakeProm(fail=True),  # type: ignore[arg-type]
        liveness=ProcessLivenessSnapshot(probe_status="unreachable", probe_target="127.0.0.1:8001", prom_up=False),
    )
    assert redacted_res.status == "unhealthy"
    assert "METADATA_MCP_UNREACHABLE" in redacted_res.reasons
    assert redacted_res.dependencies.prom_available is False
    assert redacted_res.dependencies.embedding_service is None
    assert redacted_res.clients[0].anonymized is True


def test_metadata_signals_no_duplicate_with_service_health() -> None:
    users = get_user_store()
    u = users.create_user(
        account="sig_admin",
        display_name="Sig Admin",
        password_hash=hash_password("pass"),
        role_ids=("role_super_admin",),
    )
    for _ in range(25):
        _obs(surface="metadata_mcp", target="run_sql", code="PLATFORM_TIMEOUT", duration_ms=6000)

    perms = frozenset({"metadata:read", "host:read"})
    meta_sigs = collect_metadata_service_signals(
        u,
        perms,
        prom=_FakeProm(),  # type: ignore[arg-type]
        liveness=ProcessLivenessSnapshot(probe_status="ready", prom_up=True),
    )
    codes = {s["code"] for s in meta_sigs}
    assert "METADATA_SERVICE_HIGH_ERROR_RATE" in codes
    titled = next(s for s in meta_sigs if s["code"] == "METADATA_SERVICE_HIGH_ERROR_RATE")
    assert titled["title"] == "Metadata service error rate is high"

    ops_sigs = collect_service_health_signals(u, perms, prom=_FakeProm())  # type: ignore[arg-type]
    assert not any(s["id"].startswith("mcp_error_rate:metadata_mcp") for s in ops_sigs)


def test_http_metadata_service_health_rbac_and_redaction() -> None:
    roles = get_role_store()
    plain_role = RoleRecord(
        id="role_plain",
        key="plain",
        name="Plain",
        permissions=["console:access"],
    )
    roles.insert(plain_role)
    meta_role = RoleRecord(
        id="role_meta_reader",
        key="meta_reader",
        name="Meta Reader",
        permissions=["console:access", "metadata:read"],
    )
    roles.insert(meta_role)
    users = get_user_store()
    users.create_user(
        account="plain_u",
        display_name="Plain",
        password_hash=hash_password("pw"),
        role_ids=(plain_role.id,),
    )
    users.create_user(
        account="meta_u",
        display_name="Meta",
        password_hash=hash_password("pw"),
        role_ids=(meta_role.id,),
    )
    users.create_user(
        account="ops_u",
        display_name="Ops",
        password_hash=hash_password("pw"),
        role_ids=("role_super_admin",),
    )
    _obs(surface="metadata_mcp", target="search_objects", user_id="usr_x", token_id="pat_x")

    with TestClient(app) as client:
        client.post("/auth/login", json={"account": "plain_u", "password": "pw"})
        assert client.get("/metadata/service-health").status_code == 403

        client.post("/auth/login", json={"account": "meta_u", "password": "pw"})
        r_meta = client.get("/metadata/service-health?window=24h")
        assert r_meta.status_code == 200
        assert r_meta.json()["clients"][0]["anonymized"] is True

        client.post("/auth/login", json={"account": "ops_u", "password": "pw"})
        r_ops = client.get("/metadata/service-health?window=24h")
        assert r_ops.status_code == 200
        assert r_ops.json()["clients"][0]["anonymized"] is False
        assert SUPER_ADMIN_KEY == "super_admin"
