"""Read-only Kafka and Connect checks from the API network, independent of capture admission."""

from concurrent.futures import ThreadPoolExecutor, wait
import json
import logging
import re
import ssl
import tempfile
from time import monotonic
from typing import Literal

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient
import httpx
from pydantic import BaseModel, Field

from backend.core.time import Instant, utc_now
from backend.metadata.capture.engines import CONNECTOR_VERSION, _REGISTRY
from backend.metadata.capture.runtime_adapters import MAX_TRANSPORT_RESPONSE_BYTES
from backend.metadata.capture.material import kafka_settings, tls_context
from backend.metadata.capture.transport_config import CaptureTransport

Service = Literal["reachable", "unavailable", "denied", "timeout", "invalid", "profileError"]
CHECK_TIMEOUT = 10


class RequestEvidence(BaseModel):
    status: int | None = None
    issue: Literal["timeout", "tls", "unavailable", "profileError", "encoding", "tooLarge",
                   "invalidJson", "invalid", "skipped", "deadline"] | None = "skipped"


class VerificationSettings(BaseModel):
    verify_certificate: bool | None = None
    verify_hostname: bool | None = None


class KafkaEvidence(VerificationSettings):
    brokers: int | None = None
    matches: int | None = None
    cluster_id_present: bool = False
    topic_access: Literal["allowed", "denied", "unknown"] | None = None
    group_access: Literal["allowed", "denied", "unknown"] | None = None
    issue: Literal["timeout", "tls", "unavailable", "authentication", "authorization", "empty"] | None = None


class ConnectEvidence(VerificationSettings):
    valid_version: bool | None = None
    valid_cluster_field: bool | None = None
    root: RequestEvidence = Field(default_factory=RequestEvidence)
    plugins: RequestEvidence = Field(default_factory=RequestEvidence)
    status: RequestEvidence = Field(default_factory=RequestEvidence)
    config: RequestEvidence = Field(default_factory=RequestEvidence)
    offsets: RequestEvidence = Field(default_factory=RequestEvidence)
    version: str | None = None
    cluster_id_present: bool = False
    versions: list[str] = Field(default_factory=list)
    matched_plugins: int | None = None
    connector_state: str | None = None
    tasks: dict[str, int] | None = None


class TransportEvidence(BaseModel):
    bootstrap_servers: str
    connect_origin: str
    topic_prefix: str
    connector_name: str
    expected_class: str
    expected_version: str
    kafka: KafkaEvidence
    connect: ConnectEvidence


def _version(value):
    # Only expose bounded version tokens, never arbitrary response text.
    if isinstance(value, str) and re.fullmatch(r"[0-9][a-zA-Z0-9.+_-]{0,63}", value):
        return value
    return None


class TransportCheck(BaseModel):
    evidence: TransportEvidence | None = None
    checked_at: Instant
    kafka: Service
    connect: Service
    plugin: Literal["installed", "missingPlugin", "wrongVersion", "unknown"] = "unknown"
    connector: Literal[
        "running", "failed", "paused", "stopped", "noTasks", "notRunning", "notCreated", "notApplicable", "unknown"
    ] = "unknown"
    topic: Literal["prefixSeen", "prefixMissing", "notApplicable", "unknown"] = "unknown"
    cluster_mismatch: bool = False
    cluster: Literal["match", "mismatch", "unknown"] = "unknown"
    kafka_tls: Literal["verified", "unknown"] = "unknown"
    connect_tls: Literal["verified", "unknown"] = "unknown"

    @property
    def connected(self) -> bool:
        return self.kafka == self.connect == "reachable" and not self.cluster_mismatch


def _kafka_error(exc, evidence):
    code = exc.args[0].code() if exc.args and isinstance(exc.args[0], KafkaError) else None
    if code in (KafkaError._TIMED_OUT, KafkaError.REQUEST_TIMED_OUT):
        evidence.issue = "timeout"
        return {"kafka": "timeout"}
    if code in (KafkaError._AUTHENTICATION, KafkaError.SASL_AUTHENTICATION_FAILED,
                KafkaError.CLUSTER_AUTHORIZATION_FAILED, KafkaError.TOPIC_AUTHORIZATION_FAILED,
                KafkaError.GROUP_AUTHORIZATION_FAILED):
        evidence.issue = ("authentication" if code in (KafkaError._AUTHENTICATION,
                                                        KafkaError.SASL_AUTHENTICATION_FAILED)
                          else "authorization")
        return {"kafka": "denied"}
    evidence.issue = "tls" if code == KafkaError._SSL else "unavailable"
    return {"kafka": "unavailable"}


