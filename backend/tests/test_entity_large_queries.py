"""Through the MCP catalog, Job state machine and signed HTTP route."""

import asyncio
import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pyarrow.parquet as pq
import pytest
from starlette.testclient import TestClient

from backend.tests.test_entity_mcp_run_sql import world as world  # noqa: F401
from backend.admin.principal import ResourceSurface, mcp_authorization
from backend.admin.token_store import get_token_store
from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.entity.access.compiler import compile_policy
from backend.entity.access.plan import load_head, load_policy
from backend.entity.access.store import get_access_store
from backend.entity.access.views import persist_ready
from backend.entity.large_queries import download, registry, runner
from backend.entity.large_queries.models import LargeQuery
from backend.entity.large_queries.parquet import write_result
from backend.entity.mcp.http import create_mcp_http_app
from backend.entity.mcp.server import mcp
from backend.jobs.store import get_job_store


@pytest.fixture
def invoke(world, tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "entity_results_dir", tmp_path)
    monkeypatch.setattr(settings, "refraq_browser_facing_host", "refraq.example")
    monkeypatch.setattr(settings, "entity_download_signing_key", "testing-only" * 4)
    monkeypatch.setattr(registry, "admit_job", lambda _: True)

    def call(name, account="reader", **kwargs):
        secret = world["secrets"][account]
        with mcp_authorization("Bearer " + secret, surface=ResourceSurface.ENTITY_MCP):
            response = asyncio.run(mcp.call_tool(name, kwargs))
        return json.loads(response.content[0].text)

    return call


def _fake_execute(row, prepared, job, limit):
    parts = iter([[("a",)], [("b",)], []])
    cursor = SimpleNamespace(description=[None], fetchmany=lambda _: next(parts))
    return write_result(
        registry.result_path(row),
        cursor,
        [{"name": "sku", "type": "text"}],
        limit,
        lambda: None,
    )


@pytest.fixture
def ready(invoke, monkeypatch):
    monkeypatch.setattr(runner, "_execute", _fake_execute)
    submitted = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")
    assert submitted.get("status") == "queued", submitted
    qid = submitted["query_id"]
    job_id = registry.lookup(qid).job_id
    assert runner.run_large_query(job_id)["status"] == "succeeded"
    return registry.lookup(qid)


def _headers(link):
    parsed = urlsplit(link["download_url"])
    assert parsed.netloc == "refraq.example" and parsed.scheme == "https"
    query = parse_qs(parsed.query)
    return {
        "X-Refraq-Download-Ticket": query["ticket"][0],
        "X-Refraq-Download-Signature": query["sig"][0],
    }


def test_submit_retry_cancel(invoke):
    assert (
        invoke("submit_large_query", account="noread", sql="bad")["error"]["code"]
        == "AUTH_FORBIDDEN"
    )
    for sql in ("SELECT 1", "DELETE FROM sql_alpha", "SELECT * FROM sql_hidden"):
        assert "error" in invoke("submit_large_query", sql=sql)
    sql = "SELECT sku FROM sql_alpha"
    result = invoke("submit_large_query", sql=sql, request_key="k")
    assert result["status"] == "queued"
    assert invoke("submit_large_query", sql=sql, request_key="k") == result
    assert "error" in invoke(
        "submit_large_query", sql=sql + " LIMIT 2", request_key="k"
    )
    assert "error" in invoke("submit_large_query", sql=sql)
    qid = result["query_id"]
    row = registry.lookup(qid)
    assert sql not in row.encrypted_sql
    assert get_job_store().get(row.job_id).input == {"query_id": qid}
    assert "error" in invoke("get_query_download_url", query_id=qid)
    assert invoke("cancel_large_query", query_id=qid)["status"] == "cancelled"
    assert runner.run_large_query(row.job_id)["status"] == "cancelled"
    assert invoke("get_large_query", query_id=qid)["status"] == "cancelled"
    registry.purge_results()
    assert registry.lookup(qid).encrypted_sql is None


