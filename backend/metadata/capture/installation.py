"""Build an installation from locally bound connections and signed, per-table evidence."""

import json
from contextlib import ExitStack
from hashlib import sha256
from secrets import token_hex
from uuid import uuid4

from backend.metadata.capture.authority import SignedAuthority
from backend.metadata.capture.control import (
    _replacement_context,
    allocate_owner,
    replace_owner,
    source_control_transaction,
)
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.material import (
    client_files,
    install,
    kafka_settings,
    target_policy,
)
from backend.metadata.capture.runtime_adapters import (
    MANDATORY_READINESS_CHECKS,
    PrivateHTTP,
)
from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_read
from backend.metadata.capture.scope import AUTHORITY_KEYS
from backend.metadata.capture.store import load_binding, load_operation
from backend.metadata.mirrors.service import read_published_scope
from backend.metadata.sources.access import decrypt_access_blob
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12


def trust(spec):
    return SignedAuthority(
        keys={spec["kid"]: serialization.load_pem_public_key(spec["public_key"].encode())},
        issuer=spec["issuer"],
        audience=spec["audience"],
    )


def signed_call(client, verifier, path, purpose, authority, scope):
    request = dict(authority=authority, scope=scope, operation_id=uuid4().hex)
    response = client.request("POST", "/v1/capture/" + path, request)
    return verifier.verify(response["signature"], purpose=purpose, **request)


def private_service(directory, role, origin, identity):
    if not all(identity.get(field) for field in ("ca", "cert", "key")):
        raise RuntimeBlocked("credential_unavailable")
    return dict(
        origin=origin, **client_files(directory, role, identity), timeout_seconds=5, max_response_bytes=1048576
    )


def verify_services(directory, data, site, request, authority, report):
    services = {}
    with ExitStack() as stack:
        for role in ("gateway", "receipt", "notification"):
            try:
                services[role] = private_service(
                    directory, role, data["endpoints"][role], data["identities"][role]
                )
                client = PrivateHTTP(**services[role])
                stack.callback(client.close)
                claims = signed_call(
                    client,
                    trust(site["trust"][role]),
                    "checks",
                    "observation:check",
                    authority,
                    dict(request, role=role),
                )
                if claims.get("verified") is not True:
                    raise RuntimeBlocked("capture_evidence_rejected")
                report[role] = "verified"
            except Exception:
                report[role] = "blocked"
    if any(report[k] != "verified" for k in ("gateway", "receipt", "notification")):
        raise RuntimeBlocked("capture_evidence_rejected")
    return services


def _java_store(directory, role, identity):
    """Generate Java PKCS12 material and protected FileConfigProvider references."""
    password_path = directory / (role + ".properties")
    if not password_path.exists():
        install(directory, password_path.name, "password=" + token_hex(24))
    password = protected_read(password_path).split(b"=", 1)[1]
    encryption = serialization.BestAvailableEncryption(password)
    ref = "${file:" + str(password_path) + ":password}"
    store = directory / (role + ".p12")
    if not store.exists():
        certs = x509.load_pem_x509_certificates(identity["ca"].encode())
        payload = pkcs12.serialize_java_truststore(
            [pkcs12.PKCS12Certificate(cert, str(i).encode()) for i, cert in enumerate(certs)], encryption
        )
        install(directory, store.name, payload)
    return str(store), ref, encryption


def engine_material(engine, directory, data):
    identities = data["identities"]
    source = identities["source"]
    ca = install(directory, "source.ca", source["ca"])
    if engine.code == "postgresql":
        return {"sslmode": "verify-full", "sslrootcert": ca}, {}
    store, password, _ = _java_store(directory, "source", source)
    identity = identities["history"]
    location, ref, encryption = _java_store(directory, "history", identity)
    security = {
        "security.protocol": "SSL",
        "ssl.endpoint.identification.algorithm": "https",
        "ssl.truststore.location": location,
        "ssl.truststore.password": ref,
    }
    if identity.get("key"):
        path = directory / "identity.p12"
        if not path.exists():
            key = serialization.load_pem_private_key(
                identity["key"].encode(),
                identity["key_password"].encode() if identity.get("key_password") else None,
            )
            chain = x509.load_pem_x509_certificates(identity["cert"].encode())
            install(
                directory,
                path.name,
                pkcs12.serialize_key_and_certificates(b"history", key, chain[0], chain[1:], encryption),
            )
        security.update(
            {"ssl.keystore.location": str(path), "ssl.keystore.password": ref, "ssl.key.password": ref}
        )
    return (
        dict(ca_file=ca, truststore=store, truststore_password=password),
        {"history": dict(bootstrap_servers=data["transport"]["bootstrap_servers"], security=security)},
    )


