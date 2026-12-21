"""Source-scoped transport storage and API-network checks with isolated adapters."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from backend.metadata.capture import transport_check as checks
from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.sources.store import SqlSourceStore, get_source_store
from backend.tests.test_sources_jobs import client as client, _make_source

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

    monkeypatch.setattr(checks, "AdminClient", Admin)
    monkeypatch.setattr(checks, "httpx", SimpleNamespace(Client=connect, HTTPError=httpx.HTTPError,
                                                         TimeoutException=httpx.TimeoutException))
    return calls


def test_transport_check_reads_metadata_and_all_tasks_without_saving(client, monkeypatch):
    path = "/sources/" + _make_source(client)["id"]
    audit = Mock()
    monkeypatch.setattr("backend.metadata.routers.sources.persist_audit_event", audit)
    calls = _adapters(monkeypatch, topics=["west.public.orders"], tasks=["RUNNING", "FAILED"], cluster="different")
    response = client.post(path + "/transport-check", json=FIELDS)
    assert response.status_code == 200, response.text
    result = response.json()
    evidence = result.pop("evidence")
    assert evidence["kafka"]["matches"] == evidence["kafka"]["brokers"] == 1
    assert evidence["connect"]["tasks"] == {"RUNNING": 1, "FAILED": 1}
    assert evidence["connect"]["versions"] == [checks.CONNECTOR_VERSION]
    assert evidence["connect"]["cluster_id_present"] and evidence["kafka"]["cluster_id_present"]
    assert all(value not in response.text for value in ("private", "west.public.orders", "different"))
    assert result.pop("checked_at").endswith("Z")
    assert audit.call_args.kwargs["detail"] == result
    for key in ("kafka", "connect"):
        assert evidence[key]["verify_certificate"] and evidence[key]["verify_hostname"]
    assert result == dict(kafka_tls="verified", connect_tls="verified", cluster="mismatch", kafka="reachable", connect="reachable", cluster_mismatch=True,
                          connector="failed", topic="prefixSeen", plugin="installed")
    assert calls == [("GET", "/"), ("GET", "/connector-plugins"), ("GET", "/connectors/orders-cdc/status")]
    assert client.get(path).json()["source"]["capture_transport"] is None


def test_transport_check_before_first_deployment(monkeypatch):
    _adapters(monkeypatch, status=404, topics=["western.orders"], plugin_version="2.3.1.Final")
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.evidence.connect.status.status == 404
    assert result.evidence.connect.versions == ["2.3.1.Final"]
    assert result.evidence.kafka.matches == 0
    assert result.connector == "notApplicable" and result.topic == "notApplicable"
    assert result.plugin == "wrongVersion" and not result.cluster_mismatch


def test_existing_connector_requires_visible_prefixed_topics(monkeypatch):
    _adapters(monkeypatch, topics=["western.orders"], tasks=["RUNNING"])
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.connector == "running" and result.topic == "prefixMissing"


def test_visible_prefixed_topics_count_before_connector_exists(monkeypatch):
    _adapters(monkeypatch, status=404, topics=["west.public.orders"])
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.connector == "notApplicable" and result.topic == "prefixSeen"


def test_transport_check_keeps_connect_result_when_kafka_fails(monkeypatch):
    _adapters(monkeypatch, tasks=["RUNNING"])
    def failed(config):
        raise RuntimeError("private")
    monkeypatch.setattr(checks, "AdminClient", failed)
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.kafka == "unavailable" and result.topic == "unknown"
    assert result.connector == "running" and "private" not in result.model_dump_json()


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
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.evidence.kafka.matches is None
    assert result.evidence.connect.root.status == 403
    assert result.evidence.connect.plugins.status == 200
    assert len(calls) == 3 and result.connect_tls == "verified"
    assert result.kafka == status and result.connect == "denied"
    assert result.plugin == "installed" and result.topic == "unknown" and result.connector == "noTasks"
    assert not result.connected and "private" not in result.model_dump_json()


def test_check_uses_only_the_selected_identity(client, monkeypatch):
    _adapters(monkeypatch)
    path = "/sources/" + _make_source(client)["id"]
    setup = {"revision": 0, "transport": FIELDS, "identities": {
        role: {"username": role, "password": "example-" + role, "mechanism": "SCRAM-SHA-512"}
        for role in ("api_kafka", "kafka")}}
    from backend.tests.test_mirror_setup import identity, register_ca

    setup["identities"]["kafka"]["ca_id"] = register_ca(client, identity()["ca"])
    saved = client.patch(path + "/mirror-setup", json=setup)
    assert saved.status_code == 200, saved.text
    assert "example-" not in saved.text
    config = Mock()
    monkeypatch.setattr(checks, "AdminClient", config)
    result = client.post(path + "/transport-check", json={"revision": 1})
    assert result.status_code == 200
    assert config.call_args.args[0]["sasl.username"] == "api_kafka"
    config.reset_mock()
    mismatch = {"revision": 1, "transport": dict(FIELDS, bootstrap_servers="other:9093")}
    assert client.post(path + "/transport-check", json=mismatch).status_code == 422
    config.assert_not_called()


def test_draft_check_resolves_runtime_ca_without_saving_or_reusing_on_new_host(client, monkeypatch):
    from backend.tests.test_mirror_setup import identity, register_ca

    path = "/sources/" + _make_source(client)["id"]
    url = path + "/transport-check?identity=runtime"
    _adapters(monkeypatch)
    ca = identity()["ca"]
    patch = {"revision": 0, "transport": FIELDS, "identities": {"kafka": {"ca_id": register_ca(client, ca)}}}
    settings = Mock(wraps=checks.kafka_settings)
    monkeypatch.setattr(checks, "kafka_settings", settings)
    response = client.post(url, json=patch)
    assert response.status_code == 200, response.text
    assert settings.call_args.args[2]["ca"].strip() == ca.strip()
    assert client.get(path + "/mirror-setup").json()["revision"] == 0
    assert client.patch(path + "/mirror-setup", json=patch).status_code == 200
    settings.reset_mock()
    changed = dict(FIELDS, bootstrap_servers="other:9093")
    assert client.post(url, json={"revision": 1, "transport": changed}).status_code == 422
    settings.assert_not_called()
    assert client.post(url, json={"revision": 1}).status_code == 200
    assert settings.call_args.args[2]["ca"].strip() == ca.strip()


@pytest.mark.parametrize("failure", ["timeout", "invalid", "tls"])
def test_transport_evidence_distinguishes_missing_http_response_and_invalid_fields(monkeypatch, failure):
    original = httpx.Client
    _adapters(monkeypatch)

    def handle(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("private")
        if failure == "tls":
            raise httpx.ConnectError("private") from checks.ssl.SSLError("private")
        if request.url.path == "/":
            return httpx.Response(200, json={"version": "4.0", "private": "private"})
        if request.url.path == "/connector-plugins":
            return httpx.Response(403)
        return httpx.Response(200, content=b"private")

    monkeypatch.setattr(checks.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    evidence = result.evidence.connect
    assert evidence.root.issue == failure
    assert "private" not in result.model_dump_json()
    if failure == "invalid":
        assert evidence.valid_version and not evidence.valid_cluster_field
        assert evidence.plugins.status == 403 and result.plugin == "unknown"
        assert evidence.status.issue == "invalidJson"
    else:
        assert evidence.root.status is None
        assert evidence.plugins.issue == evidence.status.issue == "skipped"
