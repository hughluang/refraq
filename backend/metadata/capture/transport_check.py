"""Read-only Kafka and Connect checks from the API network, independent of capture admission."""

from concurrent.futures import ThreadPoolExecutor, wait
import json
import logging
from time import monotonic
from typing import Literal

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient
import httpx
from pydantic import BaseModel

from backend.core.config import get_settings
from backend.core.time import Instant, utc_now
from backend.metadata.capture.delivery import CLIENT_KEYS
from backend.metadata.capture.engines import CONNECTOR_VERSION, _REGISTRY
from backend.metadata.capture.runtime_adapters import MAX_TRANSPORT_RESPONSE_BYTES, private_tls_context
from backend.metadata.capture.runtime_store import protected_json
from backend.metadata.capture.transport_config import CaptureTransport

Service = Literal["reachable", "unavailable", "denied", "timeout", "invalid", "profileMismatch", "profileError"]
CHECK_TIMEOUT = 10


class TransportCheck(BaseModel):
    checked_at: Instant
    kafka: Service
    connect: Service
    plugin: Literal["installed", "missingPlugin", "wrongVersion", "unknown"] = "unknown"
    connector: Literal["running", "failed", "paused", "stopped", "noTasks", "notRunning", "notCreated", "unknown"] = "unknown"
    topic: Literal["prefixSeen", "prefixMissing", "unknown"] = "unknown"
    cluster_mismatch: bool = False

    @property
    def connected(self) -> bool:
        return self.kafka == self.connect == "reachable" and not self.cluster_mismatch


def _kafka(settings, profile):
    config = {"bootstrap.servers": settings.bootstrap_servers, "security.protocol": "SSL"}
    if profile is not None:
        config = profile.get("kafka", {})
        if (not isinstance(config, dict) or set(config) - CLIENT_KEYS
                or not all(isinstance(value, str) and value for value in config.values())
                or config.get("security.protocol") not in {"SSL", "SASL_SSL"}):
            return {"kafka": "profileError"}
        if config.get("bootstrap.servers") != settings.bootstrap_servers:
            return {"kafka": "profileMismatch"}
    try:
        admin = AdminClient({
            **config, "allow.auto.create.topics": False, "enable.ssl.certificate.verification": True,
            "ssl.endpoint.identification.algorithm": "https", "socket.timeout.ms": 5000,
            "log_level": 0, "logger": logging.Logger("capture.check", level=logging.CRITICAL + 1),
        })
        # No topic argument: never request creation or expose the topic inventory.
        metadata = admin.list_topics(timeout=5)
        if not metadata.brokers:
            return {"kafka": "unavailable"}
        prefix = settings.topic_prefix + "."
        found = any(name.startswith(prefix) and not topic.error for name, topic in metadata.topics.items())
        return {"kafka": "reachable", "topic": "prefixSeen" if found else "prefixMissing",
                "cluster_id": metadata.cluster_id}
    except KafkaException as exc:
        code = exc.args[0].code() if exc.args and isinstance(exc.args[0], KafkaError) else None
        if code in (KafkaError._TIMED_OUT, KafkaError.REQUEST_TIMED_OUT):
            return {"kafka": "timeout"}
        if code in (KafkaError._AUTHENTICATION, KafkaError.SASL_AUTHENTICATION_FAILED,
                    KafkaError.CLUSTER_AUTHORIZATION_FAILED, KafkaError.TOPIC_AUTHORIZATION_FAILED):
            return {"kafka": "denied"}
        return {"kafka": "unavailable"}


