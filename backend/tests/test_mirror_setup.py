"""Exercise Console setup through the dynamic runtime with signed service doubles."""

from contextlib import closing
from datetime import timedelta
from time import time
from unittest.mock import Mock

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from backend.core.time import utc_now
from backend.metadata.capture import control, installation, runtime, supervisor
from backend.metadata.capture.engines import CONNECTOR_VERSION
from backend.metadata.capture.runtime_adapters import PrivateHTTP
from backend.metadata.capture.runtime_store import CommandJournal
from backend.metadata.capture.scope import AUTHORITY_KEYS
from backend.metadata.capture.setup_store import read, reserve, snapshot
from backend.metadata.capture.store import load_binding
from backend.metadata.capture.test_runtime import allocation_observation, observation
from backend.metadata.capture.transport_check import TransportCheck
from backend.tests.test_capture_transport import FIELDS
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
        .public_bytes(serialization.Encoding.PEM)
        .decode()
    )
    return dict(
        ca=cert,
        cert=cert,
        key=key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
    )


def register_ca(client, ca):
    response = client.post("/mirror-setup/cas", json={"name": "Cluster CA", "pem": ca})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def managed(client, cert):
    return dict(ca_id=register_ca(client, cert["ca"]), cert=cert["cert"], key=cert["key"])


def test_write_only_revision_and_address_binding(client):
    sid = _make_source(client)["id"]
    path = f"/sources/{sid}/mirror-setup"
    assert client.get("/mirror-setup").json()[0]["id"] == sid
    assert client.get(path).json()["revision"] == 0
    cert = identity()
    payload = dict(revision=0, transport=FIELDS, identities={"api_connect": cert, "connect": managed(client, identity())})
    response = client.patch(path, json=payload)
    assert response.status_code == 200, response.text
    assert "BEGIN" not in response.text and "BEGIN" not in read(None, sid).ciphertext
    assert (
        response.json()["identities"]["api_connect"]["fingerprint"]
        != response.json()["identities"]["connect"]["fingerprint"]
    )
    assert client.patch(path, json=payload).status_code == 409
    assert client.post(f"/sources/{sid}/transport-check", json=FIELDS).status_code == 409
    assert (
        client.patch(
            path, json=dict(revision=1, transport=dict(FIELDS, connect_origin="https://different"))
        ).status_code
        == 422
    )
    invalid = client.patch(
        path, json=dict(revision=1, identities={"api_kafka": dict(cert, key=identity()["key"])})
    )
    assert invalid.status_code == 422 and "BEGIN" not in invalid.text
    assert client.patch(path, json=dict(revision=1, identities={"api_connect": None})).json()[
        "identities"
    ].keys() == {"connect"}
    assert (
        client.get(f"/sources/{_make_source(client, key='other', database='other')['id']}/mirror-setup").json()[
            "identities"
        ]
        == {}
    )


@pytest.fixture
def configured(client):
    sid = _make_source(client)["id"]
    path = f"/sources/{sid}"
    cert = identity()
    keys = {role: ed25519.Ed25519PrivateKey.generate() for role in ("gateway", "notification", "receipt")}
    trust = {
        role: dict(
            kid=role,
            issuer=role,
            audience="runtime",
            public_key=key.public_key()
            .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            .decode(),
        )
        for role, key in keys.items()
    }
    site = "/mirror-setup/site"
    assert (
        client.patch(site, json=dict(revision=0, trust=dict(trust, receipt=trust["gateway"]))).status_code == 422
    )
    target = dict(
        host="target",
        port=5432,
        database="restricted",
        gateway_password="fixture-gateway",
        applier_password="fixture-applier",
        ca=cert["ca"],
        timeout_ms=5000,
        connect_timeout_seconds=5,
    )
    response = client.patch(site, json=dict(revision=0, trust=trust, target=target))
    assert response.status_code == 200, response.text
    assert "fixture-" not in response.text and "BEGIN" not in response.text
    client.patch(
        path, json=dict(capture_credential=dict(username="capture", password="fixture-login"))
    ).raise_for_status()
    transport_client = managed(client, cert)
    payload = dict(
        revision=0,
        transport=FIELDS,
        endpoints={role: f"https://{role}" for role in keys},
        identities={**dict.fromkeys(keys, cert), **dict.fromkeys(["kafka", "connect"], transport_client), "source": {"ca": cert["ca"]}},
        signal_table="public.signals",
        instances=["node"],
    )
    client.patch(path + "/mirror-setup", json=payload).raise_for_status()
    assert reserve("other", 1, 30) == []
    assert reserve("node", 1, 30) == [sid]
    return sid, keys