def _topic_access(admin, name, evidence):
    metadata = admin.list_topics(topic=name, timeout=5)
    info = metadata.topics.get(name)
    error = None if info is None else info.error
    if error is None:
        evidence.topic_access = "allowed"
        return None
    code = error.code()
    if code == KafkaError.UNKNOWN_TOPIC_OR_PART:
        evidence.topic_access = "allowed"
        return None
    if code in (KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError.CLUSTER_AUTHORIZATION_FAILED):
        evidence.topic_access = "denied"
        evidence.issue = "authorization"
        return {"kafka": "denied"}
    if code in (KafkaError._TIMED_OUT, KafkaError.REQUEST_TIMED_OUT):
        evidence.topic_access = "unknown"
        evidence.issue = "timeout"
        return {"kafka": "timeout"}
    evidence.topic_access = "unknown"
    evidence.issue = "unavailable"
    return {"kafka": "unavailable"}


def _group_access(admin, group, evidence):
    admin.describe_consumer_groups([group], request_timeout=5)[group].result(6)
    evidence.group_access = "allowed"


def _kafka(settings, profile, evidence, group=None):
    config = profile["kafka"]
    try:
        options = {
            **config, "allow.auto.create.topics": False, "enable.ssl.certificate.verification": True,
            "ssl.endpoint.identification.algorithm": "https", "socket.timeout.ms": 5000,
            "log_level": 0, "logger": logging.Logger("capture.check", level=logging.CRITICAL + 1),
        }
        evidence.verify_certificate = options["enable.ssl.certificate.verification"]
        evidence.verify_hostname = options["ssl.endpoint.identification.algorithm"] == "https"
        admin = AdminClient(options)
        # No topic argument: never request creation or expose the topic inventory.
        metadata = admin.list_topics(timeout=5)
        evidence.brokers = len(metadata.brokers)
        if not metadata.brokers:
            evidence.issue = "empty"
            return {"kafka": "unavailable"}
        prefix = settings.topic_prefix + "."
        evidence.matches = sum(1 for name, topic in metadata.topics.items()
                               if name.startswith(prefix) and not topic.error)
        evidence.cluster_id_present = bool(metadata.cluster_id)
        denied = _topic_access(admin, prefix + "probe", evidence)
        # Keep going after a topic denial so a missing group grant is reported in the same check.
        if denied and denied.get("kafka") != "denied":
            return denied
        if group:
            _group_access(admin, group, evidence)
        if denied:
            return denied
        return {"kafka": "reachable", "cluster_id": metadata.cluster_id}
    except KafkaException as exc:
        if group and evidence.group_access is None:
            evidence.group_access = "denied" if (
                exc.args and isinstance(exc.args[0], KafkaError)
                and exc.args[0].code() == KafkaError.GROUP_AUTHORIZATION_FAILED
            ) else "unknown"
        if evidence.topic_access == "denied":
            evidence.issue = "authorization"
            return {"kafka": "denied"}
        return _kafka_error(exc, evidence)


def _read(client, path, deadline, observation):
    try:
        if monotonic() >= deadline:
            observation.issue = "deadline"
            return None
        observation.issue = None
        with client.stream("GET", path, headers={"Accept-Encoding": "identity"}) as response:
            observation.status = response.status_code
            if response.status_code != 200:
                return None
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                observation.issue = "encoding"
                return None
            body = bytearray()
            for chunk in response.iter_bytes():
                if monotonic() >= deadline:
                    observation.issue = "timeout"
                    return None
                if len(body) + len(chunk) > MAX_TRANSPORT_RESPONSE_BYTES:
                    observation.issue = "tooLarge"
                    return None
                body.extend(chunk)
            return json.loads(body)
    except httpx.TimeoutException:
        observation.issue = "timeout"
    except (ValueError, RecursionError):
        observation.issue = "invalidJson"
    except httpx.HTTPError as exc:
        observation.issue = "unavailable"
        if isinstance(exc.__cause__, ssl.SSLError) or isinstance(
            getattr(exc.__cause__, "__cause__", None), ssl.SSLError
        ):
            observation.issue = "tls"
    return None


