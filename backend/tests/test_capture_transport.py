"""Source-scoped transport storage and API-network checks with isolated adapters."""

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from backend.metadata.capture import transport_check as checks
from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.sources.store import SqlSourceStore, get_source_store
from backend.tests.test_sources_jobs import client, _make_source

FIELDS = {
    "bootstrap_servers": "broker-1:9093,broker-2:9093",
    "connect_origin": "https://connect.example:8443",
    "connector_name": "orders-cdc",
    "topic_prefix": "west",
}


def test_transport_patch_retain_and_clear(client):
    source = _make_source(client)
    path = "/sources/" + source["id"]
    response = client.patch(path, json={"capture_transport": {**FIELDS, "connect_origin": FIELDS["connect_origin"] + "/"}})
    assert response.status_code == 200, response.text
    assert response.json()["source"]["capture_transport"] == FIELDS
    assert client.get(path).json()["source"]["capture_transport"] == FIELDS
    assert client.patch(path, json={"name": "Renamed"}).json()["source"]["capture_transport"] == FIELDS
    assert get_source_store().get_source(source["id"]).capture_revision == 0
    assert FIELDS["connect_origin"] not in client.get("/sources").text
    assert client.patch(path, json={"capture_transport": None}).json()["source"]["capture_transport"] is None


def test_invalid_input_never_contacts_services_or_overwrites_settings(client, monkeypatch):
    path = "/sources/" + _make_source(client)["id"]
    monkeypatch.setattr(checks, "AdminClient", lambda *args: pytest.fail("unexpected request"))
    monkeypatch.setattr(checks.httpx, "Client", lambda **kwargs: pytest.fail("unexpected request"))
    for extra in ({"bootstrap_servers": "a:65536"}, {"connect_origin": "https://user:private@host"},
                  {"connect_origin": "https://host/path"}, {"connector_name": "bad/name"},
                  {"topic_prefix": "bad prefix"}, {"password": "private"}):
        for url, data in ((path, {"capture_transport": {**FIELDS, **extra}}), (path + "/transport-check", {**FIELDS, **extra})):
            response = client.patch(url, json=data) if url == path else client.post(url, json=data)
            assert response.status_code == 422
            assert "private" not in response.text
    assert client.get(path).json()["source"]["capture_transport"] is None


def _adapters(monkeypatch, *, topics=(), status=200, tasks=(), cluster="cluster", plugin_version=None, root_status=200):
    calls = []
    original = httpx.Client

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/":
            return httpx.Response(root_status, json={"version": "4", "kafka_cluster_id": cluster})
        if request.url.path == "/connector-plugins":
            return httpx.Response(200, json=[{"class": "io.debezium.connector.postgresql.PostgresConnector",
                                              "version": plugin_version or checks.CONNECTOR_VERSION}])
        return httpx.Response(status, json={"name": "orders-cdc", "connector": {"state": "RUNNING"},
                                            "tasks": [{"state": value, "trace": "private"} for value in tasks]})

    def connect(**kwargs):
        assert kwargs["verify"] and not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return original(transport=httpx.MockTransport(handle), **kwargs)

    class Admin:
        def __init__(self, config):
            assert config["bootstrap.servers"] == FIELDS["bootstrap_servers"]
            assert config["security.protocol"] == "SSL"
            assert not config["allow.auto.create.topics"]
            assert config["enable.ssl.certificate.verification"]

        def list_topics(self, *, timeout):
            return SimpleNamespace(brokers={1: True}, cluster_id="cluster",
                                   topics={name: SimpleNamespace(error=None) for name in topics})

    monkeypatch.setattr(checks, "get_settings", lambda: SimpleNamespace(capture_transport_check_file=None))
    monkeypatch.setattr(checks, "AdminClient", Admin)
    monkeypatch.setattr(checks, "httpx", SimpleNamespace(Client=connect, HTTPError=httpx.HTTPError,
                                                         TimeoutException=httpx.TimeoutException))
    return calls


def test_transport_check_reads_metadata_and_all_tasks_without_saving(client, monkeypatch):
    path = "/sources/" + _make_source(client)["id"]
    calls = _adapters(monkeypatch, topics=["west.public.orders"], tasks=["RUNNING", "FAILED"], cluster="different")
    response = client.post(path + "/transport-check", json=FIELDS)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result.pop("checked_at").endswith("Z")
    assert result == dict(kafka="reachable", connect="reachable", cluster_mismatch=True,
                          connector="failed", topic="prefixSeen", plugin="installed")
    assert calls == [("GET", "/"), ("GET", "/connector-plugins"), ("GET", "/connectors/orders-cdc/status")]
    assert client.get(path).json()["source"]["capture_transport"] is None


