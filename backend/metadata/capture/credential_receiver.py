"""Connect-host credential receiver. Serve only behind the trusted mTLS gateway."""

import json
import os
from pathlib import Path
import ssl
import tempfile
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from backend.metadata.capture.credential_protocol import (
    CONNECTOR,
    MAX_BODY,
    PREFIX,
    PROVIDER,
    Installation,
    Retirement,
    check_name,
    digest,
)
from backend.metadata.capture.credential_store import (
    CredentialStore,
    credential_volume,
    sync_directory,
)
from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_json


PLUGIN = "org.apache.kafka.connect.mirror.MirrorHeartbeatConnector"
FIELD = "emit.heartbeats.enabled"


def worker_read(client, name, cluster):
    """Only validate a fixed, non-secret fixture. Never create a connector."""
    with client.stream("GET", "/") as reply:
        if bounded_json(reply).get("kafka_cluster_id") != cluster:
            return False
    for key in ("valid", "invalid"):
        config = {
            "connector.class": PLUGIN,
            "name": "refraq_read_check",
            "source.cluster.alias": "probe",
            FIELD: "${file:" + PROVIDER + "/" + name + "/probe.properties:" + key + "}",
        }
        with client.stream(
            "PUT", f"/connector-plugins/{PLUGIN}/config/validate", json=config
        ) as reply:
            report = bounded_json(reply)
        fields = [
            item["value"]
            for item in report["configs"]
            if item["value"]["name"] == FIELD
        ]
        if len(fields) != 1 or not isinstance(fields[0]["errors"], list):
            return False
        if key == "valid":
            if report["error_count"] != 0 or fields[0]["errors"]:
                return False
        elif not fields[0]["errors"] or report["error_count"] != len(
            fields[0]["errors"]
        ):
            return False
    return True


def bounded_json(response):
    if response.status_code != 200:
        raise ValueError()
    data = bytearray()
    for chunk in response.iter_bytes():
        data.extend(chunk)
        if len(data) > 1048576:
            raise ValueError()
    return json.loads(data)


class Receiver:
    """One writer per volume. Persist intent before changing files, ack only after verification."""

    def __init__(self, store, workers, cluster):
        self.store = store
        self.workers = workers
        self.cluster = cluster
        self.lock = Lock()
        self.checked = None
        self.until = 0

    def health(self):
        if monotonic() < self.until:
            return self.checked
        result = dict(credential_read="unknown", cluster_id=self.cluster)

        def verify(name):
            try:
                passed = self.workers and all(
                    worker_read(client, name, self.cluster) for client in self.workers
                )
                result["credential_read"] = "pass" if passed else "fail"
            except Exception:
                result["credential_read"] = "unknown"

        result["credential_store"] = self.store.probe(verify)
        if result["credential_store"] != "pass":
            result["credential_read"] = "unknown"
        self.checked = result
        self.until = monotonic() + 10
        return result

    def handle(self, method, connector, name, body):
        with self.lock:
            if not connector:
                return self.health()
            if not CONNECTOR.fullmatch(connector):
                raise ValueError()
            self.store.prepare()
            path = self.store.volume / ("." + connector + ".json")
            state = protected_json(path) if path.exists() else {"installed": {}}
            installed = state["installed"]

            def commit():
                fd, tmp = tempfile.mkstemp(dir=self.store.volume)
                try:
                    with os.fdopen(fd, "w") as f:
                        json.dump(state, f)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, path)
                    sync_directory(path.parent)
                finally:
                    Path(tmp).unlink(missing_ok=True)

            if method == "GET":
                if name is None:
                    return {"cluster_id": self.cluster, "revisions": sorted(installed)}
                check_name(connector, name)
                entry = installed.get(name)
                if name != state.get("current") or (
                    entry and entry["authority"] != state["authority"]
                ):
                    return {"state": "absent"}
                files = self.store.inspect(name)
                if not entry or not files or not entry.get("receipt"):
                    return {"state": "absent"}
                if files.keys() < set(entry["keys"]):
                    return {"state": "absent"}
                if digest(files) != entry["digest"]:
                    raise RuntimeBlocked("credential_revision_conflict")
                return {
                    "state": "installed",
                    "receipt": entry["receipt"],
                    "authority": entry["authority"],
                    "revision": name,
                }

            request = (
                Installation if method == "PUT" else Retirement
            ).model_validate_json(body)
            auth = request.authority
            if request.cluster_id != self.cluster or auth.connector != connector:
                raise ValueError()
            auth.check(state.get("authority"))
            if auth.model_dump() != state.get("authority"):
                state = {"authority": auth.model_dump(), "installed": installed}
            if method == "PUT":
                check_name(connector, name)
                if auth.kind != "reconcile" or state.get("current", name) != name:
                    raise RuntimeBlocked("credential_revision_conflict")
                files = request.decode()
                signature = digest(files)
                if name in installed and installed[name]["digest"] != signature:
                    raise RuntimeBlocked("credential_revision_conflict")
                state["current"] = name
                existing = name in installed
                if not existing or installed[name]["authority"] != state["authority"]:
                    installed[name] = {
                        "digest": signature,
                        "keys": sorted(files),
                        "authority": state["authority"],
                    }
                entry = installed[name]
                commit()
                self.store.install(name, files, repair=existing)
                entry.setdefault("receipt", uuid4().hex)
                commit()
                return {
                    "state": "installed",
                    "receipt": entry["receipt"],
                    "revision": name,
                    "authority": state["authority"],
                }

            keep = request.keep
            if (auth.kind == "stop") != (keep is None) or keep != state.get("current"):
                raise RuntimeBlocked("credential_revision_conflict")
            if keep is not None:
                check_name(connector, keep)
                if (
                    not installed.get(keep, {}).get("receipt")
                    or digest(self.store.inspect(keep) or {})
                    != installed[keep]["digest"]
                ):
                    raise RuntimeBlocked("credential_store")
            revisions = set(request.revisions)
            for version in revisions:
                check_name(connector, version)
            if "retired" in state:
                if revisions and sorted(revisions) != state["retired"]:
                    raise RuntimeBlocked("credential_revision_conflict")
            else:
                if revisions != set(installed) - {keep}:
                    raise RuntimeBlocked("credential_revision_conflict")
                commit()
                for version in revisions:
                    self.store.remove(version)
                    del installed[version]
                state.update(retired=sorted(revisions), retirement=uuid4().hex)
                commit()
            return {
                "state": "retired",
                "receipt": state["retirement"],
                "authority": state["authority"],
                "keep": keep,
            }