def _safe_state(item):
    state = item["state"]
    return state if state in {"RUNNING", "FAILED", "PAUSED", "STOPPED", "UNASSIGNED", "RESTARTING"} else "OTHER"


def _connector_state(value, name, evidence):
    if not isinstance(value, dict) or value.get("name") != name:
        return "unknown"
    tasks = value.get("tasks")
    if not isinstance(tasks, list):
        return "unknown"
    items = [value.get("connector"), *tasks]
    if any(not isinstance(item, dict) or not isinstance(item.get("state"), str) for item in items):
        return "unknown"
    evidence.connector_state = _safe_state(items[0])
    evidence.tasks = {}
    for item in tasks:
        state = _safe_state(item)
        evidence.tasks[state] = evidence.tasks.get(state, 0) + 1
    states = {item["state"] for item in items}
    for state in ("FAILED", "PAUSED", "STOPPED"):
        if state in states:
            return state.lower()
    if not tasks:
        return "noTasks"
    return "running" if states == {"RUNNING"} else "notRunning"


def _connect(settings, profile, expected, evidence, installed=None):
    deadline = monotonic() + CHECK_TIMEOUT
    try:
        context = tls_context(profile["connect_tls"])
        evidence.verify_certificate = context.verify_mode == ssl.CERT_REQUIRED
        evidence.verify_hostname = context.check_hostname
    except Exception:
        evidence.root.issue = "profileError"
        return {"connect": "profileError"}
    with httpx.Client(base_url=settings.connect_origin, verify=context, timeout=3,
                      follow_redirects=False, trust_env=False) as client:
        info = _read(client, "/", deadline, evidence.root)
        code = evidence.root.status
        if evidence.root.issue in ("timeout", "deadline"):
            return {"connect": "timeout"}
        if evidence.root.issue == "unavailable":
            return {"connect": "unavailable"}
        if code == 200 and not evidence.root.issue:
            fields = info if isinstance(info, dict) else {}
            evidence.version = _version(fields.get("version"))
            evidence.valid_version = isinstance(fields.get("version"), str) and bool(fields["version"])
            evidence.valid_cluster_field = ("kafka_cluster_id" in fields
                                            and isinstance(fields["kafka_cluster_id"], (str, type(None))))
        result = {"connect": "invalid", "connect_tls": "verified" if code and code != 408 else "unknown"}
        if code in (401, 403):
            result["connect"] = "denied"
        elif code == 408:
            return {"connect": "timeout"}
        elif not code:
            return {"connect": "unavailable"}
        elif code >= 500:
            result["connect"] = "unavailable"
        elif evidence.valid_version and evidence.valid_cluster_field:
            result.update(connect="reachable", connect_cluster_id=info["kafka_cluster_id"])
            evidence.cluster_id_present = bool(info["kafka_cluster_id"])
        elif code == 200 and not evidence.root.issue:
            evidence.root.issue = "invalid"
        plugins = _read(client, "/connector-plugins", deadline, evidence.plugins)
        if isinstance(plugins, list) and all(
            isinstance(item, dict) and isinstance(item.get("class"), str) for item in plugins
        ):
            if installed is not None:
                for code, engine in _REGISTRY.items():
                    installed[code] = any(p["class"] == engine.profile.connector_class and p.get("version") == CONNECTOR_VERSION for p in plugins)
            versions = [item.get("version") for item in plugins if item["class"] == expected]
            evidence.matched_plugins = len(versions)
            evidence.versions = sorted({v for v in versions if _version(v)},
                                       key=lambda v: (v != CONNECTOR_VERSION, v))[:8]
            if not versions:
                result["plugin"] = "missingPlugin"
            elif CONNECTOR_VERSION in versions:
                result["plugin"] = "installed"
            elif all(isinstance(v, str) and v for v in versions):
                result["plugin"] = "wrongVersion"
        if evidence.plugins.status == 200 and not evidence.plugins.issue and "plugin" not in result:
            evidence.plugins.issue = "invalid"
        status = _read(client, f"/connectors/{settings.connector_name}/status", deadline, evidence.status)
        result["connector"] = ("notApplicable" if evidence.status.status == 404
                               else _connector_state(status, settings.connector_name, evidence))
        if evidence.status.status == 200 and not evidence.status.issue and result["connector"] == "unknown":
            evidence.status.issue = "invalid"
        _read(client, f"/connectors/{settings.connector_name}/config", deadline, evidence.config)
        _read(client, f"/connectors/{settings.connector_name}/offsets", deadline, evidence.offsets)
        if result.get("connect") == "reachable":
            observations = (evidence.status, evidence.config, evidence.offsets)
            if any(item.status in (401, 403) for item in observations):
                result["connect"] = "denied"
            elif any(item.issue in ("timeout", "deadline") for item in observations):
                result["connect"] = "timeout"
            elif not all(item.status in (200, 404) and not item.issue for item in observations):
                result["connect"] = "unavailable"
        return result


