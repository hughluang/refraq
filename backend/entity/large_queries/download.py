"""Short-lived, result-specific capabilities. No browser or MCP credentials on GET."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
from os import stat_result
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.types import Receive, Scope, Send

from backend.core.config import get_settings
from backend.core.errors import AppError
from backend.core.redis_client import get_redis
from backend.core.time import format_instant, utc_now
from backend.entity.large_queries.access import recheck
from backend.entity.large_queries.models import LargeQuery
from backend.entity.large_queries.registry import (
    QUERY_ID,
    QueryUnavailable,
    lookup,
    result_path,
)
from backend.entity.parameters import download_url_ttl

logger = logging.getLogger(__name__)
DOWNLOAD_PATH = "/mcp/entity/results/{query_id}"
_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Accel-Buffering": "no",
}
_memory: dict[str, tuple[int, str]] = {}
_lock = threading.Lock()


class DownloadUnavailable(AppError):
    code = "ENTITY_DOWNLOAD_UNAVAILABLE"
    http_status = 503


def require_download_configuration() -> tuple[str, bytes]:
    settings = get_settings()
    host, secret = (
        settings.refraq_browser_facing_host,
        settings.entity_download_signing_key,
    )
    if (
        not settings.refraq_secrets_master_key
        or not host
        or not secret
        or len(secret.encode()) < 32
        or secret == settings.refraq_secrets_master_key
    ):
        raise DownloadUnavailable("Entity result downloads are not configured")
    return f"https://{host}", secret.encode()


def _ticket_key(query_id: str) -> str:
    return f"refraq:entity_download:{query_id}"


def _save(query_id: str, body: str, expiry: int) -> None:
    # Only the newest ticket for a file remains valid. Replacement revokes a leaked URL.
    key = _ticket_key(query_id)
    if get_settings().store_backend == "memory":
        with _lock:
            now = utc_now().timestamp()
            for k in [k for k, (until, _) in _memory.items() if until <= now]:
                del _memory[k]
            _memory[key] = (expiry, body)
    else:
        get_redis().set(key, body, exat=expiry)


def _load(query_id: str) -> str | None:
    key = _ticket_key(query_id)
    if get_settings().store_backend == "memory":
        with _lock:
            return _memory.get(key, (0, None))[1]
    return get_redis().get(key)


def issue(row: LargeQuery, issuer: str) -> dict:
    origin, secret = require_download_configuration()
    now = utc_now()
    if not row.manifest or not row.expires_at or row.expires_at <= now:
        raise QueryUnavailable()
    recheck(row, issuer)
    expiration = min(row.expires_at, now + download_url_ttl())
    expires = int(expiration.timestamp())
    if expires <= now.timestamp():
        raise QueryUnavailable()
    ticket = secrets.token_urlsafe(32)
    meta = row.manifest
    body = json.dumps(
        {
            "ticket": ticket,
            "id": row.id,
            "origin": origin,
            "methods": ["GET", "HEAD"],
            "sha256": meta["sha256"],
            "exp": expires,
            "issuer": issuer,
        },
        separators=(",", ":"),
    )
    sig = hmac.digest(secret, body.encode(), hashlib.sha256).hex()
    _save(row.id, body, expires)
    url = origin + DOWNLOAD_PATH.format(query_id=row.id) + f"?ticket={ticket}&sig={sig}"
    return {
        "query_id": row.id,
        "download_url": url,
        "expires_at": format_instant(expiration.replace(microsecond=0)),
        "format": "parquet",
        "size_bytes": meta["size_bytes"],
        "sha256": meta["sha256"],
        "supports_range": True,
    }


class _File(FileResponse):
    """Record actual ASGI delivery, without inferring the link holder's identity."""

    chunk_size = 256 * 1024

    def __init__(
        self, path: Path, *, stat: stat_result, query_id: str, issuer: str, sha256: str
    ) -> None:
        super().__init__(
            path,
            stat_result=stat,
            filename=f"{query_id}.parquet",
            media_type="application/vnd.apache.parquet",
            headers={**_HEADERS, "ETag": f'"{sha256}"'},
        )
        self.query_id = query_id
        self.issuer = issuer

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        sent = 0
        status = 0
        complete = False

        async def count(message):
            nonlocal sent, status, complete
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
            if message["type"] == "http.response.body":
                sent += len(message.get("body", b""))
                complete = not message.get("more_body", False)

        try:
            await super().__call__(scope, receive, count)
        finally:
            logger.info(
                "Entity download query=%s issuer=%s status=%s bytes=%d complete=%s",
                self.query_id,
                self.issuer,
                status,
                sent,
                complete,
            )


def _authorize(request: Request) -> Response:
    origin, secret = require_download_configuration()
    query_id = request.path_params["query_id"]
    ticket = request.headers.get("x-refraq-download-ticket", "")
    sig = request.headers.get("x-refraq-download-signature", "")
    if (
        not QUERY_ID.fullmatch(query_id)
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)
        or not re.fullmatch(r"[0-9a-f]{64}", sig)
    ):
        raise QueryUnavailable()
    body = _load(query_id)
    if not body or not hmac.compare_digest(
        hmac.digest(secret, body.encode(), hashlib.sha256).hex(), sig
    ):
        raise QueryUnavailable()
    claims = json.loads(body)
    now = utc_now()
    if (
        not hmac.compare_digest(claims["ticket"], ticket)
        or claims["id"] != query_id
        or claims["origin"] != origin
        or request.method not in claims["methods"]
        or claims["exp"] <= now.timestamp()
    ):
        raise QueryUnavailable()
    row = lookup(query_id)
    if (
        not row.manifest
        or row.manifest["sha256"] != claims["sha256"]
        or not row.expires_at
        or row.expires_at <= now
    ):
        raise QueryUnavailable()
    recheck(row, claims["issuer"])
    path = result_path(row)
    stat = path.stat()
    if stat.st_size != row.manifest["size_bytes"] or not path.is_file():
        raise QueryUnavailable()
    byte_range = request.headers.get("range")
    if byte_range and not re.fullmatch(
        r"bytes=(?:[0-9]{1,20}-[0-9]{0,20}|-[0-9]{1,20})", byte_range
    ):
        return Response(
            status_code=416,
            headers={**_HEADERS, "Content-Range": f"bytes */{stat.st_size}"},
        )
    return _File(
        path,
        stat=stat,
        query_id=query_id,
        issuer=claims["issuer"],
        sha256=claims["sha256"],
    )


def download(request: Request) -> Response:
    try:
        return _authorize(request)
    except (AppError, FileNotFoundError):
        return Response(status_code=404, headers=_HEADERS)
    except Exception:
        logger.error("Entity result download unavailable")
        return Response(status_code=503, headers=_HEADERS)