def installation(source, state, data, site, request, services, directory, provider):
    """No gateway-supplied credentials, file names, broker addresses or connector properties."""
    engine = _REGISTRY[source.engine]
    transport = data["transport"]
    tls, history = engine_material(engine, provider, data)
    authority = {key: state[key] for key in AUTHORITY_KEYS}
    client = PrivateHTTP(**services["gateway"])
    try:
        verified = signed_call(
            client,
            trust(site["trust"]["gateway"]),
            "installations",
            "observation:installation",
            authority,
            dict(request, **history),
        )
    finally:
        client.close()
    profile = verified["profile"]
    tables = verified["tables"]
    qualified = {r["qualified_table"] for r in request["tables"] if r["included"]}
    if (
        profile["source_id"] != source.id
        or profile["connector_name"] != transport["connector_name"]
        or profile["topic_prefix"] != transport["topic_prefix"]
        or set(profile["tables"]) != qualified
        or profile.get("history") != history.get("history")
        or profile["snapshot"]["signal_table"] != data["signal_table"]
        or not request["cluster_id"]
        or verified["cluster_id"] != request["cluster_id"]
        or not tables
        or any(t["partition_identity"]["runtime_cluster_id"] != request["cluster_id"] for t in tables)
    ):
        raise RuntimeBlocked("configured_scope_mismatch")
    candidate = engine.profile(scope=profile, tls=tls)
    if not candidate._access_matches(decrypt_access_blob(source.access_ciphertext)):
        raise RuntimeBlocked("configured_scope_mismatch")
    target = target_policy(directory, site["target"])
    target_url = install(directory, "applier.url", target.applier_url.get_secret_value())
    kafka = kafka_settings(directory, transport["bootstrap_servers"], data["identities"]["kafka"])
    delivery = dict(
        tables=tables,
        limits=verified["limits"],
        max_age_seconds=verified["max_age_seconds"],
        target=dict(url_file=target_url, timeout_seconds=(target.timeout_ms + 999) // 1000),
        group_id="refraq-" + source.id,
        kafka=kafka,
    )
    delivery_path = install(directory, "delivery.json", json.dumps(delivery, sort_keys=True))
    connect = private_service(directory, "connect", transport["connect_origin"], data["identities"]["connect"])

    def pins(role):
        spec = site["trust"][role]
        path = install(directory, role + ".pub", spec["public_key"])
        return dict(public_key_files={spec["kid"]: path}, issuer=spec["issuer"], audience=spec["audience"])

    observers = {role: dict(tls=services[role], signing_trust=pins(role)) for role in ("receipt", "notification")}
    return dict(
        source_id=source.id,
        connector_name=transport["connector_name"],
        connect_tls=connect,
        signals_tls=services["gateway"],
        signing_trust=pins("gateway"),
        credential_files=dict(directory=str(provider.parent), provider_directory=str(provider.parent)),
        readiness_policy=dict(
            runtime_instance_id=request["instance"],
            required_checks=sorted(MANDATORY_READINESS_CHECKS),
            max_age_seconds=verified["max_age_seconds"],
        ),
        snapshot_observers=dict(**observers, max_age_seconds=verified["max_age_seconds"]),
        delivery_settings_file=delivery_path,
        retained_position_resume=True,
        **{engine.profile_key: dict(scope=profile, tls=tls)},
    )


def ensure_owner(sid, runtime):
    signals = runtime.signals
    with source_control_transaction(sid) as (session, source):
        state = load_binding(session, sid)
        pending = state.get("pending_allocation")
        if (
            not pending
            and state["runtime_instance_id"] == signals.runtime_instance_id
            and state.get("allocation", {}).get("scope", {}).get("profile") == signals.scope
        ):
            return
        previous = {key: state[key] for key in AUTHORITY_KEYS}
        scope = (
            pending["scope"]
            if pending
            else dict(profile=signals.scope, published_scope=read_published_scope(session, sid))
        )
    authority = dict(
        previous,
        owner_epoch=previous["owner_epoch"] + 1,
        control_revision=previous["control_revision"] + 1,
        runtime_instance_id=signals.runtime_instance_id,
    )
    payload = dict(previous_authority=previous, authority=authority, scope=scope)
    operation = "assign_" + sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:48]
    response = signals.http.request(
        "POST", "/v1/capture/assignment-authorizations", dict(payload, operation_id=operation)
    )
    allocate_owner(source_id=sid, operation_id=operation, signed_proof=response["signature"], signals=signals)


def recover_owner(sid, runtime, operation):
    """Replay the exact signed authorization until the reserved replacement is observed."""
    signals = runtime.signals
    with source_control_transaction(sid) as (session, source):
        state = load_binding(session, sid)
        existing = load_operation(session, operation)
        if existing:
            command = existing["command"]
            if command["kind"] != "replace_owner" or command["source_id"] != sid:
                raise RuntimeBlocked("replacement_owner_blocked")
            if existing["evidence"] is not None:
                return
            previous = command["replacement"]["previous_authority"]
            scope = command["replacement"]["scope"]
        else:
            previous, scope = _replacement_context(session, source, state, operation, signals.scope)
    authority = dict(
        previous,
        owner_epoch=previous["owner_epoch"] + 1,
        capture_generation=previous["capture_generation"] + 1,
        control_revision=previous["control_revision"] + 1,
        runtime_instance_id=signals.runtime_instance_id,
    )
    response = signals.http.request(
        "POST",
        "/v1/capture/replacement-authorizations",
        dict(previous_authority=previous, authority=authority, scope=scope, operation_id=operation),
    )
    with runtime.journal.source_lock(sid):
        replace_owner(
            source_id=sid,
            operation_id=operation,
            signed_proof=response["signature"],
            signals=signals,
            before_observation=runtime.delivery.retire,
        )
