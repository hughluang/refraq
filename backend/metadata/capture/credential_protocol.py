"""Private credential protocol shared by the runtime and the Connect-side receiver."""

import base64
import hashlib
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.metadata.capture.credential_store import BUNDLE, PROVIDER_FILES
from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_read
from backend.metadata.capture.scope import AUTHORITY_KEYS

PREFIX = "/refraq/v1/credentials"
PROVIDER = "/etc/connect/secrets/refraq/published"
CONNECTOR = re.compile(r"refraq_[a-f0-9]{24}")
MAX_BODY = 10 * 1024 * 1024
HEALTH = {"pass", "fail", "unknown"}


class Authority(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    source_id: str = Field(min_length=1, max_length=128)
    binding_id: str = Field(min_length=1, max_length=128)
    runtime_instance_id: str | None = Field(max_length=128)
    operation_id: str = Field(min_length=1, max_length=128)
    kind: Literal["stop", "reconcile"]
    control_revision: int = Field(ge=0)
    credential_revision: int = Field(ge=0)
    capture_generation: int = Field(ge=0)
    owner_epoch: int = Field(ge=0)

    @classmethod
    def from_command(cls, command):
        return cls(**{k: command[k] for k in (*AUTHORITY_KEYS, "operation_id", "kind")})

    @property
    def connector(self):
        return "refraq_" + hashlib.sha256(self.source_id.encode()).hexdigest()[:24]

    def check(self, previous):
        if previous is None:
            return
        old = Authority.model_validate(previous)
        if (
            self.binding_id != old.binding_id
            or self.source_id != old.source_id
            or any(
                getattr(self, k) < getattr(old, k)
                for k in (
                    "owner_epoch",
                    "control_revision",
                    "credential_revision",
                    "capture_generation",
                )
            )
            or (
                self.owner_epoch == old.owner_epoch
                and self.runtime_instance_id != old.runtime_instance_id
            )
            or (self.control_revision == old.control_revision and self != old)
            or (self.operation_id == old.operation_id and self != old)
        ):
            raise RuntimeBlocked("credential_revision_conflict")


class Installation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    cluster_id: str = Field(min_length=1, max_length=128)
    authority: Authority
    engine: Literal["postgresql", "mysql", "mssql", "oracle"]
    files: dict[str, str] = Field(repr=False)

    def decode(self):
        required = {"login.properties", "source.ca"}
        if self.engine != "postgresql":
            required |= {
                "source.properties",
                "source.p12",
                "history.properties",
                "history.p12",
            }
            if "identity.p12" in self.files:
                required.add("identity.p12")
        if self.files.keys() != required:
            raise ValueError()
        files = {k: base64.b64decode(v, validate=True) for k, v in self.files.items()}
        if not all(0 < len(data) <= 1048576 for data in files.values()):
            raise ValueError()
        return files


class Retirement(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    cluster_id: str = Field(min_length=1, max_length=128)
    authority: Authority
    keep: str | None
    revisions: list[str]


def check_name(connector, name):
    if not BUNDLE.fullmatch(name) or not name.startswith(connector + "_"):
        raise ValueError()


def bundle_files(bundle):
    return {
        path.name: protected_read(path)
        for path in bundle.iterdir()
        if path.name in PROVIDER_FILES
    }


def digest(files):
    h = hashlib.sha256()
    for key, data in sorted(files.items()):
        h.update(key.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()