def test_signed_checks_installation_restart_and_rotation(client, configured, tmp_path, monkeypatch):
    sid, keys = configured
    path = f"/sources/{sid}"
    calls = []
    tables = []
    cluster = "cluster"
    wrong_key = True

    def check(*args, cluster_ids, runtime, identities):
        assert runtime and identities["connect"]["key"]
        cluster_ids["kafka"] = cluster
        return TransportCheck(
            checked_at=utc_now(),
            evidence={**FIELDS, "expected_version": CONNECTOR_VERSION, "expected_class": "io.debezium.connector.postgresql.PostgresConnector",
                      "kafka": {"brokers": 2}, "connect": {"root": {"status": 403, "issue": None}}},
            kafka="reachable",
            connect="denied",
            plugin="installed",
            connect_tls="verified",
            kafka_tls="verified",
        )

    connector = {"state": "STOPPED", "config": None}

    def request(self, method, url, payload=None, **kwargs):
        role = self.client.base_url.host
        calls.append((role, url))
        purpose = "observation:check"
        extra = {"verified": True}
        if url.startswith("/connectors/"):
            if url.endswith("/config"):
                if method == "PUT":
                    connector["config"] = payload
                return connector["config"]
            if url.endswith("/status"):
                return dict(connector=dict(state=connector["state"]), tasks=[dict(state=connector["state"])])
            connector["state"] = "RUNNING" if url.endswith("/resume") else "STOPPED"
            return None
        body = {}
        if url.endswith("/observations"):
            cmd = payload["command"]
            purpose = "observation:" + payload["phase"]
            body = observation(cmd, payload["phase"])
            body.pop("signature")
            extra = dict(observation=body)
            payload = dict(
                scope=load_binding(None, sid)["allocation"]["scope"]["profile"],
                authority=body["authority"],
                operation_id=cmd["operation_id"],
            )
        elif url.endswith("/installations"):
            purpose = "observation:installation"
            profile = dict(
                source_id=sid,
                connector_name=FIELDS["connector_name"],
                topic_prefix=FIELDS["topic_prefix"],
                host="127.0.0.1",
                port=5432,
                database="MES",
                tables=["public.orders"],
                publication="pub",
                slot="slot",
                server_version_num=180006,
                snapshot=dict(
                    signal_table="public.signals",
                    signal_relation_identity="1:2",
                    notification_topic="events",
                    notification_partition=dict(runtime_cluster_id=cluster, topic_incarnation_id="events"),
                ),
            )
            decoder = dict(
                schema_name="public",
                table_name="orders",
                table_identity="object",
                connector_version=CONNECTOR_VERSION,
            )
            extra = dict(
                profile=profile,
                cluster_id=cluster,
                tables=[
                    dict(
                        decoder=decoder,
                        partition_identity=dict(runtime_cluster_id=cluster, topic_incarnation_id="orders"),
                    )
                ],
                limits={},
                max_age_seconds=30,
            )
        elif url.endswith("/assignment-authorizations"):
            purpose = "owner_allocation"
        elif url.endswith("/owner-allocations"):
            purpose = "observation:owner_allocation"
            extra = dict(observation=allocation_observation(payload))
            cmd = payload["command"]
            payload = dict(
                scope=payload["scope"],
                operation_id=cmd["operation_id"],
                authority={k: cmd[k] for k in AUTHORITY_KEYS},
            )
        now = int(time())
        claims = dict(
            payload,
            **extra,
            iss=role,
            aud="runtime",
            iat=now,
            exp=now + 60,
            nbf=now,
            jti="fixture",
            purpose=purpose,
        )
        key = keys["gateway"] if wrong_key else keys[role]
        return {**body, "signature": jwt.encode(claims, key, algorithm="EdDSA", headers={"kid": role})}

    monkeypatch.setattr(supervisor, "probe_login", Mock())
    monkeypatch.setattr(supervisor, "compose_mirrors", Mock())
    monkeypatch.setattr(supervisor, "check_transport", check)
    monkeypatch.setattr(PrivateHTTP, "request", request)
    monkeypatch.setattr(runtime, "lifecycle_checks", lambda *_: {})
    monkeypatch.setattr(runtime.SourceDelivery, "prepare", lambda *_: ())
    monkeypatch.setattr(runtime.SourceDelivery, "validate_installation", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime.SourceDelivery, "poll_once", lambda *_: None)
    monkeypatch.setattr(runtime.SourceDelivery, "snapshot_bindings", lambda *_: [])
    monkeypatch.setattr(control, "record_mirror_stop_evidence", Mock())
    monkeypatch.setattr(installation._REGISTRY["postgresql"].profile, "validate_source", lambda *_: None)
    for module in (supervisor, control, runtime):
        monkeypatch.setattr(module, "read_dispatch_scope", lambda *args, **kwargs: list(tables))
    for module in (installation, control):
        monkeypatch.setattr(module, "read_published_scope", lambda *_: list(tables))
    with (
        closing(CommandJournal(tmp_path)) as journal,
        closing(supervisor.Supervisor(journal, "node", runtime.assemble)) as worker,
    ):
        assert client.post(path + "/mirror-runtime-check").status_code == 202
        assert not worker.tick(sid)
        assert snapshot(sid)["status"]["report"]["receipt"] == "blocked"
        report = client.get(path + "/mirror-runtime-check").json()["report"]["transport"]
        assert report["evidence"]["connect"]["root"]["status"] == 403
        wrong_key = False
        client.post(path + "/mirror-runtime-check").raise_for_status()
        assert worker.tick(sid) and worker.tick(sid)
        assert snapshot(sid)["status"]["state"] == "verified"
        assert all(url.endswith("/checks") for _, url in calls)
        tables.append(
            dict(included=True, mirror_id="mirror", table_identity="object", qualified_table="public.orders")
        )
        assert worker.tick(sid), (calls, snapshot(sid)["status"])
        state = load_binding(None, sid)
        assert state["owner_epoch"] == 1 and snapshot(sid)["status"]["state"] == "applied"
        assert connector["state"] == "RUNNING" and "fixture-login" not in str(connector["config"])
        assert connector["config"]["database.password"].startswith("${file:")
        worker.remove(sid)
        assert worker.tick(sid)
        assert load_binding(None, sid)["owner_epoch"] == 1
        assert (
            client.patch(
                path + "/mirror-setup", json=dict(revision=1, transport=dict(FIELDS, topic_prefix="other"))
            ).status_code
            == 409
        )
        client.patch(
            path + "/mirror-setup", json=dict(revision=1, identities={"source": {"ca": identity()["ca"]}})
        ).raise_for_status()
        assert load_binding(None, sid)["control_revision"] == state["control_revision"] + 1
        cluster = "another"
        assert not worker.tick(sid)
        assert load_binding(None, sid)["owner_epoch"] == 1

        worker.remove(sid)
        tables.clear()
        assert worker.tick(sid), calls
        assert connector["state"] == "STOPPED" and load_binding(None, sid)["stop_ack"]


