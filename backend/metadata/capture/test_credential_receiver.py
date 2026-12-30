"""In-process gateway, isolated worker HTTP and a real private publication volume."""

import json
import os

import httpx
import pytest
from starlette.testclient import TestClient

from backend.metadata.capture.credential_delivery import CredentialDelivery
from backend.metadata.capture.credential_protocol import Authority, PREFIX
from backend.metadata.capture.credential_receiver import FIELD, Receiver, create_app
from backend.metadata.capture.credential_store import CredentialStore
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.test_runtime import command


def worker(request):
    if request.method == "GET":
        return httpx.Response(200, json={"kafka_cluster_id": "cluster"})
    assert request.url.path.endswith("/config/validate")
    ref = json.loads(request.content)[FIELD]
    assert "/.probe-" in ref
    errors = ["invalid"] if ref.endswith(":invalid}") else []
    return httpx.Response(
        200, json={"error_count": len(errors), "configs": [{"value": {"name": FIELD, "errors": errors}}]}
    )


def receiver(volume, handlers=(worker,)):
    store = CredentialStore(volume, os.getgid() or 19042)
    clients = [
        httpx.Client(base_url="http://worker", transport=httpx.MockTransport(handler)) for handler in handlers
    ]
    return Receiver(store, clients, "cluster")


def remote(volume):
    r = receiver(volume)
    return CredentialDelivery(lambda site: TestClient(create_app(r))), r.store.root


def test_worker_verification_requires_every_worker_and_counterexample(tmp_path):
    def ignores_invalid(request):
        if request.method == "GET":
            return worker(request)
        return httpx.Response(
            200, json={"error_count": 0, "configs": [{"value": {"name": FIELD, "errors": []}}]}
        )

    tmp_path.chmod(0o755)
    r = receiver(tmp_path, (worker, ignores_invalid))
    assert r.health()["credential_read"] == "fail"
    assert not list(r.store.root.iterdir())
    assert receiver(tmp_path).health()["credential_read"] == "pass"


def test_restart_missing_files_stale_operations_and_conflict(tmp_path):
    volume = tmp_path / "volume"
    volume.mkdir(mode=0o755)
    work = tmp_path / "private"
    work.mkdir()
    cmd = dict(command(1), kind="reconcile")
    connector = Authority.from_command(cmd).connector
    bundle = work / (connector + "_" + "a" * 32)
    bundle.mkdir()
    for key in ("login.properties", "source.ca", "connect.key"):
        p = bundle / key
        p.write_bytes(b"fixture")
        p.chmod(0o600)
    site = {"cluster_id": "cluster"}
    api, root = remote(volume)

    def publish():
        return api.publish(site, cmd, bundle, "postgresql", 1, applied=False)

    token = publish()
    assert not (root / bundle.name / "connect.key").exists()
    api, _ = remote(volume)
    assert publish() == token
    (root / bundle.name / "login.properties").unlink()
    assert publish() == token and (root / bundle.name / "login.properties").exists()
    receiver(volume).store.remove(bundle.name)
    assert publish() == token and (root / bundle.name).exists()
    with TestClient(create_app(receiver(volume))) as client:
        path = PREFIX + "/" + connector + "/" + bundle.name
        assert "fixture" not in client.get(path).text
        payload = dict(
            cluster_id="cluster",
            authority=Authority.from_command(cmd).model_dump(),
            engine="postgresql",
            files={"source.ca": "YQ==", "login.properties": "YQ=="},
        )
        assert client.put(path, json=dict(payload, cluster_id="wrong")).status_code == 400
        assert client.put(path, json=payload).status_code == 409
        payload["files"]["extra"] = "YQ=="
        assert client.put(path, json=payload).status_code == 400
        assert client.put(path.replace(connector, "other"), json=payload).status_code == 400
    with pytest.raises(RuntimeBlocked, match="credential_store"):
        api.retire({"cluster_id": "wrong"}, command(3), work)
    assert (root / bundle.name).exists()
    with TestClient(create_app(receiver(volume))) as client:
        newer = Authority.from_command(dict(command(2), kind="reconcile"))
        next_path = PREFIX + "/" + connector + "/" + connector + "_" + "b" * 32
        del payload["files"]["extra"]
        assert client.put(next_path, json=dict(payload, authority=newer.model_dump())).is_success
        assert (root / bundle.name).exists()
        assert client.get(path).json() == {"state": "absent"}
    with pytest.raises(RuntimeBlocked, match="credential_revision_conflict"):
        publish()
    retired = api.retire(site, command(3), work)
    assert api.retire(site, command(3), work) == retired
    assert not list(root.iterdir())
    with TestClient(create_app(receiver(volume))) as client:
        assert client.put(path, json=payload).status_code == 409
    assert not list(root.iterdir())


def test_lost_reply_is_reconciled_without_reupload_and_cluster_is_checked(tmp_path):
    volume = tmp_path / "volume"
    volume.mkdir()
    volume.chmod(0o755)
    r = receiver(volume)
    cmd = dict(command(), kind="reconcile")
    connector = Authority.from_command(cmd).connector
    bundle = tmp_path / (connector + "_" + "b" * 32)
    bundle.mkdir()
    for key in ("login.properties", "source.ca"):
        (bundle / key).write_bytes(b"fixture")
        (bundle / key).chmod(0o600)
    puts = []

    def handle(request):
        path = request.url.path.removeprefix(PREFIX + "/").split("/")
        if path == ["health"]:
            return httpx.Response(200, json=r.health())
        response = r.handle(request.method, *path, request.content)
        if request.method == "PUT":
            puts.append(request.url.path)
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json=response)

    api = CredentialDelivery(
        lambda _: httpx.Client(base_url="https://gateway", transport=httpx.MockTransport(handle))
    )

    def send(cluster):
        return api.publish({"cluster_id": cluster}, cmd, bundle, "postgresql", 1, applied=False)

    with pytest.raises(RuntimeBlocked, match="credential_store"):
        send("wrong")
    with pytest.raises(RuntimeBlocked, match="private_http_uncertain"):
        send("cluster")
    assert send("cluster") and len(puts) == 1


def test_material_identity_changes_only_after_local_loss(tmp_path):
    from backend.metadata.capture.credential_delivery import material_bundle
    from backend.metadata.capture.runtime_store import CommandJournal

    connector = Authority.from_command(command()).connector
    journal = CommandJournal(tmp_path)

    def build():
        with material_bundle(journal, tmp_path, connector, "logical") as path:
            if not (path / "source.ca").exists():
                (path / "source.ca").write_bytes(b"ca")
                (path / "source.ca").chmod(0o600)
            return path

    try:
        initial = build()
        assert initial == build()
        (initial / "source.ca").unlink()
        assert initial != build()
    finally:
        journal.close()