def create_app(receiver):
    async def route(request):
        try:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY:
                    return JSONResponse({}, status_code=413)
                body.extend(chunk)
            result = await run_in_threadpool(
                receiver.handle,
                "GET" if request.method == "HEAD" else request.method,
                request.path_params.get("connector"),
                request.path_params.get("revision"),
                bytes(body),
            )
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except RuntimeBlocked as exc:
            return JSONResponse(
                {},
                status_code=409
                if exc.args[0] == "credential_revision_conflict"
                else 503,
            )
        except ValueError:
            return JSONResponse({}, status_code=400)
        except Exception:
            return JSONResponse({}, status_code=503)

    return Starlette(
        routes=[
            Route(PREFIX + "/health", route),
            Route(PREFIX + "/{connector}", route),
            Route(PREFIX + "/{connector}/retire", route, methods=["POST"]),
            Route(PREFIX + "/{connector}/{revision}", route, methods=["GET", "PUT"]),
        ]
    )


def main():
    import fcntl
    import uvicorn

    os.umask(0o077)
    store = CredentialStore(
        credential_volume(), int(os.environ.get("REFRAQ_CONNECT_GID", "19042"))
    )
    store.prepare()
    workers = []
    for origin in os.environ["REFRAQ_CONNECT_WORKERS"].split(","):
        url = urlsplit(origin.strip())
        if (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.username is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            raise ValueError("Invalid worker origin")
        tls = ssl.create_default_context(cafile=os.getenv("REFRAQ_WORKER_CA"))
        if os.getenv("REFRAQ_WORKER_CERT"):
            tls.load_cert_chain(
                os.environ["REFRAQ_WORKER_CERT"], os.environ["REFRAQ_WORKER_KEY"]
            )
        workers.append(
            httpx.Client(
                base_url=origin.strip(), verify=tls, timeout=2, trust_env=False
            )
        )
    cluster = os.environ["REFRAQ_KAFKA_CLUSTER_ID"].strip()
    if not cluster:
        raise ValueError("Missing cluster identity")
    with (store.volume / ".writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        uvicorn.run(
            create_app(Receiver(store, workers, cluster)),
            uds="/run/refraq-receiver/receiver.sock",
            access_log=False,
            proxy_headers=False,
            limit_concurrency=16,
        )


if __name__ == "__main__":
    main()