def test_download_range_rotation_and_revocation(invoke, ready, caplog):
    caplog.set_level("INFO", logger=download.__name__)
    path = f"/mcp/entity/results/{ready.id}"
    manifest = invoke("get_large_query", query_id=ready.id)["result"]
    assert manifest["row_count"] == 2 and not ready.encrypted_sql
    assert pq.read_table(registry.result_path(ready)).to_pydict() == {"sku": ["a", "b"]}
    link = invoke("get_query_download_url", query_id=ready.id)
    assert "download_url" in link, link
    headers = _headers(link)
    with TestClient(create_mcp_http_app()) as client:
        assert client.get(path).status_code == 404
        assert (
            client.get(
                path, headers={**headers, "X-Refraq-Download-Signature": "a" * 64}
            ).status_code
            == 404
        )
        assert client.get(path[:-1] + "x", headers=headers).status_code == 404
        response = client.head(path, headers=headers)
        assert int(response.headers["content-length"]) == manifest["size_bytes"]
        etag = response.headers["etag"]
        first = client.get(path, headers={**headers, "Range": "bytes=0-20"})
        assert first.status_code == 206
        assert (
            f"query={ready.id} issuer={ready.token_id} status=206 bytes=21 complete=True"
            in caplog.text
        )
        assert "no-store" in first.headers["cache-control"]
        assert (
            client.get(path, headers={**headers, "Range": "bytes=9999999-"}).status_code
            == 416
        )
        fresh = _headers(invoke("get_query_download_url", query_id=ready.id))
        assert client.get(path, headers=headers).status_code == 404
        rest = client.get(
            path, headers={**fresh, "Range": "bytes=21-", "If-Range": etag}
        )
        assert rest.status_code == 206
        assert (
            hashlib.sha256(first.content + rest.content).hexdigest() == link["sha256"]
        )
        assert client.get(path, headers=fresh).content == first.content + rest.content
        get_token_store().deactivate(ready.token_id, when=utc_now())
        assert client.get(path, headers=fresh).status_code == 404
    assert all(v not in caplog.text for v in headers.values())


def test_policy_change_and_file_expiry(invoke, ready, world):
    headers = _headers(invoke("get_query_download_url", query_id=ready.id))
    store = get_access_store()
    entity = world["ids"]["sql_alpha"]
    store.set_revision(entity, store.revision(entity) + 1)
    assert "error" in invoke("get_query_download_url", query_id=ready.id)
    with TestClient(create_mcp_http_app()) as client:
        assert (
            client.get(f"/mcp/entity/results/{ready.id}", headers=headers).status_code
            == 404
        )
    with registry.transaction() as session:
        session.get(LargeQuery, ready.id).expires_at = utc_now() - timedelta(seconds=2)
    registry.purge_results()
    assert not registry.result_path(ready).exists()
    assert invoke("get_large_query", query_id=ready.id)["result_status"] == "expired"


def test_expired_ticket_can_be_renewed_without_reexecution(invoke, ready, monkeypatch):
    headers = _headers(invoke("get_query_download_url", query_id=ready.id))
    path = f"/mcp/entity/results/{ready.id}"
    future = utc_now() + timedelta(minutes=16)
    monkeypatch.setattr(download, "utc_now", lambda: future)
    with TestClient(create_mcp_http_app()) as client:
        assert client.get(path, headers=headers).status_code == 404
        fresh = _headers(invoke("get_query_download_url", query_id=ready.id))
        assert client.get(path, headers=fresh).status_code == 200


def test_oversize_file_not_published(invoke, monkeypatch):
    monkeypatch.setattr(runner, "_execute", _fake_execute)
    monkeypatch.setattr(runner, "reserve", lambda _: 4)
    qid = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")["query_id"]
    row = registry.lookup(qid)
    assert runner.run_large_query(row.job_id)["status"] == "failed"
    assert not registry.result_path(row).exists()
    assert "error" in invoke("get_query_download_url", query_id=qid)


@pytest.mark.parametrize("when", ["queued", "running"])
def test_policy_change_blocks_execution_or_publication(
    invoke, world, monkeypatch, when
):
    store = get_access_store()
    entity = world["ids"]["sql_alpha"]

    def change_policy():
        revision = store.revision(entity) + 1
        store.set_revision(entity, revision)
        head = load_head(entity)
        persist_ready(head, compile_policy(load_policy(head, revision)), revision)

    def execute(row, prepared, job, limit):
        assert when == "running"
        result = _fake_execute(row, prepared, job, limit)
        change_policy()
        return result

    monkeypatch.setattr(runner, "_execute", execute)
    qid = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")["query_id"]
    row = registry.lookup(qid)
    if when == "queued":
        change_policy()
    assert runner.run_large_query(row.job_id)["status"] == "failed"
    code = invoke("get_large_query", query_id=qid)["error_code"]
    assert code == "ENTITY_LARGE_QUERY_NOT_FOUND"
    assert not registry.result_path(row).exists()
    assert registry.lookup(qid).manifest is None
    logs = [entry for entry in store.logs_for_entity(entity) if entry.verb == "sql"]
    assert [entry.outcome_code for entry in logs] == (
        [code] if when == "running" else []
    )


def test_unconfigured_download_refuses_submission(invoke, monkeypatch):
    monkeypatch.setattr(get_settings(), "entity_download_signing_key", None)
    result = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")
    assert result["error"]["code"] == "ENTITY_DOWNLOAD_UNAVAILABLE"


