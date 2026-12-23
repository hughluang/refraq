"""Admit or refuse one call to a published inbound path."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import threading
from collections.abc import AsyncIterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any
from urllib.parse import parse_qsl

import anyio
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response

from backend.channel import inbound_dedup as events
from backend.channel import inbound_response as responses
from backend.channel.channel_run import dispatch, mint_inbound_run
from backend.channel.errors import (
    ChannelInboundBusy,
    ChannelInboundInactive,
    ChannelInboundInputInvalid,
    ChannelInboundUnauthenticated,
)
from backend.channel.inbound_credentials import (
    InboundCredentialRecord,
    get_inbound_credential_store,
)
from backend.channel.inbound_paths import (
    InboundPathRecord,
    PublishedInbound,
    get_inbound_path_store,
    resolve_for_admission,
)
from backend.channel.inbound_rejections import (
    InboundRejectionRecord,
    get_inbound_rejection_store,
    new_inbound_rejection_id,
)
from backend.channel.parameters import inbound_request_max_bytes
from backend.channel.stats import count_inbound
from backend.core.errors import (
    AppError,
    CODE_HTTP_ERROR,
    CODE_HTTP_METHOD_NOT_ALLOWED,
    CODE_HTTP_NOT_FOUND,
    FIELD_VALUE_INVALID,
    FIELD_VALUE_MISSING,
    ProblemFieldError,
    problem_response,
)
from backend.core.runtime import get_runtime_capacity
from backend.core.time import format_instant, utc_now
from backend.jobs.store import get_job_store, new_job_id

_RETRY_AFTER = "5"

_KEEP_BODY = 16 * 1024
_TIMESTAMP_WINDOW_SEC = 300
_REJECTION_HEADER_NAMES = frozenset({"authorization", "cookie"})
logger = logging.getLogger(__name__)


class _Body:
    def __init__(self, raw: bytes, *, too_large: bool) -> None:
        self.raw = raw
        self.too_large = too_large


class InboundDispatch:
    """Bound outstanding handoffs independently of HTTP waiters and request threads."""

    def __init__(self) -> None:
        capacity = get_runtime_capacity()
        self.pool = ThreadPoolExecutor(
            max_workers=capacity.thread_tokens, thread_name_prefix="hook"
        )
        self.slots = threading.BoundedSemaphore(capacity.http_max_inflight)

    def submit(self, job_id: str) -> None:
        if not self.slots.acquire(blocking=False):
            logger.warning(
                "Dispatch full, queued Job %s awaits admission sweep", job_id
            )
            return
        try:
            self.pool.submit(copy_context().run, self._dispatch, job_id)
        except RuntimeError:
            self.slots.release()
            logger.exception("Cannot submit queued Job %s", job_id)

    def _dispatch(self, job_id: str) -> None:
        try:
            dispatch(job_id)
        except Exception:
            logger.exception(
                "Job %s handoff failed, admission sweep will retry", job_id
            )
        finally:
            self.slots.release()


@dataclass(frozen=True)
class _Accepted:
    job_id: str
    config: Mapping[str, Any]
    immediate: events.Payload | None


async def receive_inbound(
    request: Request, hook_path: str, handoff: InboundDispatch
) -> Response:
    arrived = utc_now()
    path = await anyio.to_thread.run_sync(get_inbound_path_store().get, hook_path)
    if path is None:
        return _not_found()
    body = await _read_admitted(request)
    result = await anyio.to_thread.run_sync(
        _process,
        path,
        request.method.upper(),
        _header_map(request),
        _query_map(request),
        body,
        arrived,
        handoff,
    )
    if isinstance(result, AppError):
        raise result
    if isinstance(result, Response):
        return result
    if result.immediate is not None:
        return _http_from_respond(result.immediate)
    waiting = asyncio.create_task(responses.wait(result.job_id))
    disconnected = asyncio.create_task(_disconnect(request))
    try:
        done, _ = await asyncio.wait(
            (waiting, disconnected), return_when=asyncio.FIRST_COMPLETED
        )
        if disconnected in done:
            disconnected.result()
        if waiting not in done:
            return Response(status_code=204)  # ASGI transport already closed.
        payload = waiting.result()
        if payload is None:
            return _fallback_response(result.config)
        return await anyio.to_thread.run_sync(_http_from_respond, payload)
    finally:
        for task in (waiting, disconnected):
            task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(waiting, disconnected, return_exceptions=True)


async def _disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


def _process(
    path: InboundPathRecord,
    method: str,
    headers: dict[str, str],
    query: dict[str, str],
    body: _Body,
    arrived: datetime,
    handoff: InboundDispatch,
) -> Response | AppError | _Accepted:
    with events.transaction() as session:
        channel = resolve_for_admission(session, path)
        if channel is None:
            return _not_found()
        credential = _load_credential(channel.config or {}, session)
        outcome, result = _admit(
            session,
            channel,
            path,
            credential,
            method,
            headers,
            query,
            body,
            arrived,
        )
    if isinstance(result, _Accepted):
        handoff.submit(result.job_id)
    elif outcome is not None and outcome != "deduplicated":
        _record(
            path,
            method,
            headers,
            query,
            credential,
            outcome,
            None if outcome == "body_too_large" else _kept(body.raw),
            arrived,
        )
    if outcome is not None:
        count_inbound(path.channel_id, outcome, at=arrived)
    return result


def _admit(
    session: Session | None,
    channel: PublishedInbound,
    path: InboundPathRecord,
    credential: InboundCredentialRecord | None,
    method: str,
    headers: dict[str, str],
    query: dict[str, str],
    body: _Body,
    arrived: datetime,
) -> tuple[str | None, Response | AppError | _Accepted]:
    if not channel.active:
        return "inactive", ChannelInboundInactive()
    config = channel.config
    if config is None:
        return None, _not_found()
    if not _method_allowed(method, config):
        return "method_not_allowed", _method_not_allowed()
    if body.too_large:
        return "body_too_large", _too_large()
    if not _credential_ok(credential, headers, query, body.raw, utc_now()):
        return "unauthenticated", ChannelInboundUnauthenticated()
    parsed, raw_text, errors = _interpret(headers.get("content-type"), body.raw, config)
    if errors:
        return "input_invalid", ChannelInboundInputInvalid(errors)
    response = config["response"]
    event_id = _event_id(config, headers, query, parsed)
    key = (path.channel_id, path.path, event_id) if event_id is not None else None
    if key:
        decision = events.duplicate(session, key, arrived)
        if decision == "in_flight":
            return "duplicate_in_flight", _retry_unavailable()
        if decision is not None:
            return "deduplicated", _http_from_respond(decision)
    count = get_job_store().count_unfinished(
        kind="channel_run",
        trigger_kind="inbound",
        trigger_ref=path.path,
        session=session,
    )
    if count >= config.get("max_in_flight", 10):
        return "busy", ChannelInboundBusy()
    job_id = new_job_id()
    immediate = None
    if response["mode"] == "immediate":
        immediate = _immediate_payload(response, query, parsed)
    with ExitStack() as admission:
        if key is not None:
            expires = arrived + timedelta(seconds=config.get("dedup_window_sec", 86400))
            admission.enter_context(
                events.prepare_owner(session, key, job_id, arrived, expires, immediate)
            )
        if immediate is None:
            admission.enter_context(
                responses.prepare(session, job_id, response.get("wait_sec", 5))
            )
        mint_inbound_run(
            channel_id=path.channel_id,
            channel_name=channel.name,
            path=path.path,
            trigger_node_id=path.node_id,
            job_id=job_id,
            session=session,
            request={
                "method": method,
                "headers": _output_headers(headers, credential),
                "query": _output_query(query, credential),
                "body": parsed,
                "raw_body": raw_text,
                "event_id": event_id,
                "received_at": format_instant(arrived),
            },
        )
    return "accepted", _Accepted(job_id, response, immediate)


def _not_found() -> Response:
    return problem_response(status=404, code=CODE_HTTP_NOT_FOUND, detail="Not Found")


def _method_not_allowed() -> Response:
    return problem_response(
        status=405,
        code=CODE_HTTP_METHOD_NOT_ALLOWED,
        detail="Method Not Allowed",
    )


def _too_large() -> Response:
    return problem_response(
        status=413, code=CODE_HTTP_ERROR, detail="Payload Too Large"
    )


def _retry_unavailable() -> Response:
    return problem_response(
        status=503,
        code=CODE_HTTP_ERROR,
        detail="Service Unavailable",
        headers={"Retry-After": _RETRY_AFTER},
    )


def _http_from_respond(payload: Mapping[str, Any]) -> Response:
    return Response(
        content=_encoded_body(payload["body"]),
        status_code=payload["status"],
        headers=payload["headers"],
    )


def _encoded_body(body: Any) -> str:
    if isinstance(body, str):
        return body
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def _fallback_response(config: Mapping[str, Any]) -> Response:
    raw = config.get("fallback")
    fallback = raw if isinstance(raw, dict) else {}
    return Response(
        content=fallback.get("body", ""),
        status_code=fallback.get("status", 503),
        media_type="text/plain",
    )


def _load_credential(
    config: Mapping[str, Any], session: Session | None
) -> InboundCredentialRecord | None:
    credential_id = config.get("credential_id")
    if not isinstance(credential_id, str) or credential_id == "":
        return None
    return get_inbound_credential_store().get(credential_id, session=session)


def _method_allowed(method: str, config: Mapping[str, Any]) -> bool:
    if method == "POST":
        return True
    return method == "GET" and config.get("allow_get") is True


def _header_map(request: Request) -> dict[str, str]:
    return {key.lower(): value for key, value in request.headers.items()}


def _query_map(request: Request) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, value in request.query_params.multi_items():
        found[str(key)] = str(value)
    return found


async def _discard_proxy_tail(request: Request, stream: AsyncIterator[bytes]) -> None:
    # Next may turn an early response into a 500 if its buffered write is reset.
    # Bound the discard even when the proxy truncated a declared-length body.
    if "x-forwarded-proto" not in request.headers:
        return
    remaining = 20 * 1024 * 1024
    with anyio.move_on_after(1):
        try:
            async for chunk in stream:
                remaining -= len(chunk)
                if remaining <= 0:
                    break
        except ClientDisconnect:
            pass


async def _read_admitted(request: Request) -> _Body:
    limit = await anyio.to_thread.run_sync(inbound_request_max_bytes)
    stream = request.stream()
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    preview = b""
    if declared <= limit:
        with BytesIO() as body:
            async for chunk in stream:
                if body.tell() + len(chunk) > limit:
                    # Earlier admission failures can still need the rejection preview.
                    body.seek(0)
                    preview = body.read(_KEEP_BODY)
                    preview += chunk[: _KEEP_BODY - len(preview)]
                    break
                body.write(chunk)
            else:
                return _Body(body.getvalue(), too_large=False)
    await _discard_proxy_tail(request, stream)
    return _Body(preview, too_large=True)


def _kept(raw: bytes) -> str | None:
    if not raw:
        return None
    return raw[:_KEEP_BODY].decode("utf-8", errors="replace")


def _record(
    path_row: InboundPathRecord,
    method: str,
    headers: dict[str, str],
    query: dict[str, str],
    credential: Any,
    reason: str,
    body: str | None,
    arrived: datetime,
) -> None:
    get_inbound_rejection_store().insert(
        InboundRejectionRecord(
            id=new_inbound_rejection_id(),
            channel_id=path_row.channel_id,
            node_id=path_row.node_id,
            path=path_row.path,
            received_at=arrived,
            reason=reason,
            method=method,
            headers=_rejection_headers(headers, credential),
            query=_rejection_query(query, credential),
            body=body,
        )
    )


def _credential_header_name(credential: Any) -> str | None:
    if credential is None:
        return None
    config = credential.config if isinstance(credential.config, dict) else {}
    if credential.credential_type == "token" and config.get("location") == "header":
        name = config.get("name")
        return name.lower() if isinstance(name, str) and name else None
    if credential.credential_type == "hmac_sha256":
        name = config.get("signature_header")
        return name.lower() if isinstance(name, str) and name else None
    return None


def _credential_query_name(credential: Any) -> str | None:
    if credential is None or credential.credential_type != "token":
        return None
    config = credential.config if isinstance(credential.config, dict) else {}
    if config.get("location") != "query":
        return None
    name = config.get("name")
    return name if isinstance(name, str) and name else None


def _output_headers(headers: dict[str, str], credential: Any) -> dict[str, str]:
    hidden = _credential_header_name(credential)
    return {key: value for key, value in headers.items() if key != hidden}


def _output_query(query: dict[str, str], credential: Any) -> dict[str, str]:
    hidden = _credential_query_name(credential)
    return {key: value for key, value in query.items() if key != hidden}


def _rejection_headers(headers: dict[str, str], credential: Any) -> dict[str, str]:
    hidden = _credential_header_name(credential)
    return {
        key: value
        for key, value in headers.items()
        if key != hidden and key not in _REJECTION_HEADER_NAMES
    }


def _rejection_query(query: dict[str, str], credential: Any) -> dict[str, str]:
    hidden = _credential_query_name(credential)
    return {key: value for key, value in query.items() if key != hidden}


def _credential_ok(
    credential: Any,
    headers: dict[str, str],
    query: dict[str, str],
    raw: bytes,
    now: datetime,
) -> bool:
    if credential is None or not isinstance(credential.secret, str):
        return False
    secret = credential.secret
    if credential.credential_type == "token":
        return _same_secret(_presented_token(credential, headers, query), secret)
    if credential.credential_type == "hmac_sha256":
        return _hmac_ok(credential, secret, headers, raw, now)
    return False


def _presented_token(
    credential: Any, headers: dict[str, str], query: dict[str, str]
) -> str:
    config = credential.config if isinstance(credential.config, dict) else {}
    name = config.get("name")
    if not isinstance(name, str) or name == "":
        return ""
    if config.get("location") == "query":
        value = query.get(name)
        return value if isinstance(value, str) else ""
    return headers.get(name.lower(), "")


def _hmac_ok(
    credential: Any,
    secret: str,
    headers: dict[str, str],
    raw: bytes,
    now: datetime,
) -> bool:
    config = credential.config if isinstance(credential.config, dict) else {}
    signature_name = config.get("signature_header")
    provided = ""
    if isinstance(signature_name, str) and signature_name:
        provided = headers.get(signature_name.lower(), "")
    timestamp_name = config.get("timestamp_header")
    stamp = ""
    if isinstance(timestamp_name, str) and timestamp_name:
        stamp = headers.get(timestamp_name.lower(), "")
        message = stamp.encode("utf-8") + b"." + raw
    else:
        timestamp_name = None
        message = raw
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    if config.get("encoding") == "base64":
        encoded = base64.b64encode(digest).decode("ascii")
    else:
        encoded = digest.hex()
    prefix = config.get("prefix")
    if not isinstance(prefix, str):
        prefix = ""
    matched = _same_secret(provided, f"{prefix}{encoded}")
    if (
        isinstance(timestamp_name, str)
        and timestamp_name
        and not _timestamp_fresh(stamp, now)
    ):
        return False
    return matched


def _timestamp_fresh(raw: str, now: datetime) -> bool:
    text = raw.strip()
    if text == "" or len(text) > 20 or not text.lstrip("-").isdigit():
        return False
    stamp = int(text)
    return abs(now.timestamp() - stamp) <= _TIMESTAMP_WINDOW_SEC


def _same_secret(provided: str, expected: str) -> bool:
    left = hashlib.sha256(provided.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def _interpret(
    content_type: str | None, raw: bytes, config: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str | None, list[ProblemFieldError]]:
    raw_text = _utf8(raw)
    media = _media(content_type)
    if media == "application/json":
        parsed, errors = _parse_json(raw_text)
    elif media == "application/x-www-form-urlencoded":
        parsed, errors = _parse_form(raw_text)
    else:
        return None, raw_text, []
    if errors:
        return None, raw_text, errors
    return parsed, raw_text, _field_errors(config.get("input"), parsed)


def _media(content_type: str | None) -> str:
    if not isinstance(content_type, str):
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _utf8(raw: bytes) -> str | None:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _parse_json(
    text: str | None,
) -> tuple[dict[str, Any] | None, list[ProblemFieldError]]:
    if text is None:
        return None, [_invalid("body")]
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None, [_invalid("body")]
    if not isinstance(value, dict):
        return None, [_invalid("body")]
    return value, []


def _parse_form(
    text: str | None,
) -> tuple[dict[str, Any] | None, list[ProblemFieldError]]:
    if text is None:
        return None, [_invalid("body")]
    parsed: dict[str, Any] = {}
    for key, value in parse_qsl(text, keep_blank_values=True):
        parsed[key] = value
    return parsed, []


def _field_errors(
    declared: Any, body: dict[str, Any] | None
) -> list[ProblemFieldError]:
    if not isinstance(declared, list) or not isinstance(body, dict):
        return []
    errors: list[ProblemFieldError] = []
    for item in declared:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        kind = item.get("type")
        if not isinstance(name, str) or name == "" or not isinstance(kind, str):
            continue
        if name not in body:
            if item.get("required") is True:
                errors.append(_missing(name))
            continue
        if not _type_ok(body[name], kind):
            errors.append(_invalid(name))
    return errors


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    return False


def _missing(field: str) -> ProblemFieldError:
    return ProblemFieldError(
        field=field, code=FIELD_VALUE_MISSING, message="Field required"
    )


def _invalid(field: str) -> ProblemFieldError:
    return ProblemFieldError(
        field=field, code=FIELD_VALUE_INVALID, message="Value is invalid"
    )


def _event_id(
    config: Mapping[str, Any],
    headers: dict[str, str],
    query: dict[str, str],
    body: dict[str, Any] | None,
) -> str | None:
    spec = config.get("event_id")
    if not isinstance(spec, dict):
        return None
    value = _picked(spec, headers, query, body)
    if isinstance(value, str) and value != "":
        return value
    return None


def _picked(
    spec: Mapping[str, Any],
    headers: dict[str, str],
    query: dict[str, str],
    body: dict[str, Any] | None,
) -> Any:
    key = spec.get("key")
    if not isinstance(key, str) or key == "":
        return None
    source = spec.get("from")
    if source == "header":
        return headers.get(key.lower())
    if source == "query":
        return query.get(key)
    if source == "body":
        return _dotted(body, key)
    return None


def _dotted(body: Any, key: str) -> Any:
    current = body
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _immediate_payload(
    config: Mapping[str, Any], query: dict[str, str], body: dict[str, Any] | None
) -> dict[str, Any]:
    spec = config.get("body")
    text = ""
    if isinstance(spec, dict):
        if spec.get("kind") == "static":
            raw = spec.get("text")
            text = raw if isinstance(raw, str) else ""
        elif spec.get("kind") == "echo":
            text = _as_text(_picked(spec, {}, query, body))
    headers = _response_headers(config)
    headers["Content-Type"] = _content_type(config)
    return {"status": _status(config), "headers": headers, "body": text}


def _status(config: Mapping[str, Any]) -> int:
    value = config.get("status", 200)
    if isinstance(value, bool) or not isinstance(value, int):
        return 200
    if value < 100 or value > 599:
        return 200
    return value


def _content_type(config: Mapping[str, Any]) -> str:
    value = config.get("content_type", "application/json")
    if not isinstance(value, str) or value.strip() == "":
        return "application/json"
    return value


def _response_headers(config: Mapping[str, Any]) -> dict[str, str]:
    raw = config.get("headers")
    if not isinstance(raw, dict):
        return {}
    found: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if key.strip() == "" or key.lower() == "content-type":
            continue
        if "\r" in key or "\n" in key or "\r" in value or "\n" in value:
            continue
        found[key] = value
    return found


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, int, float, bool)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return ""
