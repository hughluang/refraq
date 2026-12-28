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


def test_site_transport_is_not_stored_on_the_source(client):
    source = _make_source(client)
    path = "/sources/" + source["id"]
    assert "capture_transport" not in client.get(path).json()["source"]
    patched = client.patch(path, json={"capture_transport": FIELDS})
    assert patched.status_code == 200
    assert "capture_transport" not in patched.json()["source"]
    assert "capture_transport" not in client.get(path).json()["source"]
    assert client.patch("/mirror-setup/site", json={"revision": 0, "bootstrap_servers": FIELDS["bootstrap_servers"],
                                                    "connect_origin": FIELDS["connect_origin"]}).status_code == 200
    assert FIELDS["connect_origin"] not in client.get("/sources").text


def test_invalid_input_never_contacts_services_or_overwrites_settings(client, monkeypatch):
    monkeypatch.setattr(checks, "AdminClient", lambda *args: pytest.fail("unexpected request"))
    monkeypatch.setattr(checks.httpx, "Client", lambda **kwargs: pytest.fail("unexpected request"))
    for extra in ({"bootstrap_servers": "a:65536"}, {"connect_origin": "https://user:private@host"},
                  {"connect_origin": "https://host/path"}):
        response = client.patch("/mirror-setup/site", json={"revision": 0, **FIELDS, **extra})
        assert response.status_code == 422
        assert "private" not in response.text


def _adapters(monkeypatch, *, topics=(), status=200, tasks=(), cluster="cluster", plugin_version=None, root_status=200,
              topic_error=None, group_error=None, management_status=None):
    calls = []
    original = httpx.Client

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/":
            return httpx.Response(root_status, json={"version": "4", "kafka_cluster_id": cluster})
        if request.url.path == "/connector-plugins":
            return httpx.Response(200, json=[{"class": "io.debezium.connector.postgresql.PostgresConnector",
                                              "version": plugin_version or checks.CONNECTOR_VERSION}])
        code = management_status if management_status is not None else status
        if request.url.path.endswith("/status"):
            return httpx.Response(code, json={"name": "orders-cdc", "connector": {"state": "RUNNING"},
                                              "tasks": [{"state": value, "trace": "private"} for value in tasks]})
        return httpx.Response(code, json={"name": "orders-cdc"} if request.url.path.endswith("/config")
                              else {"offsets": []})

    def connect(**kwargs):
        assert kwargs["verify"] and not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return original(transport=httpx.MockTransport(handle), **kwargs)

    class Admin:
        def __init__(self, config):
            assert config["bootstrap.servers"] == FIELDS["bootstrap_servers"]
            assert config["security.protocol"] == "SSL"
            assert not config["allow.auto.create.topics"]
            assert config["enable.ssl.certificate.verification"]

        def list_topics(self, topic=None, *, timeout):
            visible = {name: SimpleNamespace(error=None) for name in topics}
            if topic is None:
                return SimpleNamespace(brokers={1: True}, cluster_id="cluster", topics=visible)
            error = None if topic_error is None else SimpleNamespace(code=lambda: topic_error)
            return SimpleNamespace(brokers={1: True}, cluster_id="cluster",
                                   topics={topic: SimpleNamespace(error=error)})

        def describe_consumer_groups(self, groups, request_timeout):
            if group_error is not None:
                raise checks.KafkaException(checks.KafkaError(group_error, "private"))
            return {name: SimpleNamespace(result=lambda timeout: SimpleNamespace(state="DEAD")) for name in groups}

    monkeypatch.setattr(checks, "AdminClient", Admin)
    monkeypatch.setattr(checks, "httpx", SimpleNamespace(Client=connect, HTTPError=httpx.HTTPError,
                                                         TimeoutException=httpx.TimeoutException))
    return calls