def test_missing_limit_registration_does_not_silently_use_seed(invoke, monkeypatch):
    from backend.admin.system_parameters import registry as parameters

    monkeypatch.delitem(parameters._registry, "entity_large_query_timeout_sec")
    result = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")
    assert result["error"]["code"] == "SYSTEM_PARAMETER_UNREGISTERED"


def test_storage_error_is_redacted(invoke, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("sensitive SQL parameter")

    monkeypatch.setattr("backend.entity.mcp.large.enqueue", unavailable)
    result = invoke("submit_large_query", sql="SELECT sku FROM sql_alpha")
    assert result["error"]["code"] == "MCP_ERROR"
    assert "sensitive" not in str(result)


def test_delegated_link_bound_to_issuer_and_client(invoke, world, monkeypatch):
    from backend.admin.oauth.runtime_store import get_oauth_runtime_store

    runtime = get_oauth_runtime_store()
    with mcp_authorization(
        "Bearer " + world["secrets"]["reader"], surface=ResourceSurface.ENTITY_MCP
    ) as principal:
        uid = principal.user_id
    for client in ("one", "two"):
        _, world["secrets"][client] = runtime.issue_token(
            user_id=uid,
            client_id=client,
            provider_id="provider",
            scopes=("entity:data_read",),
            surfaces=("entity_mcp",),
            ttl_sec=900,
        )
    monkeypatch.setattr(runner, "_execute", _fake_execute)
    qid = invoke("submit_large_query", "one", sql="SELECT sku FROM sql_alpha")[
        "query_id"
    ]
    assert runner.run_large_query(registry.lookup(qid).job_id)["status"] == "succeeded"
    for other in ("two", "reader"):
        assert "error" in invoke("get_query_download_url", other, query_id=qid)
    headers = _headers(invoke("get_query_download_url", "one", query_id=qid))
    with TestClient(create_mcp_http_app()) as client:
        path = f"/mcp/entity/results/{qid}"
        assert client.head(path, headers=headers).status_code == 200
        runtime.revoke_for_user(uid)
        assert client.get(path, headers=headers).status_code == 404


def test_sweep_removes_only_old_unregistered_artifacts(invoke, tmp_path):
    import os

    path = tmp_path / "2020-01-01" / ("eq_" + "0" * 32) / "result.part"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"partial")
    unrelated = path.parent.parent / "other"
    unrelated.write_bytes(b"keep")
    assert registry.purge_results() == 0
    for item in (path, path.parent):
        os.utime(item, (1, 1))
    assert registry.purge_results() == 1
    assert not path.exists()
    assert unrelated.read_bytes() == b"keep"


def test_admission_sweep_reports_cleanup_and_redacts_failures(monkeypatch):
    from backend.worker import tasks

    monkeypatch.setattr(tasks, "sweep_admitted_jobs", lambda: 3)
    monkeypatch.setattr(registry, "purge_results", lambda: 2)
    assert tasks._sweep_job_admission() == {"dispatched": 3, "purged_results": 2}

    def fail():
        raise OSError("private result path")

    monkeypatch.setattr(registry, "purge_results", fail)
    with pytest.raises(RuntimeError, match="^Entity query cleanup failed$"):
        tasks._sweep_job_admission()


def test_parquet_stream_size_and_content(tmp_path):
    """Opt in to 100, 1024 or 10240 MiB of synthetic input with REFRAQ_PARQUET_TEST_MIB."""
    import os
    import random
    import time

    mib = int(os.getenv("REFRAQ_PARQUET_TEST_MIB", "2"))
    assert mib in (2, 100, 1024, 10240)
    expected = mib * 4096
    source = random.Random(42)
    before = hashlib.sha256()
    after = hashlib.sha256()
    emitted = 0

    def fetchmany(n):
        nonlocal emitted
        assert 1 <= n <= 256
        rows = []
        for _ in range(min(n, expected - emitted)):
            payload = source.randbytes(256)
            before.update(payload)
            rows.append((payload,))
        emitted += len(rows)
        return rows

    path = tmp_path / "stream" / "result.parquet"
    start = time.monotonic()
    result = write_result(
        path,
        SimpleNamespace(description=[None], fetchmany=fetchmany),
        [{"name": "payload", "type": "bytea"}],
        (mib * 2) << 20,
        lambda: None,
    )
    elapsed = time.monotonic() - start
    assert result["row_count"] == expected
    assert result["size_bytes"] == path.stat().st_size
    with path.open("rb") as file:
        assert hashlib.file_digest(file, "sha256").hexdigest() == result["sha256"]
    with pq.ParquetFile(path) as parquet:
        for batch in parquet.iter_batches(batch_size=4096):
            for item in batch.column(0).to_pylist():
                after.update(item)
    assert before.digest() == after.digest()
    print(
        f"input_mib={mib} file_bytes={path.stat().st_size} write_seconds={elapsed:.3f}"
    )