def test_sql_reservation_persists_and_expiry_cannot_replace_owner(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.metadata.capture import setup_store

    with closing(create_engine("sqlite://").connect()) as connection:
        setup_store.SetupRow.__table__.create(connection)
        connection.commit()
        transaction = sessionmaker(connection).begin
        monkeypatch.setattr(setup_store, "transaction", transaction)
        with transaction() as session:
            for key in ("site", "first", "second"):
                row = read(session, key)
                row.status = {} if key == "site" else {"allowed": ["a", "b"]}
                setup_store.save(session, row)
        assert reserve("a", 1, 30) == ["first"]
        with transaction() as session:
            first = read(session, "first")
            first.status = dict(first.status, locked=True)
            read(session, "site").status = {"nodes": {}}
        assert reserve("b", 2, 30) == ["second"]
        with transaction() as session:
            assert read(session, "first").status["instance"] == "a"
            assert read(session, "second").status["instance"] == "b"


def test_console_pem_establishes_mutual_tls_without_network(client, tmp_path):
    import ssl

    from backend.metadata.capture.material import client_files, kafka_settings, tls_context
    from backend.metadata.capture.setup_store import unseal

    issuer = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test-ca")])

    def issue(name, key, is_ca=False):
        leaf = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
        return (
            x509.CertificateBuilder()
            .subject_name(leaf)
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(utc_now() - timedelta(minutes=1))
            .not_valid_after(utc_now() + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(True, False, False, False, False, is_ca, is_ca, False, False), critical=True
            )
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer.public_key()), critical=False
            )
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
            .sign(issuer, hashes.SHA256())
            .public_bytes(serialization.Encoding.PEM)
            .decode()
        )

    ca = issue("test-ca", issuer, True)

    def leaf(name, password=None):
        key = ec.generate_private_key(ec.SECP256R1())
        encryption = (
            serialization.BestAvailableEncryption(password.encode()) if password else serialization.NoEncryption()
        )
        return dict(
            ca=ca,
            cert=issue(name, key),
            key_password=password,
            key=key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
            ).decode(),
        )

    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.verify_mode = ssl.CERT_REQUIRED
    server.load_verify_locations(cadata=ca)
    files = client_files(tmp_path, "server", leaf("connect.example"))
    server.load_cert_chain(files["cert_file"], files["key_file"])

    def handshake(context):
        incoming, outgoing, inbound, outbound = (ssl.MemoryBIO() for _ in range(4))
        local = context.wrap_bio(incoming, outgoing, server_hostname="connect.example")
        remote = server.wrap_bio(inbound, outbound, server_side=True)
        for _ in range(10):
            done = True
            for peer, source, dest in ((local, outgoing, inbound), (remote, outbound, incoming)):
                try:
                    peer.do_handshake()
                except ssl.SSLWantReadError:
                    done = False
                dest.write(source.read())
            if done:
                return remote.getpeercert()["subject"][0][0][1]
        pytest.fail("TLS handshake did not finish")

    sid = _make_source(client)["id"]
    payload = dict(
        revision=0,
        transport=FIELDS,
        identities={"api_connect": leaf("check", "fixture-passphrase"), "api_kafka": leaf("broker-check")},
    )
    client.patch(f"/sources/{sid}/mirror-setup", json=payload).raise_for_status()
    stored = unseal(read(None, sid))["identities"]
    assert handshake(tls_context(stored["api_connect"])) == "check"
    with pytest.raises(ssl.SSLError):
        handshake(tls_context({"ca": ca}))
    settings = kafka_settings(tmp_path, FIELDS["bootstrap_servers"], stored["api_kafka"])
    broker = ssl.create_default_context(cafile=settings["ssl.ca.location"])
    broker.load_cert_chain(settings["ssl.certificate.location"], settings["ssl.key.location"])
    assert handshake(broker) == "broker-check"
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in tmp_path.iterdir())