def test_transport_check_reads_metadata_and_all_tasks_without_saving(monkeypatch):
    calls = _adapters(monkeypatch, topics=["west.public.orders"], tasks=["RUNNING", "FAILED"], cluster="different")
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    evidence = result.evidence
    assert evidence.kafka.matches == evidence.kafka.brokers == 1
    assert result.cluster == "mismatch" and result.connector == "failed"
    assert calls == [("GET", "/"), ("GET", "/connector-plugins"), ("GET", "/connectors/orders-cdc/status"),
                     ("GET", "/connectors/orders-cdc/config"), ("GET", "/connectors/orders-cdc/offsets")]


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


def test_sql_store_no_longer_persists_source_transport(client):
    record = get_source_store().get_source(_make_source(client)["id"])
    assert not hasattr(record, "capture_transport")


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
    assert len(calls) == 5 and result.connect_tls == "verified"
    assert result.kafka == status and result.connect == "denied"
    assert result.plugin == "installed" and result.topic == "unknown" and result.connector == "noTasks"
    assert not result.connected and "private" not in result.model_dump_json()


def test_site_check_uses_saved_kafka_identity(client, monkeypatch):
    from backend.tests.test_mirror_setup import identity

    _adapters(monkeypatch)
    cert = identity()
    saved = client.patch("/mirror-setup/site", json={"revision": 0, "bootstrap_servers": FIELDS["bootstrap_servers"],
                                                     "connect_origin": FIELDS["connect_origin"],
                                                     "identities": {"kafka": {"ca": cert["ca"], "cert": cert["cert"],
                                                                              "key": cert["key"], "mechanism": "SCRAM-SHA-512",
                                                                              "username": "kafka", "password": "example-kafka"}}})
    assert saved.status_code == 200, saved.text
    assert "example-kafka" not in saved.text
    report = client.post("/mirror-setup/site/check", json={"revision": 1})
    assert report.status_code == 200, report.text
    assert "example-kafka" not in report.text
    assert report.json()["storage"] is False
    assert report.json()["storage_reason"] == "not_provisioned"
    assert report.json()["credential_read"] == "unverified"
    assert "storage_error" not in report.json()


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


def test_connect_root_is_not_enough_when_connector_management_is_denied(monkeypatch):
    _adapters(monkeypatch, management_status=403)
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS))
    assert result.connect == "denied" and result.plugin == "installed"
    assert result.evidence.connect.root.status == 200
    assert result.evidence.connect.status.status == 403
    assert result.evidence.connect.config.status == 403
    assert not result.connected


def test_kafka_cluster_metadata_is_not_enough_without_topic_or_group_access(monkeypatch):
    _adapters(monkeypatch, topic_error=checks.KafkaError.TOPIC_AUTHORIZATION_FAILED)
    denied_topic = checks.check_transport("postgresql", CaptureTransport(**FIELDS), group="refraq-source")
    assert denied_topic.kafka == "denied" and denied_topic.evidence.kafka.topic_access == "denied"
    assert denied_topic.evidence.kafka.group_access == "allowed"
    _adapters(monkeypatch, group_error=checks.KafkaError.GROUP_AUTHORIZATION_FAILED)
    denied_group = checks.check_transport("postgresql", CaptureTransport(**FIELDS), group="refraq-source")
    assert denied_group.kafka == "denied" and denied_group.evidence.kafka.group_access == "denied"
    assert "private" not in denied_group.model_dump_json()


def test_kafka_topic_denial_still_records_group_denial(monkeypatch):
    _adapters(monkeypatch, topic_error=checks.KafkaError.TOPIC_AUTHORIZATION_FAILED,
              group_error=checks.KafkaError.GROUP_AUTHORIZATION_FAILED)
    result = checks.check_transport("postgresql", CaptureTransport(**FIELDS), group="refraq-source")
    assert result.kafka == "denied"
    assert result.evidence.kafka.topic_access == "denied"
    assert result.evidence.kafka.group_access == "denied"
    assert "private" not in result.model_dump_json()
