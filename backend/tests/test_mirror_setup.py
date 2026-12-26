"""Console setup for the site CDC service and Source CA."""

from datetime import timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from backend.core.time import utc_now
from backend.metadata.capture.setup_store import heartbeat_runtime, read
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


def test_site_setup_keeps_transport_secrets_off_the_response(client):
    cert = identity()
    payload = dict(revision=0, bootstrap_servers="broker:9093", connect_origin="https://connect.example:8443",
                   identities={"kafka": {"ca": cert["ca"], "cert": cert["cert"], "key": cert["key"]},
                               "connect": {"ca": cert["ca"], "cert": cert["cert"], "key": cert["key"]}})
    response = client.patch("/mirror-setup/site", json=payload)
    assert response.status_code == 200, response.text
    assert "BEGIN" not in response.text
    assert client.get("/mirror-setup/site").json()["bootstrap_servers"] == "broker:9093"


def test_ca_library_lists_registered_authority(client):
    key = register_ca(client, identity()["ca"])
    listed = client.get("/mirror-setup/cas")
    assert listed.status_code == 200 and listed.json()["items"][0]["id"] == key
    assert "BEGIN" not in listed.text