def check_transport(engine: str, settings: CaptureTransport, *, identities=None,
                    runtime=False, cluster_ids=None, plugins=None, group=None) -> TransportCheck:
    expected = _REGISTRY[engine].profile.connector_class
    evidence = TransportEvidence(bootstrap_servers=settings.bootstrap_servers, connect_origin=settings.connect_origin,
                                 topic_prefix=settings.topic_prefix, connector_name=settings.connector_name,
                                 expected_class=expected, expected_version=CONNECTOR_VERSION,
                                 kafka=KafkaEvidence(), connect=ConnectEvidence())
    identities = identities or {}
    prefix = "" if runtime else "api_"
    with tempfile.TemporaryDirectory() as directory:
        profile = {"kafka": kafka_settings(directory, settings.bootstrap_servers, identities.get(prefix + "kafka", {})),
                   "connect_tls": identities.get(prefix + "connect", {})}
        # Keep the admission reservation and files until both drivers have closed.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                pool.submit(_kafka, settings, profile, evidence.kafka, group): "kafka",
                pool.submit(_connect, settings, profile, expected, evidence.connect, plugins): "connect",
            }
            completed, _ = wait(futures, timeout=CHECK_TIMEOUT)
            result = {}
            for future, service in futures.items():
                if future not in completed or future.exception():
                    issue = "timeout" if future not in completed else "unavailable"
                    result[service] = issue
                    if service == "kafka":
                        evidence.kafka = KafkaEvidence(issue=issue)
                    else:
                        evidence.connect = ConnectEvidence(root=RequestEvidence(issue=issue))
                else:
                    result.update(future.result())
    broker_id = result.pop("cluster_id", None)
    connect_id = result.pop("connect_cluster_id", None)
    if cluster_ids is not None:
        cluster_ids.update(kafka=broker_id, connect=connect_id)
    if result.get("kafka") == "reachable":
        result["kafka_tls"] = "verified"
        if evidence.kafka.matches:
            result["topic"] = "prefixSeen"
        elif result.get("connector") not in (None, "unknown", "notApplicable"):
            result["topic"] = "prefixMissing"
        else:
            result["topic"] = "notApplicable"
    mismatch = bool(broker_id and connect_id and broker_id != connect_id)
    return TransportCheck(evidence=evidence, checked_at=utc_now(), cluster_mismatch=mismatch,
                          cluster=("mismatch" if mismatch else "match") if broker_id and connect_id else "unknown",
                          **result)


def check_history_brokers(settings, identity, expected_cluster):
    """Use the history identity against the runtime's brokers without writing a topic."""
    with tempfile.TemporaryDirectory() as directory:
        config = kafka_settings(directory, settings.bootstrap_servers, identity)
        result = _kafka(settings, {"kafka": config}, KafkaEvidence())
    if result.get("kafka") == "timeout" or not expected_cluster:
        return "unknown"
    return "pass" if result.get("cluster_id") == expected_cluster else "fail"
