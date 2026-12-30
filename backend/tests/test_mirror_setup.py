"""Console setup for the site CDC service and Source CA."""

from datetime import timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from backend.core.time import utc_now
from backend.metadata.capture.setup_store import heartbeat_runtime, read, save, transaction
from backend.tests.test_sources_jobs import _make_source
from backend.tests.test_sources_jobs import client as client


def identity(*, is_ca=True, valid_days=1):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "fixture")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(utc_now() - timedelta(days=1))
        .not_valid_after(utc_now() + timedelta(days=valid_days))
        .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return {
        "ca": cert.public_bytes(serialization.Encoding.PEM).decode(),
        "cert": cert.public_bytes(serialization.Encoding.PEM).decode(),
        "key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode(),
    }


def register_ca(client, pem):
    response = client.post("/mirror-setup/cas", json={"name": "fixture", "pem": pem})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_source_setup_is_write_only_and_revision_bound(client):
    sid = _make_source(client)["id"]
    path = f"/sources/{sid}/mirror-setup"
    assert client.get(path).json()["revision"] == 0
    cert = identity()
    response = client.patch(path, json=dict(revision=0, identities={"source": {"ca": cert["ca"]}}))
    assert response.status_code == 200, response.text
    assert "BEGIN" not in response.text
    assert client.patch(path, json=dict(revision=0, identities={"source": {"ca": cert["ca"]}})).status_code == 409
    heartbeat_runtime()
    assert read(None, "site").status["runtime_until"] > 0


def test_status_reports_unconfigured_site_progress(client):
    status = client.get("/mirror-setup/status")
    assert status.status_code == 200, status.text
    assert status.json() == {
        "configured": False, "sync_ready": False,
        "capture_source_count": 0,
        "sync_table_count": 0,
        "published_count": 0,
    }


def test_site_setup_keeps_transport_secrets_off_the_response(client):
    cert = identity()
    payload = dict(revision=0, bootstrap_servers="broker:9093", connect_origin="https://connect.example:8443",
                   identities={"kafka": {"ca": cert["ca"], "cert": cert["cert"], "key": cert["key"]},
                               "connect": {"ca": cert["ca"], "cert": cert["cert"], "key": cert["key"]}})
    response = client.patch("/mirror-setup/site", json=payload)
    assert response.status_code == 200, response.text
    assert "BEGIN" not in response.text
    body = client.get("/mirror-setup/site").json()
    assert body["bootstrap_servers"] == "broker:9093"
    assert body["configured"] is False
    assert "enabled" not in body


def test_ca_library_lists_registered_authority(client):
    key = register_ca(client, identity()["ca"])
    listed = client.get("/mirror-setup/cas")
    assert listed.status_code == 200 and listed.json()["items"][0]["id"] == key
    assert "BEGIN" not in listed.text


def test_source_checks_use_saved_site_and_do_not_disclose_it(client, monkeypatch):
    from types import SimpleNamespace
    from backend.metadata.capture import setup_store
    from backend.metadata.capture.engines import CONNECTOR_VERSION

    sid = _make_source(client)["id"]
    path = f"/sources/{sid}/mirror-setup/check"
    body = client.post(path).json()
    assert not body["ready"] and body["items"][0]["reason"] == "unconfigured"
    assert client.get("/mirror-setup/site").json()["connector_version"] == CONNECTOR_VERSION
    with transaction() as session:
        row = read(session, "site", lock=True)
        row.status = dict(row.status, configured=True)
        save(session, row)
    monkeypatch.setattr(setup_store, "resolve_site", lambda *_: {
        "identities": {"kafka": {"mechanism": "PLAIN", "username": "private-value"}},
        "bootstrap_servers": "private-broker:9093",
    })

    def probe(draft, engine, source_id):
        assert source_id == sid and engine == "postgresql"
        checks = dict(kafka=True, connect=True, cluster=True, credential_store="pass", credential_read="pass", runtime=True, storage=True)
        return checks, "cluster", SimpleNamespace(plugin="wrongVersion")

    monkeypatch.setattr(setup_store, "_probe_services", probe)
    response = client.post(path)
    assert response.status_code == 200 and "private-" not in response.text
    assert not response.json()["ready"]
    assert [item["reason"] for item in response.json()["items"] if item["reason"]] == ["wrongVersion"]