def test_ca_library_rotation_is_scoped_and_preserves_credentials(client):
    from backend.metadata.capture import ca_library
    from backend.metadata.capture.setup_store import unseal

    sid = _make_source(client)["id"]
    path = f"/sources/{sid}/mirror-setup"
    cas = "/mirror-setup/cas"
    first, second = identity(), identity()
    for invalid in (
        first["key"],
        first["ca"] + first["key"],
        first["ca"] * 2,
        identity(is_ca=False)["ca"],
        identity(valid_days=0)["ca"],
    ):
        r = client.post(cas, json=dict(name="invalid", pem=invalid))
        assert r.status_code == 422 and "BEGIN" not in r.text
    old = managed(client, first)
    old_id = old["ca_id"]
    assert client.post(cas, json=dict(name="duplicate", pem=first["ca"])).status_code == 409
    assert (
        client.patch(path, json=dict(revision=0, transport=FIELDS, identities={"kafka": first})).status_code
        == 422
    )
    assert (
        client.patch(
            path, json=dict(revision=0, transport=FIELDS, identities={"connect": {"ca_id": old_id}})
        ).status_code
        == 422
    )
    assert (
        client.patch(path, json=dict(revision=0, transport=FIELDS, identities={"history": old})).status_code
        == 422
    )
    payload = dict(revision=0, transport=FIELDS, identities={"connect": old, "kafka": {"ca_id": old_id}})
    saved = client.patch(path, json=payload).json()
    assert saved["identities"]["connect"]["authority"]["id"] == old_id
    assert saved["identities"]["kafka"]["ca"]
    assert client.get(f"{cas}/{old_id}/usage?limit=1").json()["total"] == 2
    assert "ca" not in unseal(read(None, sid))["identities"]["kafka"]
    new_id = register_ca(client, second["ca"])
    assert client.get(path).json()["status"]["stamp"] == saved["status"]["stamp"]
    change = dict(name="Retired", enabled=False, revision=1)
    assert client.patch(f"{cas}/{old_id}", json=change).status_code == 200
    assert client.patch(f"{cas}/{old_id}", json=change).status_code == 409
    assert client.get(path + "/cas").json()["total"] == 1
    assert "BEGIN" not in client.get(cas).text
    assert client.patch(path, json=dict(revision=1, ca_updates={"connect": old_id})).status_code == 422
    rotate = dict(revision=1, ca_updates={"connect": new_id})
    assert (
        client.patch(
            path, json=dict(rotate, transport=dict(FIELDS, connect_origin="https://new"))
        ).status_code
        == 422
    )
    result = client.patch(path, json=rotate)
    assert result.status_code == 200 and "BEGIN" not in result.text
    material = ca_library.resolve(None, sid, unseal(read(None, sid)))["identities"]
    assert material["connect"] == dict(first, ca=second["ca"])
    assert material["kafka"] == {"ca": first["ca"]}
    assert client.get(f"{cas}/{old_id}/usage").json()["total"] == 1
    assert client.patch(path, json=dict(revision=2, identities={"kafka": None})).status_code == 200
    assert client.get(f"{cas}/{old_id}/usage").json()["total"] == 0
    assert client.patch(f"{cas}/{old_id}", json=dict(change, revision=2, enabled=True)).status_code == 200
    assert client.get(path + "/cas").json()["total"] == 2


