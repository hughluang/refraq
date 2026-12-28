"""Write-only, endpoint-bound Mirror connection material."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.mirrors.errors import reject
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    model_validator,
)

Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")]
Pem = Annotated[SecretStr, Field(min_length=1, max_length=65536)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=4096)]
CaRole = Literal["kafka", "connect", "history"]
CaId = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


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
    identities: dict[Literal["source"], Identity | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def source_ca(self):
        spec = self.identities.get("source")
        if spec and spec.model_fields_set != {"ca"}:
            raise ValueError("Only a source CA is supported")
        return self


class CaSelection(Strict):
    ca_id: CaId | None = None
    ca: Pem | None = None

    @model_validator(mode="after")
    def validate_selection(self):
        if bool(self.ca_id) == bool(self.ca):
            raise ValueError("Choose a CA")
        if self.ca:
            _certificate(self.ca.get_secret_value())
        return self


class SitePatch(Strict):
    revision: int = Field(ge=0)
    configured: bool | None = None
    bootstrap_servers: str | None = Field(default=None,max_length=4096)
    connect_origin: str | None = Field(default=None,max_length=512)
    rotate_ca: dict[CaRole, CaSelection] = Field(default_factory=dict)
    identities: dict[CaRole, Identity | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_site(self):
        if self.rotate_ca.keys() & self.identities.keys():
            raise ValueError("Conflicting identity changes")
        if self.bootstrap_servers is not None:
            self.bootstrap_servers = CaptureTransport.brokers(self.bootstrap_servers.strip())
        if self.connect_origin is not None:
            self.connect_origin = CaptureTransport.origin(self.connect_origin.strip())
        for role, spec in self.identities.items():
            if not spec:
                continue
            if (spec.ca_id and spec.ca) or (role == "connect" and not spec.cert):
                raise ValueError("Invalid certificate configuration")
            if role != "kafka" and spec.mechanism:
                raise ValueError("SASL requires a broker identity")
        return self


def private_values(value):
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, dict):
        return {k: private_values(v) for k, v in value.items() if v is not None}
    return value


def merge_setup(old, patch):
    data = dict(old)
    identities = data["identities"] = dict(old.get("identities", {}))
    if isinstance(patch, SitePatch):
        for key, roles in (("bootstrap_servers", ("kafka", "history")), ("connect_origin", ("connect",))):
            if key not in patch.model_fields_set or data.get(key) == getattr(patch, key):
                continue
            if old.get("configured") or old.get("bound"):
                reject("SOURCE_CAPTURE_SCOPE_LOCKED")
            if data.get(key) and any(role in identities and role not in patch.identities for role in roles):
                reject("MIRROR_REPLACE_IDENTITY", 422)
            data[key] = getattr(patch, key)
        for role, selection in patch.rotate_ca.items():
            if role not in identities:
                reject("REQUEST_INVALID", 422)
            prior = {k: v for k, v in identities[role].items() if k not in ("ca_id", "ca")}
            identities[role] = {**prior, **private_values(selection.model_dump())}
        if patch.configured is False:
            reject("REQUEST_INVALID", 422)
        if patch.configured is True:
            data["configured"] = True
    for role, identity in patch.identities.items():
        if identity:
            identities[role] = private_values(identity.model_dump())
        else:
            identities.pop(role, None)
    return data


def project(data, selections=None):
    result = {k:data[k] for k in ("bootstrap_servers","connect_origin") if data.get(k)}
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