def test_non_postgres_history_requires_ssl_and_checks_separate_identity(client, monkeypatch):
    from types import SimpleNamespace
    from backend.metadata.capture import setup_store, transport_check

    with transaction() as session:
        row = read(session, "site", lock=True)
        row.status = dict(row.status, configured=True)
        save(session, row)
    site = dict(bootstrap_servers="broker:9093", connect_origin="https://connect.example",
                identities={"kafka": {"mechanism": "PLAIN"}})
    monkeypatch.setattr(setup_store, "resolve_site", lambda *_: site)
    checks = dict(kafka=True, connect=True, cluster=True, credential_store="pass", credential_read="pass", runtime=True, storage=True)
    monkeypatch.setattr(setup_store, "_probe_services", lambda *_: (checks, "cluster", SimpleNamespace(plugin="installed")))
    for engine in ("mysql", "oracle", "mssql"):
        source = SimpleNamespace(engine=engine, id="sample", status="active")
        report = setup_store.check_source_services(source)
        assert not report["ready"] and report["items"][-1]["reason"] == "history_tls_identity_required"
    site["identities"]["history"] = {"ca": "fixture"}
    monkeypatch.setattr(transport_check, "check_history_brokers", lambda *_: "unknown")
    assert not setup_store.check_source_services(source)["ready"]
    monkeypatch.setattr(transport_check, "check_history_brokers", lambda *_: "pass")
    assert setup_store.check_source_services(source)["ready"]


def test_site_requires_fresh_publication_probe_and_rotates_ca_only(client, monkeypatch):
    from types import SimpleNamespace
    from backend.metadata.capture import setup_store, transport_check
    from backend.metadata.mirrors import composition

    cert = identity()
    path = "/mirror-setup/site"
    assert "agent" not in client.get(path).json()
    assert client.post(path + "/agents").status_code == 404
    def check(*args, cluster_ids, plugins, **kwargs):
        cluster_ids["kafka"] = "cluster"
        plugins["postgresql"] = True
        return SimpleNamespace(kafka="reachable", connect="reachable", cluster="match", plugin="installed")
    monkeypatch.setattr(transport_check, "check_transport", check)
    monkeypatch.setattr(composition, "compose_mirrors", lambda _: SimpleNamespace(close=lambda: None))
    payload = dict(revision=0, configured=True, bootstrap_servers="broker:9093",
                   connect_origin="https://connect.example", identities={
                       "connect": cert, "kafka": dict(ca=cert["ca"], mechanism="PLAIN",
                                                    username="fixture", password="private-value")})
    for status in ("unknown", "fail", "pass"):
        heartbeat_runtime()
        monkeypatch.setattr(setup_store.credential_delivery, "probe",
                            lambda *_: dict(credential_store=status, credential_read="unknown"))
        report = client.post(path + "/check", json=payload).json()
        assert report["ready"] == (status == "pass")
        assert report["credential_store"] == status and "agent" not in report
        assert report["credential_read"] == "unknown"
        response = client.patch(path, json=payload)
        assert response.status_code == (200 if status == "pass" else 409)
    ca = identity()["ca"]
    result = client.patch(path, json={"revision": 1, "rotate_ca": {
        "connect": {"ca": ca}, "kafka": {"ca": ca}}})
    assert result.status_code == 200
    assert "private-value" not in result.text and "BEGIN" not in result.text
    _, stored = setup_store.site_setup(preview=True)
    assert stored["identities"]["kafka"]["password"] == "private-value"
    assert stored["identities"]["connect"]["key"] == cert["key"]
    assert stored["identities"]["connect"]["ca"] == ca
    assert stored["history_revision"] == 2
    row = read(None, "site")
    row.status["runtime_until"] = 0
    save(None, row)
    expired = client.get(path).json()
    assert expired["credential_store"] == "unknown" and expired["runtime_reason"] == "never_seen"