def test_sql_ca_bindings_and_bundle(client):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from backend.metadata.capture import ca_library as lib

    pem = identity()["ca"] + identity()["ca"]
    with Session(create_engine("sqlite://")) as session:
        session.connection().exec_driver_sql("CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT)")
        session.connection().exec_driver_sql("INSERT INTO sources VALUES ('s', 'Visible'), ('x', 'Hidden')")
        lib.Authority.__table__.create(session.connection())
        lib.Binding.__table__.create(session.connection())
        ca = lib.create(session, lib.ImportCa(name="Local", pem=pem))
        assert len(ca["certificates"]) == 2
        assert lib.catalog(session, "local", 5, 0)["items"] == [ca]
        from backend.metadata.source_access import SourceIdSet

        lib.bind(session, "s", {"kafka": ca["id"]})
        lib.bind(session, "x", {"history": ca["id"]})
        scope = SourceIdSet(all_sources=False, source_ids=frozenset({"s"}))
        page = lib.usage(session, ca["id"], scope, 10, 0)
        assert page["total"] == 1 and page["items"][0]["name"] == "Visible"
        session.commit()
        data = {"identities": {"kafka": {}}}
        assert lib.resolve(session, "s", data)["identities"]["kafka"]["ca"] == pem
        lib.bind(session, "s", {})
        assert lib.selections(session, "s") == {}


def test_history_ca_rotation_updates_only_the_selected_provider(client, tmp_path):
    from backend.metadata.capture import ca_library
    from backend.metadata.capture.engines import _REGISTRY
    from backend.metadata.capture.setup_store import unseal

    response = client.post(
        "/sources",
        json=dict(
            key="shop",
            name="Shop",
            kind="database",
            engine="mysql",
            access=dict(
                host="shop.example",
                port=3306,
                database="shop",
                username="fixture",
                password="fixture",
                ssl_mode="disable",
            ),
        ),
    )
    assert response.status_code == 201, response.text
    sid = response.json()["source"]["id"]
    path = f"/sources/{sid}/mirror-setup"
    cert = identity()
    old = register_ca(client, cert["ca"])
    new = register_ca(client, identity()["ca"])
    ids = {"source": {"ca": cert["ca"]}, "history": {"ca_id": old}, "kafka": {"ca_id": old}}
    client.patch(path, json=dict(revision=0, transport=FIELDS, identities=ids)).raise_for_status()
    assert read(None, sid).status["provider_revision"] == 1
    client.patch(path, json=dict(revision=1, ca_updates={"kafka": new})).raise_for_status()
    assert read(None, sid).status["provider_revision"] == 1
    client.patch(path, json=dict(revision=2, ca_updates={"history": new})).raise_for_status()
    assert read(None, sid).status["provider_revision"] == 3
    data = ca_library.resolve(None, sid, unseal(read(None, sid)))
    assert data["identities"]["history"]["ca"] == data["identities"]["kafka"]["ca"]
    _, history = installation.engine_material(_REGISTRY["mysql"], tmp_path, data)
    assert history["history"]["bootstrap_servers"] == FIELDS["bootstrap_servers"]
    assert history["history"]["security"]["security.protocol"] == "SSL"
    assert (
        client.patch(
            path,
            json=dict(
                revision=3,
                transport=dict(FIELDS, bootstrap_servers="new:9093"),
                identities={"kafka": {"ca_id": new}},
            ),
        ).status_code
        == 422
    )