def test_transport_check_before_first_deployment(monkeypatch):
    _adapters(monkeypatch, status=404, topics=["western.orders"], plugin_version="other")
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    assert result.connector == "notCreated" and result.topic == "prefixMissing"
    assert result.plugin == "wrongVersion" and not result.cluster_mismatch


def test_transport_check_keeps_connect_result_when_kafka_fails(monkeypatch):
    _adapters(monkeypatch, tasks=["RUNNING"])
    def failed(config):
        raise RuntimeError("private")
    monkeypatch.setattr(checks, "AdminClient", failed)
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    assert result.kafka == "unavailable" and result.topic == "unknown"
    assert result.connector == "running" and "private" not in result.model_dump_json()


def test_transport_check_does_not_send_private_credentials_to_draft_targets(monkeypatch):
    monkeypatch.setattr(checks, "get_settings", lambda: SimpleNamespace(capture_transport_check_file="protected"))
    monkeypatch.setattr(checks, "protected_json", lambda _: {
        "source": {"kafka": {"bootstrap.servers": "other:9093", "security.protocol": "SASL_SSL"},
                   "connect_tls": {"origin": "https://other.example"}},
    })
    monkeypatch.setattr(checks, "AdminClient", lambda *args: pytest.fail("unexpected Kafka request"))
    monkeypatch.setattr(checks, "private_tls_context", lambda *args: pytest.fail("unexpected credential read"))
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    assert result.kafka == result.connect == "profileMismatch"
    assert checks.check_transport("other", "postgresql", CaptureTransport(**FIELDS)).kafka == "profileError"


def test_sql_store_transport_round_trip(client):
    record = get_source_store().get_source(_make_source(client)["id"])
    session = Mock()
    store = SqlSourceStore()
    created = store.create_source_on(session, replace(record, capture_transport=FIELDS))
    row = session.add.call_args.args[0]
    assert created.capture_transport == row.capture_transport == FIELDS
    session.get.return_value = row
    changed = {**FIELDS, "topic_prefix": "east"}
    saved = store.save_source_on(session, replace(created, capture_transport=changed))
    assert saved.capture_transport == row.capture_transport == changed
    cleared = store.save_source_on(session, replace(saved, capture_transport=None))
    assert cleared.capture_transport is row.capture_transport is None


@pytest.mark.parametrize(("code", "status"), [
    (checks.KafkaError._TIMED_OUT, "timeout"),
    (checks.KafkaError.CLUSTER_AUTHORIZATION_FAILED, "denied"),
])
def test_service_errors_are_redacted_and_not_reported_as_missing(monkeypatch, code, status):
    calls = _adapters(monkeypatch, root_status=403)
    monkeypatch.setattr(checks, "AdminClient", Mock(side_effect=checks.KafkaException(checks.KafkaError(code, "private"))))
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    assert calls == [("GET", "/")]
    assert result.kafka == status and result.connect == "denied"
    assert result.plugin == result.topic == result.connector == "unknown"
    assert not result.connected and "private" not in result.model_dump_json()


def test_private_check_profile_and_connector_without_tasks(monkeypatch, tmp_path):
    calls = _adapters(monkeypatch)
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"source": {
        "kafka": {"bootstrap.servers": FIELDS["bootstrap_servers"], "security.protocol": "SSL"},
        "connect_tls": {"origin": FIELDS["connect_origin"], "ca_file": "ca", "cert_file": "cert", "key_file": "key"},
    }}))
    profile.chmod(0o644)
    monkeypatch.setattr(checks, "get_settings", lambda: SimpleNamespace(capture_transport_check_file=profile))
    context = Mock(return_value=True)
    monkeypatch.setattr(checks, "private_tls_context", context)
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    assert result.kafka == result.connect == "profileError"
    assert not calls
    context.assert_not_called()
    profile.chmod(0o600)
    result = checks.check_transport("source", "postgresql", CaptureTransport(**FIELDS))
    context.assert_called_once_with("ca", "cert", "key")
    assert result.connected and result.connector == "noTasks"
