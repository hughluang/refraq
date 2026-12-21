"""Write-only, endpoint-bound Mirror connection material."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.mirrors.errors import reject
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")]
Pem = Annotated[SecretStr, Field(min_length=1, max_length=65536)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=4096)]
Role = Literal[
    "api_kafka", "api_connect", "kafka", "connect", "gateway", "receipt", "notification", "history", "source"
]
CaRole = Literal["kafka", "connect", "history"]
CaId = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Observer = Literal["gateway", "receipt", "notification"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)


def _certificate(pem):
    certificates = x509.load_pem_x509_certificates(pem.encode())
    now = datetime.now(timezone.utc)
    if not certificates or any(not c.not_valid_before_utc <= now < c.not_valid_after_utc for c in certificates):
        raise ValueError("Certificate outside validity period")
    return certificates[0]


class Identity(Strict):
    ca_id: CaId | None = None
    ca: Pem | None = None
    cert: Pem | None = None
    key: Pem | None = None
    key_password: Password | None = None
    mechanism: Literal["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"] | None = None
    username: Password | None = None
    password: Password | None = None

    @model_validator(mode="after")
    def check(self):
        if not any((self.ca_id, self.ca, self.cert, self.mechanism)):
            raise ValueError("Empty identity")
        if len({bool(self.username), bool(self.password), bool(self.mechanism)}) != 1:
            raise ValueError("Incomplete SASL identity")
        if bool(self.cert) != bool(self.key) or (self.key_password and not self.key):
            raise ValueError("Incomplete client identity")
        try:
            if self.ca:
                _certificate(self.ca.get_secret_value())
            if self.cert:
                cert = _certificate(self.cert.get_secret_value())
                key = serialization.load_pem_private_key(
                    self.key.get_secret_value().encode(),
                    self.key_password.get_secret_value().encode() if self.key_password else None,
                )
                if key.public_key() != cert.public_key():
                    raise ValueError()
        except Exception:
            raise ValueError("Invalid certificate or private key") from None
        return self


class SourcePatch(Strict):
    revision: int = Field(ge=0)
    transport: CaptureTransport | None = None
    endpoints: dict[Observer, str | None] = Field(default_factory=dict)
    ca_updates: dict[CaRole, CaId] = Field(default_factory=dict)
    identities: dict[Role, Identity | None] = Field(default_factory=dict)
    instances: list[Name] | None = Field(default=None, max_length=100)
    signal_table: str | None = Field(default=None, max_length=256, pattern=r"^[a-zA-Z0-9_.$#]+$")

    @model_validator(mode="after")
    def validate_services(self):
        for role, origin in self.endpoints.items():
            if origin:
                self.endpoints[role] = CaptureTransport.origin(origin)
            elif origin is not None:
                raise ValueError("HTTPS origin required")
        if self.ca_updates.keys() & self.identities.keys():
            raise ValueError("Choose either CA rotation or full identity replacement")
        for role, identity in self.identities.items():
            if identity and role in ("kafka", "connect", "history"):
                if not identity.ca_id or "ca" in identity.model_fields_set:
                    raise ValueError("Choose a site CA")
                if role == "connect" and not identity.cert:
                    raise ValueError("Connect requires a client certificate and key")
            elif identity and identity.ca_id:
                raise ValueError("Site CA unsupported for this role")
            if identity and identity.mechanism and role not in ("kafka", "api_kafka"):
                raise ValueError("SASL only applies to Kafka")
            if identity and role == "source" and identity.cert:
                raise ValueError("Source uses a capture login and CA")
        return self


class Trust(Strict):
    issuer: str = Field(min_length=1, max_length=512)
    audience: str = Field(min_length=1, max_length=512)
    kid: Name
    public_key: Pem

    @field_validator("public_key")
    @classmethod
    def ed25519(cls, value):
        try:
            key = serialization.load_pem_public_key(value.get_secret_value().encode())
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError()
        except Exception:
            raise ValueError("An Ed25519 verification key is required") from None
        return value


class Target(Strict):
    host: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,253}$")
    port: int = Field(gt=0, le=65535)
    database: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,128}$")
    gateway_password: Password
    applier_password: Password
    ca: Pem
    timeout_ms: int = Field(gt=0, le=30000)
    connect_timeout_seconds: int = Field(gt=0, le=30)

    @field_validator("ca")
    @classmethod
    def valid_ca(cls, value):
        _certificate(value.get_secret_value())
        return value


class SitePatch(Strict):
    revision: int = Field(ge=0)
    target: Target | None = None
    trust: dict[Observer, Trust | None] = Field(default_factory=dict)


def private_values(value):
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, dict):
        return {k: private_values(v) for k, v in value.items() if v is not None}
    return value


def merge_setup(old, patch, *, locked=False, preview=False):
    data = dict(old)
    if isinstance(patch, SitePatch):
        if "target" in patch.model_fields_set:
            target = private_values(patch.target.model_dump()) if patch.target else {}
            if old.get("target") and any(target.get(k) != old["target"][k] for k in ("host", "port", "database")):
                reject("SOURCE_CAPTURE_SCOPE_LOCKED")
            data["target"] = target
        trust = data["trust"] = dict(old.get("trust", {}))
        for role, spec in patch.trust.items():
            if spec:
                trust[role] = private_values(spec.model_dump())
            else:
                trust.pop(role, None)
        keys = [
            serialization.load_pem_public_key(t["public_key"].encode()).public_bytes_raw() for t in trust.values()
        ]
        if len(set(keys)) != len(keys):
            reject("MIRROR_TRUST_CONFLICT", 422)
        return data

    transport = old.get("transport", {})
    if "transport" in patch.model_fields_set:
        data["transport"] = patch.transport.model_dump() if patch.transport else {}
    current = data.get("transport", {})
    if locked and transport and current != transport:
        reject("SOURCE_CAPTURE_SCOPE_LOCKED")
    for field in ("instances", "signal_table"):
        if field in patch.model_fields_set:
            data[field] = getattr(patch, field)
    endpoints = data["endpoints"] = dict(old.get("endpoints", {}))
    identities = data["identities"] = dict(old.get("identities", {}))
    changed = set()
    if transport.get("bootstrap_servers") != current.get("bootstrap_servers"):
        changed.update(("kafka", "api_kafka", "history"))
    if transport.get("connect_origin") != current.get("connect_origin"):
        changed.update(("connect", "api_connect"))
    for role, origin in patch.endpoints.items():
        if endpoints.get(role) != origin:
            changed.add(role)
        if origin:
            endpoints[role] = origin
        else:
            endpoints.pop(role, None)
    if locked and changed & old.get("endpoints", {}).keys():
        reject("SOURCE_CAPTURE_SCOPE_LOCKED")
    affected = changed & identities.keys()
    if preview:
        affected &= {"api_kafka", "api_connect"}
    if affected - patch.identities.keys():
        reject("MIRROR_REPLACE_IDENTITY", 422)
    for role, ca_id in patch.ca_updates.items():
        if role not in identities or role in changed:
            reject("MIRROR_REPLACE_IDENTITY", 422)
        identities[role] = dict(identities[role], ca_id=ca_id)
    for role, identity in patch.identities.items():
        if identity is None:
            identities.pop(role, None)
        else:
            if (
                role in ("gateway", "receipt", "notification")
                and not endpoints.get(role)
                or role not in ("gateway", "receipt", "notification", "source")
                and not current
            ):
                reject("MIRROR_ENDPOINT_REQUIRED", 422)
            identities[role] = private_values(identity.model_dump())
    return data


def project(data, selections=None):
    result = {k: data[k] for k in ("transport", "instances", "endpoints", "signal_table") if k in data}
    if data.get("target"):
        result["target"] = {
            k: data["target"][k] for k in ("host", "port", "database", "timeout_ms", "connect_timeout_seconds")
        }
    if "trust" in data:
        result["trust"] = {
            role: {k: spec[k] for k in ("issuer", "audience", "kid")} for role, spec in data["trust"].items()
        }
    result["identities"] = {}
    for role, spec in data.get("identities", {}).items():
        info = {"ca": bool(spec.get("ca")), "client": bool(spec.get("cert")), "mechanism": spec.get("mechanism")}
        if selections and role in selections:
            info.update(ca=True, authority=selections[role])
        if spec.get("cert") or spec.get("ca"):
            cert = x509.load_pem_x509_certificate((spec.get("cert") or spec["ca"]).encode())
            info.update(
                fingerprint=cert.fingerprint(hashes.SHA256()).hex(),
                expires_at=cert.not_valid_after_utc.isoformat(),
            )
        result["identities"][role] = info
    return result