def _read(client, path, deadline):
    try:
        if monotonic() >= deadline:
            return 408, None
        with client.stream("GET", path, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code != 200:
                return response.status_code, None
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                return 200, None
            body = bytearray()
            for chunk in response.iter_bytes():
                if monotonic() >= deadline:
                    return 408, None
                if len(body) + len(chunk) > MAX_TRANSPORT_RESPONSE_BYTES:
                    return 200, None
                body.extend(chunk)
            return 200, json.loads(body)
    except httpx.TimeoutException:
        return 408, None
    except (ValueError, RecursionError):
        return 200, None
    except httpx.HTTPError:
        return 0, None


def _connector_state(value, name):
    if not isinstance(value, dict) or value.get("name") != name:
        return "unknown"
    tasks = value.get("tasks")
    if not isinstance(tasks, list):
        return "unknown"
    items = [value.get("connector"), *tasks]
    if any(not isinstance(item, dict) or not isinstance(item.get("state"), str) for item in items):
        return "unknown"
    states = {item["state"] for item in items}
    for state in ("FAILED", "PAUSED", "STOPPED"):
        if state in states:
            return state.lower()
    if not tasks:
        return "noTasks"
    return "running" if states == {"RUNNING"} else "notRunning"


def _connect(settings, profile, engine):
    deadline = monotonic() + CHECK_TIMEOUT
    context = True
    if profile is not None:
        tls = profile.get("connect_tls")
        if not isinstance(tls, dict):
            return {"connect": "profileError"}
        if str(tls.get("origin", "")).rstrip("/") != settings.connect_origin:
            return {"connect": "profileMismatch"}
        try:
            context = private_tls_context(tls["ca_file"], tls["cert_file"], tls["key_file"])
        except Exception:
            return {"connect": "profileError"}
    with httpx.Client(base_url=settings.connect_origin, verify=context, timeout=3,
                      follow_redirects=False, trust_env=False) as client:
        code, info = _read(client, "/", deadline)
        if code in (401, 403):
            return {"connect": "denied"}
        if code == 408:
            return {"connect": "timeout"}
        if not code or code >= 500:
            return {"connect": "unavailable"}
        if (not isinstance(info, dict) or not isinstance(info.get("version"), str)
                or not info["version"] or "kafka_cluster_id" not in info
                or not isinstance(info["kafka_cluster_id"], (str, type(None)))):
            return {"connect": "invalid"}
        result = {"connect": "reachable", "connect_cluster_id": info["kafka_cluster_id"]}
        _, plugins = _read(client, "/connector-plugins", deadline)
        if isinstance(plugins, list) and engine in _REGISTRY and all(
            isinstance(item, dict) and isinstance(item.get("class"), str) for item in plugins
        ):
            expected = _REGISTRY[engine].profile.connector_class
            versions = [item.get("version") for item in plugins if item["class"] == expected]
            if not versions:
                result["plugin"] = "missingPlugin"
            elif CONNECTOR_VERSION in versions:
                result["plugin"] = "installed"
            elif all(isinstance(v, str) and v for v in versions):
                result["plugin"] = "wrongVersion"
        code, status = _read(client, f"/connectors/{settings.connector_name}/status", deadline)
        result["connector"] = "notCreated" if code == 404 else _connector_state(status, settings.connector_name)
        return result


def check_transport(source_id: str, engine: str, settings: CaptureTransport) -> TransportCheck:
    path = get_settings().capture_transport_check_file
    profile = None
    if path:
        try:
            profile = protected_json(path)[source_id]
            if not isinstance(profile, dict):
                raise ValueError
        except Exception:
            return TransportCheck(checked_at=utc_now(), kafka="profileError", connect="profileError")

    # Preserve the independent result when the other service is slow.
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        futures = {
            pool.submit(_kafka, settings, profile): "kafka",
            pool.submit(_connect, settings, profile, engine): "connect",
        }
        completed, _ = wait(futures, timeout=CHECK_TIMEOUT)
        result = {}
        for future, service in futures.items():
            if future not in completed:
                result[service] = "timeout"
            elif future.exception():
                result[service] = "unavailable"
            else:
                result.update(future.result())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    broker_id = result.pop("cluster_id", None)
    connect_id = result.pop("connect_cluster_id", None)
    mismatch = bool(broker_id and connect_id and broker_id != connect_id)
    return TransportCheck(checked_at=utc_now(), cluster_mismatch=mismatch, **result)