def test_site_check_reports_stable_runtime_and_storage_reasons(client, monkeypatch):
    from backend.metadata.mirrors import composition
    from backend.metadata.mirrors.errors import MirrorError

    path = "/mirror-setup/site"
    unread = client.get(path).json()
    assert unread["runtime_online"] is False and unread["runtime_reason"] == "never_seen"
    heartbeat_runtime(credential_store="pass")
    online = client.get(path).json()
    assert online["runtime_online"] is True and "runtime_reason" not in online
    row = read(None, "site")
    row.status["runtime_until"] = utc_now().timestamp() - 1
    save(None, row)
    stale = client.get(path).json()
    assert stale["runtime_online"] is False and stale["runtime_reason"] == "stale"
    payload = dict(revision=0, bootstrap_servers="broker:9093", connect_origin="https://connect.example")
    report = client.post(path + "/check", json=payload).json()
    assert report["storage"] is False and report["storage_reason"] == "not_provisioned"
    assert report["runtime"] is False and report["runtime_reason"] == "stale"
    assert "storage_error" not in report and "/run/" not in str(report)
    monkeypatch.setattr(composition, "compose_mirrors",
                        lambda _: (_ for _ in ()).throw(MirrorError("MIRROR_READ_UNAVAILABLE", 503)))
    failed = client.post(path + "/check", json=payload).json()
    assert failed["storage"] is False and failed["storage_reason"] == "unreachable"
    assert "MIRROR_READ_UNAVAILABLE" not in str(failed) and "storage_error" not in failed


def test_site_check_classifies_kafka_and_connect_causes(client, monkeypatch):
    from types import SimpleNamespace
    from backend.metadata.capture import setup_store, transport_check
    from backend.metadata.capture.transport_check import ConnectEvidence, KafkaEvidence, RequestEvidence, TransportEvidence

    cert = identity()
    payload = dict(revision=0, bootstrap_servers="broker:9093", connect_origin="https://connect.example",
                   identities={"kafka": cert, "connect": cert})
    assert client.patch("/mirror-setup/site", json=payload).status_code == 200

    def check(*args, cluster_ids, plugins, **kwargs):
        cluster_ids["kafka"] = "cluster"
        plugins["postgresql"] = True
        evidence = TransportEvidence(
            bootstrap_servers="broker:9093", connect_origin="https://connect.example",
            topic_prefix="refraq_probe", connector_name="refraq_probe",
            expected_class="example", expected_version="1",
            kafka=KafkaEvidence(topic_access="denied", group_access="denied", issue="authorization"),
            connect=ConnectEvidence(
                root=RequestEvidence(status=200, issue=None),
                plugins=RequestEvidence(status=200, issue=None),
                status=RequestEvidence(status=403, issue=None),
                config=RequestEvidence(status=403, issue=None),
                offsets=RequestEvidence(status=403, issue=None),
            ),
        )
        return SimpleNamespace(kafka="denied", connect="denied", cluster="unknown", plugin="installed",
                               evidence=evidence)

    monkeypatch.setattr(transport_check, "check_transport", check)
    report = client.post("/mirror-setup/site/check", json={"revision": 1}).json()
    assert report["ready"] is False
    assert report["credential_read"] == "unknown"
    assert report["causes"]["kafka"] == {
        "code": "permission_denied", "missing": ["topic", "group"],
        "topic_prefix": "refraq_", "group_prefix": "refraq-", "principal": "CN=fixture",
    }
    assert report["causes"]["connect"] == {
        "code": "connector_paths_denied", "paths": ["status", "config", "offsets"], "status": 403,
    }
    assert "BEGIN" not in str(report) and "private" not in str(report)
