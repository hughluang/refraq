"""Non-secret Source transport settings shared by save and advisory checks."""

import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.metadata.capture.profile_support import BOOTSTRAP_SERVERS, CONNECTOR_NAME, TOPIC_PREFIX


class CaptureTransport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True,
                              hide_input_in_errors=True, revalidate_instances="always")

    bootstrap_servers: str = Field(max_length=4096)
    connect_origin: str = Field(max_length=512)
    connector_name: str = Field(pattern=f"^{CONNECTOR_NAME.pattern}$")
    topic_prefix: str = Field(pattern=f"^{TOPIC_PREFIX.pattern}$")

    @field_validator("bootstrap_servers")
    @classmethod
    def brokers(cls, value: str) -> str:
        if not BOOTSTRAP_SERVERS.fullmatch(value) or any(
            not host.strip(".-") or not 1 <= int(port) <= 65535
            for host, port in (item.split(":") for item in value.split(","))
        ):
            raise ValueError("Expected comma-separated Kafka host:port pairs")
        return value

    @field_validator("connect_origin")
    @classmethod
    def origin(cls, value: str) -> str:
        if not re.fullmatch(r"https://(?:[a-z0-9._-]+|\[[0-9a-f:]+\])(?::[0-9]{1,5})?/?", value, re.I | re.ASCII):
            raise ValueError("Expected an HTTPS origin without credentials, path or query")
        url = urlsplit(value)
        if not url.hostname or not url.hostname.strip(".-") or url.port == 0:
            raise ValueError("Invalid Connect host or port")
        return value.rstrip("/")
