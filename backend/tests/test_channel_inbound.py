"""Public /hooks/{path}: admission, an immediate answer, and the rejection list."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.roles import seed_roles  # noqa: E402
from backend.channel.channel_run import set_dispatcher  # noqa: E402
from backend.channel.run_store import get_run_store  # noqa: E402
from backend.channel.tasks import run_job  # noqa: E402
from backend.core.errors import (  # noqa: E402
    CODE_HTTP_ERROR,
    CODE_HTTP_METHOD_NOT_ALLOWED,
    CODE_HTTP_NOT_FOUND,
    FIELD_VALUE_INVALID,
    FIELD_VALUE_MISSING,
)
from backend.core.time import UTC, FixedClock, format_instant, reset_clock, set_clock  # noqa: E402
from backend.main import app  # noqa: E402
from backend.tests.problem import assert_problem  # noqa: E402

_MIB = 1024 * 1024
_KEEP = 16 * 1024
_SECRET = "hook-secret-9f3a"
_HMAC_SECRET = "hmac-secret-9f3a"
_WHEN = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def _login(client: TestClient, account: str, password: str) -> None:
    response = client.post(
        "/auth/login", json={"account": account, "password": password}
    )
    assert response.status_code == 200, response.text


@pytest.fixture()
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(admin.id,),
        status="active",
    )
    previous = set_dispatcher(run_job)
    try:
        with TestClient(app) as test_client:
            _login(test_client, "admin", "secret")
            yield test_client
    finally:
        set_dispatcher(previous)


def _credential(
    client: TestClient,
    *,
    name: str,
    credential_type: str,
    secret: str,
    config: dict,
) -> str:
    created = client.post(
        "/inbound-credentials",
        json={
            "name": name,
            "type": credential_type,
            "secret": secret,
            "config": config,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["inbound_credential"]["id"]


def _token(
    client: TestClient,
    *,
    location: str = "header",
    name: str = "X-Hook-Token",
    secret: str = _SECRET,
) -> str:
    return _credential(
        client,
        name=f"Token {location} {name}",
        credential_type="token",
        secret=secret,
        config={"location": location, "name": name},
    )


def _hmac_credential(
    client: TestClient,
    *,
    encoding: str,
    prefix: str | None = None,
    timestamp_header: str | None = None,
    signature_header: str = "X-Signature",
) -> str:
    config: dict = {"signature_header": signature_header, "encoding": encoding}
    if prefix is not None:
        config["prefix"] = prefix
    if timestamp_header is not None:
        config["timestamp_header"] = timestamp_header
    return _credential(
        client,
        name=f"HMAC {encoding}",
        credential_type="hmac_sha256",
        secret=_HMAC_SECRET,
        config=config,
    )


def _node(credential_id: str, path: str, **config: object) -> dict:
    response = config.pop("response", None)
    if not isinstance(response, dict):
        response = {"mode": "immediate", "body": {"kind": "static", "text": "ok"}}
    body = {
        "path": path,
        "credential_id": credential_id,
        "response": response,
    }
    body.update(config)
    return {
        "id": "nd_hook",
        "ref": "hook",
        "type": "trigger.inbound",
        "name": "Inbound",
        "execution_order": 0,
        "config": body,
        "on_error": "stop",
        "retry": None,
    }


def _graph(*nodes: dict, edges: list | None = None) -> dict:
    return {
        "nodes": list(nodes),
        "edges": [] if edges is None else edges,
        "settings": {"run_timeout_sec": None, "error_channel_id": None},
    }


def _publish(client: TestClient, name: str, graph: dict) -> str:
    created = client.post("/channels", json={"name": name, "description": None})
    assert created.status_code == 201, created.text
    channel_id = created.json()["channel"]["id"]
    current = client.get(f"/channels/{channel_id}/draft")
    assert current.status_code == 200, current.text
    saved = client.put(
        f"/channels/{channel_id}/draft",
        json={"base_revision": current.json()["draft_revision"], "graph": graph},
    )
    assert saved.status_code == 200, saved.text
    published = client.post(
        f"/channels/{channel_id}/publish",
        json={"draft_revision": saved.json()["draft_revision"]},
    )
    assert published.status_code == 201, published.text
    activated = client.post(f"/channels/{channel_id}/activate")
    assert activated.status_code == 200, activated.text
    return channel_id


def _live(client: TestClient, name: str, path: str, credential_id: str, **config: object) -> str:
    return _publish(client, name, _graph(_node(credential_id, path, **config)))


def _rejections(client: TestClient, channel_id: str, **params: object) -> dict:
    response = client.get(
        f"/channels/{channel_id}/inbound-rejections", params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def _runs(client: TestClient, channel_id: str) -> dict:
    response = client.get(f"/channels/{channel_id}/runs")
    assert response.status_code == 200, response.text
    return response.json()


def _edge(edge_id: str, source: str, target: str, *, source_port: str = "main") -> dict:
    return {
        "id": edge_id,
        "source": {"node_id": source, "port": source_port},
        "target": {"node_id": target, "port": "main"},
    }


def _respond(**config: object) -> dict:
    body = {"status": "200"}
    body.update(config)
    return {
        "id": "nd_reply",
        "ref": "reply",
        "type": "action.respond",
        "name": "Respond",
        "execution_order": 0,
        "config": body,
        "on_error": "stop",
        "retry": None,
    }


def _after() -> dict:
    return {
        "id": "nd_after",
        "ref": "after",
        "type": "transform.set_fields",
        "name": "After",
        "execution_order": 0,
        "config": {"fields": [{"name": "done", "value": "true"}]},
        "on_error": "stop",
        "retry": None,
    }


def _late_graph(credential_id: str, path: str, fallback: dict) -> dict:
    return _graph(
        _node(
            credential_id,
            path,
            response={
                "mode": "respond_node",
                "wait_sec": 1,
                "fallback": fallback,
            },
        ),
        {
            "id": "nd_delay",
            "ref": "delay",
            "type": "transform.code",
            "name": "Delay",
            "execution_order": 0,
            "config": {"code": "raise RuntimeError('pause')", "timeout_sec": 30},
            "on_error": "continue",
            "retry": {"max_tries": 2, "wait_sec": 2},
        },
        _respond(status="200", content_type="text/plain", body='"late"'),
        _after(),
        edges=[
            _edge("ed_delay", "nd_hook", "nd_delay"),
            _edge("ed_reply", "nd_delay", "nd_reply"),
            _edge("ed_after", "nd_reply", "nd_after"),
        ],
    )


def _respond_graph(credential_id: str, path: str, **config: object) -> dict:
    return _graph(
        _node(credential_id, path, response={"mode": "respond_node"}),
        _respond(**config),
        edges=[_edge("ed_reply", "nd_hook", "nd_reply")],
    )


def _hook(client: TestClient, path: str):
    return client.post(
        f"/hooks/{path}",
        json={},
        headers={"X-Hook-Token": _SECRET},
    )


def _only_job(client: TestClient, channel_id: str) -> str:
    _wait_finished(channel_id, 1)
    page = _runs(client, channel_id)
    assert page["total"] == 1
    return page["items"][0]["job_id"]


def _outputs_for(
    client: TestClient, channel_id: str, job_id: str, node_id: str
) -> list:
    listed = client.get(
        f"/channels/{channel_id}/runs/{job_id}/executions",
        params={"node_id": node_id},
    )
    assert listed.status_code == 200, listed.text
    values = []
    for item in listed.json()["items"]:
        output = client.get(
            f"/channels/{channel_id}/runs/{job_id}/executions/{item['seq']}/output"
        )
        assert output.status_code == 200, output.text
        values.append(output.json()["value"])
    return values


def _no_details(body: dict) -> None:
    assert "details" not in body


def _without_session(client: TestClient, call: Callable[[], object]) -> object:
    saved = client.cookies.get("refraq_sid")
    client.cookies.clear()
    try:
        return call()
    finally:
        if saved:
            client.cookies.set("refraq_sid", saved)


def _signature(message: bytes, *, encoding: str, prefix: str = "") -> str:
    digest = hmac.new(_HMAC_SECRET.encode("utf-8"), message, hashlib.sha256).digest()
    encoded = digest.hex() if encoding == "hex" else base64.b64encode(digest).decode("ascii")
    return f"{prefix}{encoded}"


def test_unknown_path_is_not_found_and_not_recorded(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "Orders", "orders", credential_id)
    response = client.post("/hooks/missing", json={"n": 1})
    body = assert_problem(response, status=404, code=CODE_HTTP_NOT_FOUND)
    _no_details(body)
    assert _rejections(client, channel_id)["total"] == 0
    assert _runs(client, channel_id)["total"] == 0


def test_inactive_channel_is_recorded_before_later_checks(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "Quiet", "quiet", credential_id)
    stopped = client.post(f"/channels/{channel_id}/deactivate")
    assert stopped.status_code == 200, stopped.text
    response = client.put(
        "/hooks/quiet",
        content=b"ignored",
        headers={"X-Hook-Token": "wrong", "content-type": "text/plain"},
    )
    body = assert_problem(response, status=503, code="CHANNEL_INBOUND_INACTIVE")
    _no_details(body)
    page = _rejections(client, channel_id)
    assert page["total"] == 1
    assert page["items"][0]["reason"] == "inactive"
    assert page["items"][0]["method"] == "PUT"
    assert page["items"][0]["path"] == "quiet"
    assert _runs(client, channel_id)["total"] == 0


def test_disallowed_method_is_recorded(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "Methods", "methods", credential_id)
    denied = client.get(
        "/hooks/methods", headers={"X-Hook-Token": _SECRET}
    )
    body = assert_problem(denied, status=405, code=CODE_HTTP_METHOD_NOT_ALLOWED)
    _no_details(body)
    assert _rejections(client, channel_id)["items"][0]["reason"] == "method_not_allowed"
    huge = client.put(
        "/hooks/methods",
        content=b"z" * (2 * _MIB + 1),
        headers={"content-type": "text/plain"},
    )
    assert_problem(huge, status=405, code=CODE_HTTP_METHOD_NOT_ALLOWED)
    reasons = [item["reason"] for item in _rejections(client, channel_id)["items"]]
    assert reasons[0] == "method_not_allowed"
    assert "body_too_large" not in reasons
    assert _runs(client, channel_id)["total"] == 0


def test_body_over_two_mib_keeps_no_body(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "Large", "large", credential_id)
    response = client.post(
        "/hooks/large",
        content=b"z" * (2 * _MIB + 1),
        headers={"X-Hook-Token": _SECRET, "content-type": "text/plain"},
    )
    body = assert_problem(response, status=413, code=CODE_HTTP_ERROR)
    _no_details(body)
    assert _SECRET not in response.text
    page = _rejections(client, channel_id)
    assert page["total"] == 1
    assert page["items"][0]["reason"] == "body_too_large"
    assert page["items"][0]["body"] is None
    assert _runs(client, channel_id)["total"] == 0


def test_published_hook_uses_current_request_limit(client: TestClient) -> None:
    channel = _live(client, "Resizable", "resizable", _token(client))
    key = "inbound_request_max_bytes"

    def send(size: int):
        return client.post(
            "/hooks/resizable", content=b"a" * size, headers={"X-Hook-Token": _SECRET}
        )

    assert send(2 * _MIB).status_code == 200
    assert client.patch("/settings", json={"values": {key: 65536}}).status_code == 200
    assert_problem(send(65537), status=413, code=CODE_HTTP_ERROR)
    assert client.patch("/settings", json={"values": {key: 3 * _MIB}}).status_code == 200
    assert send(2 * _MIB + 1).status_code == 200
    assert client.post("/settings/reset", json={"keys": [key]}).status_code == 200
    assert_problem(send(2 * _MIB + 1), status=413, code=CODE_HTTP_ERROR)
    _wait_finished(channel, 2)


def test_stream_keeps_initial_limit_during_upload(client: TestClient) -> None:
    channel = _live(client, "Stream", "stream", _token(client))
    key = "inbound_request_max_bytes"

    async def upload():
        yield b"a" * 65536
        assert client.patch("/settings", json={"values": {key: 65536}}).status_code == 200
        yield b"b"

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
            headers={"X-Hook-Token": _SECRET},
        ) as caller:
            first = await caller.post("/hooks/stream", content=upload())
            assert "content-length" not in first.request.headers
            assert first.status_code == 200
            second = await caller.post("/hooks/stream", content=upload())
            assert_problem(second, status=413, code=CODE_HTTP_ERROR)

    asyncio.run(exercise())
    _wait_finished(channel, 1)
    page = _rejections(client, channel)
    assert page["total"] == 1
    assert page["items"][0]["reason"] == "body_too_large"
    assert page["items"][0]["body"] is None


def test_bad_header_token_is_unauthenticated_and_strips_secrets(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Tokens",
        "tokens",
        credential_id,
        input=[{"name": "order_id", "type": "string", "required": True}],
    )
    missing = client.post("/hooks/tokens", json={"order_id": "a"})
    missing_body = assert_problem(
        missing, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    _no_details(missing_body)
    wrong = client.post(
        "/hooks/tokens",
        content=b"a" * (_KEEP + 50),
        headers={
            "content-type": "text/plain",
            "X-Hook-Token": "nope",
            "Authorization": "Bearer other",
            "Cookie": "sid=1",
        },
    )
    wrong_body = assert_problem(
        wrong, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    assert wrong_body["detail"] == missing_body["detail"]
    assert "nope" not in wrong.text
    assert _SECRET not in wrong.text
    page = _rejections(client, channel_id)
    assert page["total"] == 2
    recorded = page["items"][0]
    assert recorded["reason"] == "unauthenticated"
    assert recorded["body"] == "a" * _KEEP
    assert "authorization" not in recorded["headers"]
    assert "cookie" not in recorded["headers"]
    assert "x-hook-token" not in recorded["headers"]
    assert _runs(client, channel_id)["total"] == 0


def test_query_token_and_hmac_signatures(client: TestClient) -> None:
    query_id = _token(client, location="query", name="access_token", secret=_SECRET)
    query_channel = _live(client, "Query token", "query-token", query_id)
    missing_query = client.post("/hooks/query-token", json={})
    assert_problem(
        missing_query, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    query_page = _rejections(client, query_channel)
    assert "access_token" not in query_page["items"][0]["query"]

    hex_id = _hmac_credential(client, encoding="hex", prefix="sha256=")
    hex_channel = _live(client, "HMAC hex", "hmac-hex", hex_id)
    raw = b'{"ok":true}'
    signed = client.post(
        "/hooks/hmac-hex",
        content=raw,
        headers={
            "content-type": "application/json",
            "X-Signature": _signature(raw, encoding="hex", prefix="sha256="),
            "Authorization": "Bearer other",
        },
    )
    assert signed.status_code == 200, signed.text
    assert signed.text == "ok"
    bad_prefix = client.post(
        "/hooks/hmac-hex",
        content=raw,
        headers={
            "content-type": "application/json",
            "X-Signature": _signature(raw, encoding="hex"),
            "X-Timestamp": "1",
            "Cookie": "sid=1",
        },
    )
    bad_body = assert_problem(
        bad_prefix, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    _no_details(bad_body)
    recorded = _rejections(client, hex_channel)["items"][0]
    assert recorded["reason"] == "unauthenticated"
    assert "x-signature" not in recorded["headers"]
    assert "authorization" not in recorded["headers"]
    assert "cookie" not in recorded["headers"]
    output = _trigger_output(client, hex_channel, _runs(client, hex_channel)["items"][0]["job_id"])
    assert "x-signature" not in output["headers"]
    assert output["headers"]["authorization"] == "Bearer other"

    b64_id = _hmac_credential(client, encoding="base64", signature_header="X-Hub")
    _live(client, "HMAC b64", "hmac-b64", b64_id)
    encoded = client.post(
        "/hooks/hmac-b64",
        content=raw,
        headers={
            "content-type": "application/json",
            "X-Hub": _signature(raw, encoding="base64"),
        },
    )
    assert encoded.status_code == 200, encoded.text

    stamped_id = _hmac_credential(
        client,
        encoding="hex",
        timestamp_header="X-Timestamp",
        signature_header="X-Stamp-Signature",
    )
    stamped_channel = _live(client, "HMAC time", "hmac-time", stamped_id)
    when = int(_WHEN.timestamp())
    set_clock(FixedClock(_WHEN))
    try:
        fresh = _timestamped(client, when, raw)
        assert fresh.status_code == 200, fresh.text
        edge = _timestamped(client, when + 300, raw)
        assert edge.status_code == 200, edge.text
        stale = _timestamped(client, when - 301, raw)
        early = _timestamped(client, when + 301, raw)
    finally:
        reset_clock()
    stale_body = assert_problem(
        stale, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    early_body = assert_problem(
        early, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED"
    )
    assert stale_body["detail"] == early_body["detail"]
    assert "timestamp" not in stale_body["detail"].lower()
    stamped_output = _trigger_output(
        client, stamped_channel, _runs(client, stamped_channel)["items"][0]["job_id"]
    )
    assert "x-stamp-signature" not in stamped_output["headers"]
    assert "x-timestamp" in stamped_output["headers"]
    assert _rejections(client, stamped_channel)["total"] == 2


def _timestamped(client: TestClient, stamp: int, raw: bytes):
    text = str(stamp)
    message = text.encode("utf-8") + b"." + raw
    return client.post(
        "/hooks/hmac-time",
        content=raw,
        headers={
            "content-type": "application/json",
            "X-Timestamp": text,
            "X-Stamp-Signature": _signature(message, encoding="hex"),
        },
    )


def test_declared_input_names_the_field_and_other_bodies_pass(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Shapes",
        "shapes",
        credential_id,
        input=[
            {"name": "order_id", "type": "string", "required": True},
            {"name": "count", "type": "integer", "required": True},
        ],
    )
    bad_token = client.post("/hooks/shapes", json={"extra": True})
    assert_problem(bad_token, status=401, code="CHANNEL_INBOUND_UNAUTHENTICATED")
    missing = client.post(
        "/hooks/shapes",
        json={"count": "nope", "extra": True},
        headers={"X-Hook-Token": _SECRET, "content-type": "application/json"},
    )
    body = assert_problem(missing, status=422, code="CHANNEL_INBOUND_INPUT_INVALID")
    assert {(item["field"], item["code"]) for item in body["details"]} == {
        ("order_id", FIELD_VALUE_MISSING),
        ("count", FIELD_VALUE_INVALID),
    }
    for item in body["details"]:
        assert set(item) == {"field", "code", "message"}
        assert "extra" not in item["field"]
    assert _rejections(client, channel_id)["items"][0]["reason"] == "input_invalid"
    array = client.post(
        "/hooks/shapes",
        content=b"[1]",
        headers={
            "X-Hook-Token": _SECRET,
            "content-type": "application/json; charset=utf-8",
        },
    )
    array_body = assert_problem(
        array, status=422, code="CHANNEL_INBOUND_INPUT_INVALID"
    )
    assert array_body["details"][0]["field"] == "body"
    assert array_body["details"][0]["code"] == FIELD_VALUE_INVALID

    form = client.post(
        "/hooks/shapes",
        content=b"order_id=Ada&count=2&extra=1",
        headers={
            "X-Hook-Token": _SECRET,
            "content-type": "application/x-www-form-urlencoded",
        },
    )
    assert_problem(form, status=422, code="CHANNEL_INBOUND_INPUT_INVALID")

    loose_id = _token(client, name="X-Loose-Token")
    loose = _live(client, "Loose", "loose", loose_id)
    xml = b"<event>1</event>"
    raw = client.post(
        "/hooks/loose",
        content=xml,
        headers={"X-Loose-Token": _SECRET, "content-type": "application/xml"},
    )
    assert raw.status_code == 200, raw.text
    binary = client.post(
        "/hooks/loose",
        content=b"\xff\xfe",
        headers={"X-Loose-Token": _SECRET, "content-type": "application/octet-stream"},
    )
    assert binary.status_code == 200, binary.text
    runs = _runs(client, loose)
    assert runs["total"] == 2
    outputs = [
        _trigger_output(client, loose, item["job_id"]) for item in runs["items"]
    ]
    assert {item["body"] for item in outputs} == {None}
    assert {item["raw_body"] for item in outputs} == {None, xml.decode("utf-8")}
    assert _runs(client, channel_id)["total"] == 0


def test_immediate_call_creates_one_inbound_run(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Ack",
        "ack",
        credential_id,
        input=[{"name": "order_id", "type": "string", "required": True}],
        event_id={"from": "body", "key": "meta.id"},
        response={
            "mode": "immediate",
            "status": 202,
            "content_type": "text/plain",
            "headers": {"X-Ack": "yes"},
            "body": {"kind": "static", "text": "acked"},
        },
    )
    raw = b'{"order_id":"a","meta":{"id":"evt-9"},"extra":1}'
    clock = FixedClock(_WHEN)
    set_clock(clock)
    try:
        response = _without_session(
            client,
            lambda: client.post(
                "/hooks/ack",
                content=raw,
                headers={
                    "content-type": "application/json; charset=utf-8",
                    "X-Hook-Token": _SECRET,
                    "Authorization": "Bearer other",
                    "Cookie": "sid=1",
                },
            ),
        )
        clock.advance(timedelta(seconds=1))
        again = _without_session(
            client,
            lambda: client.post(
                "/hooks/ack",
                content=raw,
                headers={
                    "content-type": "application/json",
                    "X-Hook-Token": _SECRET,
                },
            ),
        )
    finally:
        reset_clock()
    assert response.status_code == 202, response.text
    assert response.text == "acked"
    assert response.headers["content-type"].split(";")[0] == "text/plain"
    assert response.headers["x-ack"] == "yes"
    assert again.status_code == 202, again.text
    assert again.text == "acked"
    assert again.headers["x-ack"] == "yes"
    runs = _runs(client, channel_id)
    assert runs["total"] == 1
    page = _rejections(client, channel_id)
    assert page["total"] == 0
    assert page["hit_count"] == 1
    first = next(
        item
        for item in runs["items"]
        if _trigger_output(client, channel_id, item["job_id"])["received_at"]
        == format_instant(_WHEN)
    )
    assert first["target"] == "published"
    assert first["trigger_kind"] == "inbound"
    assert first["trigger_ref"] == "ack"
    job = client.get(f"/jobs/{first['job_id']}")
    assert job.status_code == 200, job.text
    payload = job.json()["job"]
    assert payload["kind"] == "channel_run"
    assert payload["trigger_kind"] == "inbound"
    assert payload["trigger_ref"] == "ack"
    assert payload["input"]["target"] == "published"
    assert "pin_version" not in payload["input"]
    assert "version" not in payload["input"]
    assert "x-hook-token" not in payload["input"]["request"]["headers"]
    output = _trigger_output(client, channel_id, first["job_id"])
    assert output["method"] == "POST"
    assert output["body"] == {"order_id": "a", "meta": {"id": "evt-9"}, "extra": 1}
    assert output["raw_body"] == raw.decode("utf-8")
    assert output["event_id"] == "evt-9"
    assert output["query"] == {}
    assert output["received_at"] == format_instant(_WHEN)
    assert "x-hook-token" not in output["headers"]
    assert output["headers"]["authorization"] == "Bearer other"
    assert "sid=1" in output["headers"]["cookie"]
    stored = get_run_store().get_run(first["job_id"])
    assert stored is not None and stored.context is not None
    assert stored.context["run"]["triggered_by"] == {
        "id": "usr_system",
        "name": "System",
    }
    assert stored.context["run"]["trigger_kind"] == "inbound"


def test_immediate_echo_uses_query_or_body_and_allows_get(client: TestClient) -> None:
    credential_id = _token(client, location="query", name="access_token")
    channel_id = _live(
        client,
        "Echo",
        "echo",
        credential_id,
        allow_get=True,
        response={
            "mode": "immediate",
            "body": {"kind": "echo", "from": "query", "key": "echostr"},
        },
    )
    echoed = client.get(
        "/hooks/echo", params={"access_token": _SECRET, "echostr": "ping"}
    )
    assert echoed.status_code == 200, echoed.text
    assert echoed.text == "ping"
    assert echoed.headers["content-type"].split(";")[0] == "application/json"
    missing = client.get("/hooks/echo", params={"access_token": _SECRET})
    assert missing.status_code == 200, missing.text
    assert missing.content == b""
    posted = client.post(
        "/hooks/echo",
        params={"access_token": _SECRET},
        json={"echostr": "nope"},
    )
    assert posted.status_code == 200, posted.text
    assert posted.content == b""
    outputs = [
        _trigger_output(client, channel_id, item["job_id"])
        for item in _runs(client, channel_id)["items"]
    ]
    matched = next(item for item in outputs if item["query"].get("echostr") == "ping")
    assert matched["method"] == "GET"
    assert matched["query"] == {"echostr": "ping"}

    body_id = _token(client, name="X-Body-Token")
    _live(
        client,
        "Echo body",
        "echo-body",
        body_id,
        response={
            "mode": "immediate",
            "content_type": "text/plain",
            "body": {"kind": "echo", "from": "body", "key": "challenge.value"},
        },
    )
    nested = client.post(
        "/hooks/echo-body",
        json={"challenge": {"value": "handshake"}},
        headers={"X-Body-Token": _SECRET},
    )
    assert nested.status_code == 200, nested.text
    assert nested.text == "handshake"
    assert nested.headers["content-type"].split(";")[0] == "text/plain"


def test_rejection_list_is_newest_first_and_hides_accepted_calls(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "List", "listed", credential_id)
    clock = FixedClock(_WHEN)
    set_clock(clock)
    try:
        first = client.post("/hooks/listed", json={})
        clock.advance(timedelta(seconds=2))
        second = client.post("/hooks/listed", json={})
        accepted = client.post(
            "/hooks/listed",
            json={},
            headers={"X-Hook-Token": _SECRET},
        )
    finally:
        reset_clock()
    assert first.status_code == 401
    assert second.status_code == 401
    assert accepted.status_code == 200, accepted.text
    page = _rejections(client, channel_id, limit=1, offset=0)
    assert page["total"] == 2
    assert page["limit"] == 1
    assert page["offset"] == 0
    assert len(page["items"]) == 1
    assert page["hit_count"] == 0
    assert page["items"][0]["received_at"] == format_instant(_WHEN + timedelta(seconds=2))
    older = _rejections(client, channel_id, limit=1, offset=1)
    assert older["items"][0]["received_at"] == format_instant(_WHEN)
    assert _runs(client, channel_id)["total"] == 1


def test_rejection_list_requires_channel_read(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(client, "Guarded", "guarded", credential_id)
    operator = get_role_store().get_by_key("operator")
    assert operator is not None
    get_user_store().create_user(
        account="op",
        display_name="Op",
        password_hash=hash_password("secret"),
        role_ids=(operator.id,),
        status="active",
    )
    anon = client.get(f"/channels/{channel_id}/inbound-rejections")
    # The fixture client is signed in; a fresh client is not.
    with TestClient(app) as fresh:
        anonymous = fresh.get(f"/channels/{channel_id}/inbound-rejections")
        _login(fresh, "op", "secret")
        forbidden = fresh.get(f"/channels/{channel_id}/inbound-rejections")
    assert_problem(anonymous, status=401, code="AUTH_UNAUTHENTICATED")
    assert_problem(forbidden, status=403, code="AUTH_FORBIDDEN")
    assert anon.status_code == 200


def test_respond_node_answers_with_the_first_respond(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "Wait",
        _graph(
            _node(
                credential_id,
                "wait",
                response={
                    "mode": "respond_node",
                    "wait_sec": 5,
                    "fallback": {"status": 503, "body": "fallback-text"},
                },
            ),
            _respond(
                status="201",
                content_type="text/plain",
                headers={"X-Trace": "abc"},
                body='"from-respond"',
            ),
            _after(),
            edges=[
                _edge("ed_reply", "nd_hook", "nd_reply"),
                _edge("ed_after", "nd_reply", "nd_after"),
            ],
        ),
    )
    response = client.post(
        "/hooks/wait",
        json={"n": 1},
        headers={"X-Hook-Token": _SECRET},
    )
    assert response.status_code == 201, response.text
    assert response.text == "from-respond"
    assert response.headers["content-type"].split(";")[0] == "text/plain"
    assert response.headers["x-trace"] == "abc"
    assert _rejections(client, channel_id)["total"] == 0
    job_id = _only_job(client, channel_id)
    detail = client.get(f"/channels/{channel_id}/runs/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["run"]["status"] == "succeeded"
    assert _outputs_for(client, channel_id, job_id, "nd_reply") == [
        {
            "status": 201,
            "headers": {"X-Trace": "abc", "Content-Type": "text/plain"},
            "body": "from-respond",
            "delivered": True,
        }
    ]
    assert _outputs_for(client, channel_id, job_id, "nd_after") == [{"done": True}]


def test_respond_sends_a_string_as_text_and_other_json_as_json(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    _publish(
        client,
        "String body",
        _respond_graph(
            credential_id,
            "string-body",
            status="200",
            content_type="application/json",
            body='"hello"',
        ),
    )
    text = _hook(client, "string-body")
    assert text.status_code == 200, text.text
    assert text.text == "hello"
    assert text.headers["content-type"].split(";")[0] == "application/json"

    _publish(
        client,
        "Object body",
        _respond_graph(
            credential_id,
            "object-body",
            status="200",
            content_type="text/plain",
            body='{"n":1}',
        ),
    )
    obj = _hook(client, "object-body")
    assert obj.status_code == 200, obj.text
    assert obj.text == '{"n":1}'
    assert obj.headers["content-type"].split(";")[0] == "text/plain"

    _publish(
        client,
        "False body",
        _respond_graph(
            credential_id,
            "false-body",
            status="200",
            content_type="application/json",
            body="false",
        ),
    )
    false_body = _hook(client, "false-body")
    assert false_body.status_code == 200, false_body.text
    assert false_body.text == "false"

    _publish(
        client,
        "Null body",
        _respond_graph(
            credential_id,
            "null-body",
            status="200",
            content_type="application/json",
            body="null",
        ),
    )
    null_body = _hook(client, "null-body")
    assert null_body.status_code == 200, null_body.text
    assert null_body.text == "null"

    _publish(
        client,
        "Array body",
        _respond_graph(
            credential_id,
            "array-body",
            status="200",
            content_type="application/json",
            body="[1,true]",
        ),
    )
    array_body = _hook(client, "array-body")
    assert array_body.status_code == 200, array_body.text
    assert array_body.text == "[1,true]"


def test_a_later_respond_inside_a_for_does_not_change_the_response(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    again = {
        "id": "nd_again",
        "ref": "again",
        "type": "action.respond",
        "name": "Again",
        "execution_order": 80,
        "config": {
            "status": "202",
            "content_type": "text/plain",
            "body": '"second"',
        },
        "on_error": "stop",
        "retry": None,
        "parent": "nd_walk",
    }
    channel_id = _publish(
        client,
        "Twice",
        _graph(
            _node(
                credential_id,
                "twice",
                response={"mode": "respond_node", "wait_sec": 5},
            ),
            _respond(
                status="201",
                content_type="text/plain",
                headers={"X-Trace": "one"},
                body='"first"',
            ),
            {
                "id": "nd_walk",
                "ref": "walk",
                "type": "volume.for",
                "name": "Walk",
                "execution_order": 80,
                "config": {"items": "[1, 2]"},
                "on_error": "stop",
                "retry": None,
            },
            again,
            _after(),
            edges=[
                _edge("ed_reply", "nd_hook", "nd_reply"),
                _edge("ed_walk", "nd_reply", "nd_walk"),
                _edge("ed_each", "nd_walk", "nd_again", source_port="each"),
                _edge("ed_done", "nd_walk", "nd_after", source_port="done"),
            ],
        ),
    )
    response = _hook(client, "twice")
    assert response.status_code == 201, response.text
    assert response.text == "first"
    assert response.headers["x-trace"] == "one"
    job_id = _only_job(client, channel_id)
    assert _outputs_for(client, channel_id, job_id, "nd_reply") == [
        {
            "status": 201,
            "headers": {"X-Trace": "one", "Content-Type": "text/plain"},
            "body": "first",
            "delivered": True,
        }
    ]
    assert _outputs_for(client, channel_id, job_id, "nd_again") == [
        {
            "status": 202,
            "headers": {"Content-Type": "text/plain"},
            "body": "second",
            "delivered": False,
        },
        {
            "status": 202,
            "headers": {"Content-Type": "text/plain"},
            "body": "second",
            "delivered": False,
        },
    ]
    assert _outputs_for(client, channel_id, job_id, "nd_after") == [{"done": True}]


def test_a_respond_after_the_wait_returns_the_fallback(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "Late",
        _late_graph(credential_id, "late", {"body": "fallback-text"}),
    )
    response = client.post(
        "/hooks/late",
        json={},
        headers={"X-Hook-Token": _SECRET},
    )
    assert response.status_code == 503, response.text
    assert response.text == "fallback-text"
    assert response.headers["content-type"].split(";")[0] == "text/plain"
    assert "late" not in response.text
    assert _rejections(client, channel_id)["total"] == 0
    job_id = _only_job(client, channel_id)
    detail = client.get(f"/channels/{channel_id}/runs/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["run"]["status"] == "succeeded"
    assert _outputs_for(client, channel_id, job_id, "nd_reply") == [
        {
            "status": 200,
            "headers": {"Content-Type": "text/plain"},
            "body": "late",
            "delivered": False,
        }
    ]
    assert _outputs_for(client, channel_id, job_id, "nd_after") == [{"done": True}]

    chosen_id = _publish(
        client,
        "Late status",
        _late_graph(
            credential_id,
            "late-status",
            {"status": 429, "body": "retry-later"},
        ),
    )
    chosen = client.post(
        "/hooks/late-status",
        json={},
        headers={"X-Hook-Token": _SECRET},
    )
    assert chosen.status_code == 429, chosen.text
    assert chosen.text == "retry-later"
    chosen_job = _only_job(client, chosen_id)
    assert _outputs_for(client, chosen_id, chosen_job, "nd_reply")[0]["delivered"] is False


def test_rejection_retention_parameter_and_purge(client: TestClient) -> None:
    catalog = client.get("/settings")
    assert catalog.status_code == 200, catalog.text
    item = next(
        row
        for row in catalog.json()["parameters"]
        if row["key"] == "inbound_rejection_retention_days"
    )
    assert item["value"] == 7
    assert item["seed"] == 7
    assert item["constraint"]["minimum"] == 1
    assert item["constraint"]["maximum"] == 3650
    assert item["group"] == "data_channel"
    assert item["operator_action_required"] is False
    assert item["label_key"] == "settings.parameter.inbound_rejection_retention_days.label"

    from backend.worker.schedules import get_schedule_store

    row = get_schedule_store().get_by_key("channel_inbound_rejection_retention")
    assert row is not None
    assert row.hidden is True
    assert row.store_only is True
    assert row.locked is True
    assert row.undeletable is True
    assert row.enabled is True
    assert row.interval_seconds == 3600
    assert row.task_name == "backend.channel.tasks.purge_inbound_rejections"

    credential_id = _token(client)
    channel_id = _live(client, "Aged", "aged", credential_id)
    start = row.next_run_at
    clock = FixedClock(start)
    set_clock(clock)
    try:
        assert client.post("/hooks/aged").status_code == 401
        clock.advance(timedelta(days=2))
        assert client.post("/hooks/aged").status_code == 401
        clock.set(start + timedelta(days=8))
        from backend.channel.tasks import purge_inbound_rejections

        deleted = purge_inbound_rejections()
    finally:
        reset_clock()
    assert deleted == {"status": "processed", "result": {"deleted": 1}}
    page = _rejections(client, channel_id)
    assert page["total"] == 1
    assert page["items"][0]["received_at"] == format_instant(start + timedelta(days=2))


def test_immediate_repeat_returns_the_first_response_without_a_new_run(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Dedup",
        "dedup",
        credential_id,
        event_id={"from": "body", "key": "meta.id"},
        response={
            "mode": "immediate",
            "status": 202,
            "content_type": "text/plain",
            "headers": {"X-Trace": "one"},
            "body": {"kind": "static", "text": "accepted"},
        },
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.post(
        "/hooks/dedup", json={"meta": {"id": "evt-1"}}, headers=headers
    )
    assert first.status_code == 202, first.text
    assert first.text == "accepted"
    assert first.headers["x-trace"] == "one"
    assert first.headers["content-type"].split(";")[0] == "text/plain"
    again = client.post(
        "/hooks/dedup",
        json={"meta": {"id": "evt-1"}, "other": True},
        headers=headers,
    )
    assert again.status_code == 202, again.text
    assert again.text == "accepted"
    assert again.headers["x-trace"] == "one"
    assert _runs(client, channel_id)["total"] == 1
    page = _rejections(client, channel_id)
    assert page["total"] == 0
    assert page["items"] == []
    assert page["hit_count"] == 1
    other = client.post(
        "/hooks/dedup", json={"meta": {"id": "evt-2"}}, headers=headers
    )
    assert other.status_code == 202, other.text
    assert other.text == "accepted"
    assert _runs(client, channel_id)["total"] == 2
    assert _rejections(client, channel_id)["hit_count"] == 1


def test_without_an_event_id_location_every_call_starts_a_run(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Open",
        "open",
        credential_id,
        response={"mode": "immediate", "body": {"kind": "static", "text": "ok"}},
    )
    headers = {"X-Hook-Token": _SECRET}
    assert client.post("/hooks/open", json={"id": "same"}, headers=headers).status_code == 200
    assert client.post("/hooks/open", json={"id": "same"}, headers=headers).status_code == 200
    assert _runs(client, channel_id)["total"] == 2
    assert _rejections(client, channel_id)["hit_count"] == 0
    assert _rejections(client, channel_id)["total"] == 0


def test_a_missing_event_id_value_does_not_deduplicate(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Blank",
        "blank",
        credential_id,
        event_id={"from": "body", "key": "meta.id"},
        response={"mode": "immediate", "body": {"kind": "static", "text": "ok"}},
    )
    headers = {"X-Hook-Token": _SECRET}
    assert client.post("/hooks/blank", json={}, headers=headers).status_code == 200
    assert client.post("/hooks/blank", json={}, headers=headers).status_code == 200
    assert _runs(client, channel_id)["total"] == 2


def test_query_event_id_replays_the_first_response(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Query id",
        "qid",
        credential_id,
        allow_get=True,
        event_id={"from": "query", "key": "event_id"},
        response={
            "mode": "immediate",
            "content_type": "text/plain",
            "body": {"kind": "static", "text": "from-query"},
        },
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.get("/hooks/qid", params={"event_id": "evt-q"}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.text == "from-query"
    again = client.get(
        "/hooks/qid", params={"event_id": "evt-q", "extra": "1"}, headers=headers
    )
    assert again.status_code == 200, again.text
    assert again.text == "from-query"
    assert _runs(client, channel_id)["total"] == 1
    assert _rejections(client, channel_id)["hit_count"] == 1
    assert _rejections(client, channel_id)["total"] == 0


def test_header_event_id_match_is_case_insensitive(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Header id",
        "hid",
        credential_id,
        event_id={"from": "header", "key": "X-Event-Id"},
        response={"mode": "immediate", "body": {"kind": "static", "text": "from-header"}},
    )
    first = client.post(
        "/hooks/hid",
        json={},
        headers={"X-Hook-Token": _SECRET, "X-Event-Id": "evt-h"},
    )
    assert first.status_code == 200, first.text
    again = client.post(
        "/hooks/hid",
        json={"changed": True},
        headers={"X-Hook-Token": _SECRET, "x-event-id": "evt-h"},
    )
    assert again.status_code == 200, again.text
    assert again.text == "from-header"
    assert _runs(client, channel_id)["total"] == 1


def test_a_second_respond_does_not_replace_the_replay(client: TestClient) -> None:
    credential_id = _token(client)
    again = {
        "id": "nd_again",
        "ref": "again",
        "type": "action.respond",
        "name": "Again",
        "execution_order": 0,
        "config": {"status": "202", "content_type": "text/plain", "body": '"second"'},
        "on_error": "stop",
        "retry": None,
    }
    channel_id = _publish(
        client,
        "First wins",
        _graph(
            _node(
                credential_id,
                "first-wins",
                event_id={"from": "body", "key": "id"},
                response={"mode": "respond_node", "wait_sec": 5},
            ),
            _respond(status="201", content_type="text/plain", body='"first"'),
            again,
            edges=[
                _edge("ed_reply", "nd_hook", "nd_reply"),
                _edge("ed_again", "nd_reply", "nd_again"),
            ],
        ),
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.post("/hooks/first-wins", json={"id": "evt-r"}, headers=headers)
    assert first.status_code == 201, first.text
    assert first.text == "first"
    replay = client.post("/hooks/first-wins", json={"id": "evt-r"}, headers=headers)
    assert replay.status_code == 201, replay.text
    assert replay.text == "first"
    assert _runs(client, channel_id)["total"] == 1
    assert _rejections(client, channel_id)["total"] == 0
    assert _rejections(client, channel_id)["hit_count"] == 1
    job_id = _only_job(client, channel_id)
    assert _outputs_for(client, channel_id, job_id, "nd_again") == [
        {
            "status": 202,
            "headers": {"Content-Type": "text/plain"},
            "body": "second",
            "delivered": False,
        }
    ]


def test_respond_after_fallback_becomes_the_replay_and_fallback_is_not_stored(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "After fallback",
        _graph(
            _node(
                credential_id,
                "after-fallback",
                event_id={"from": "body", "key": "id"},
                response={
                    "mode": "respond_node",
                    "wait_sec": 1,
                    "fallback": {"status": 503, "body": "fallback-text"},
                },
            ),
            _pause_node(wait_sec=2),
            _respond(status="200", content_type="text/plain", body='"from-respond"'),
            edges=[
                _edge("ed_delay", "nd_hook", "nd_delay"),
                _edge("ed_reply", "nd_delay", "nd_reply"),
            ],
        ),
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.post(
        "/hooks/after-fallback", json={"id": "evt-f"}, headers=headers
    )
    assert first.status_code == 503, first.text
    assert first.text == "fallback-text"
    assert first.headers["content-type"].split(";")[0] == "text/plain"
    job_id = _only_job(client, channel_id)
    answered = _outputs_for(client, channel_id, job_id, "nd_reply")[0]
    assert answered["delivered"] is False
    assert answered["body"] == "from-respond"
    replay = client.post(
        "/hooks/after-fallback", json={"id": "evt-f"}, headers=headers
    )
    assert replay.status_code == 200, replay.text
    assert replay.text == "from-respond"
    assert replay.headers["content-type"].split(";")[0] == "text/plain"
    assert _runs(client, channel_id)["total"] == 1
    assert _rejections(client, channel_id)["total"] == 0
    assert _rejections(client, channel_id)["hit_count"] == 1


def test_repeat_while_the_run_is_in_flight_is_duplicate_not_a_second_run(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "In flight",
        _graph(
            _node(
                credential_id,
                "inflight",
                event_id={"from": "header", "key": "X-Event-Id"},
                response={
                    "mode": "respond_node",
                    "wait_sec": 1,
                    "fallback": {"status": 503, "body": "fallback-text"},
                },
            ),
            _pause_node(wait_sec=4),
            _respond(status="200", content_type="text/plain", body='"from-respond"'),
            edges=[
                _edge("ed_delay", "nd_hook", "nd_delay"),
                _edge("ed_reply", "nd_delay", "nd_reply"),
            ],
        ),
    )
    headers = {"X-Hook-Token": _SECRET, "X-Event-Id": "evt-live"}
    thread, box = _call_in_thread(
        lambda: TestClient(app).post("/hooks/inflight", json={}, headers=headers)
    )
    try:
        _wait_running(client, channel_id)
        time.sleep(1.3)
        repeat = client.post("/hooks/inflight", json={"later": True}, headers=headers)
        body = assert_problem(repeat, status=503, code=CODE_HTTP_ERROR)
        _no_details(body)
        assert repeat.headers["retry-after"] == "5"
        assert _runs(client, channel_id)["total"] == 1
        page = _rejections(client, channel_id)
        assert page["total"] == 1
        assert page["items"][0]["reason"] == "duplicate_in_flight"
        assert page["hit_count"] == 0
        assert "later" in (page["items"][0]["body"] or "")
    finally:
        thread.join(timeout=20)
    _raise_box(box)
    first = box["response"]
    assert first.status_code == 503, first.text
    assert first.text == "fallback-text"
    job_id = _only_job(client, channel_id)
    assert _outputs_for(client, channel_id, job_id, "nd_reply")[0]["delivered"] is False
    replay = client.post(
        "/hooks/inflight",
        json={},
        headers={"X-Hook-Token": _SECRET, "x-event-id": "evt-live"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.text == "from-respond"
    assert _runs(client, channel_id)["total"] == 1
    assert _rejections(client, channel_id)["hit_count"] == 1


def test_a_run_that_never_responds_releases_the_event_id(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "No reply",
        _graph(
            _node(
                credential_id,
                "no-reply",
                event_id={"from": "body", "key": "id"},
                response={
                    "mode": "respond_node",
                    "wait_sec": 1,
                    "fallback": {"body": "fallback-text"},
                },
            ),
            _stop_node(),
            _respond(status="200", content_type="text/plain", body='"never"'),
            edges=[
                _edge("ed_stop", "nd_hook", "nd_stop"),
                _edge("ed_reply", "nd_stop", "nd_reply"),
            ],
        ),
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.post("/hooks/no-reply", json={"id": "evt-n"}, headers=headers)
    assert first.status_code == 503, first.text
    assert first.text == "fallback-text"
    assert _runs(client, channel_id)["total"] == 1
    second = client.post("/hooks/no-reply", json={"id": "evt-n"}, headers=headers)
    assert second.status_code == 503, second.text
    assert second.text == "fallback-text"
    assert _runs(client, channel_id)["total"] == 2
    assert _rejections(client, channel_id)["total"] == 0
    assert _rejections(client, channel_id)["hit_count"] == 0


def test_in_flight_cap_returns_busy_and_ignores_other_trigger_kinds(
    client: TestClient,
) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "Capped",
        _graph(
            _node(
                credential_id,
                "capped",
                max_in_flight=1,
                event_id={"from": "body", "key": "id"},
                response={
                    "mode": "immediate",
                    "content_type": "text/plain",
                    "body": {"kind": "static", "text": "ok"},
                },
            ),
            _pause_node(wait_sec=4),
            edges=[_edge("ed_delay", "nd_hook", "nd_delay")],
        ),
    )
    other_id = _live(
        client,
        "Other path",
        "other-path",
        credential_id,
        max_in_flight=1,
        response={
            "mode": "immediate",
            "content_type": "text/plain",
            "body": {"kind": "static", "text": "other"},
        },
    )
    headers = {"X-Hook-Token": _SECRET}
    thread, box = _call_in_thread(
        lambda: TestClient(app).post(
            "/hooks/capped", json={"id": "evt-1"}, headers=headers
        )
    )
    try:
        _wait_running(client, channel_id)
        busy = client.post(
            "/hooks/capped", json={"id": "evt-2"}, headers=headers
        )
        body = assert_problem(busy, status=503, code="CHANNEL_INBOUND_BUSY")
        _no_details(body)
        assert busy.headers["retry-after"] == "5"
        assert busy.headers["content-type"].startswith("application/problem+json")
        assert _runs(client, channel_id)["total"] == 1
        page = _rejections(client, channel_id)
        assert page["total"] == 1
        assert page["items"][0]["reason"] == "busy"
        assert page["hit_count"] == 0
        other = client.post("/hooks/other-path", json={}, headers=headers)
        assert other.status_code == 200, other.text
        assert other.text == "other"
        assert _runs(client, other_id)["total"] == 1
    finally:
        thread.join(timeout=20)
    _raise_box(box)
    assert box["response"].status_code == 200, box["response"].text
    assert box["response"].text == "ok"
    _wait_finished(channel_id, 1)
    freed = client.post("/hooks/capped", json={"id": "evt-2"}, headers=headers)
    assert freed.status_code == 200, freed.text
    assert freed.text == "ok"
    assert _runs(client, channel_id)["total"] == 2

    _wait_finished(channel_id, 2)
    user_thread, user_box = _call_in_thread(
        lambda: _posted_run(channel_id)
    )
    try:
        _wait_running(client, channel_id)
        alongside = client.post("/hooks/capped", json={"beside": True}, headers=headers)
        assert alongside.status_code == 200, alongside.text
    finally:
        user_thread.join(timeout=20)
    _raise_box(user_box)
    assert _rejections(client, channel_id)["total"] == 1


def test_a_replay_is_served_before_the_in_flight_cap(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _publish(
        client,
        "Replay first",
        _graph(
            _node(
                credential_id,
                "replay-first",
                max_in_flight=1,
                event_id={"from": "body", "key": "id"},
                response={
                    "mode": "immediate",
                    "content_type": "text/plain",
                    "body": {"kind": "echo", "from": "body", "key": "id"},
                },
            ),
            _pause_node(wait_sec=4),
            edges=[_edge("ed_delay", "nd_hook", "nd_delay")],
        ),
    )
    headers = {"X-Hook-Token": _SECRET}
    first = client.post("/hooks/replay-first", json={"id": "evt-a"}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.text == "evt-a"
    _wait_finished(channel_id, 1)
    thread, box = _call_in_thread(
        lambda: TestClient(app).post(
            "/hooks/replay-first", json={"id": "evt-b"}, headers=headers
        )
    )
    try:
        _wait_running(client, channel_id)
        replay = client.post(
            "/hooks/replay-first", json={"id": "evt-a"}, headers=headers
        )
        assert replay.status_code == 200, replay.text
        assert replay.text == "evt-a"
        assert _runs(client, channel_id)["total"] == 2
        assert _rejections(client, channel_id)["hit_count"] == 1
        assert _rejections(client, channel_id)["total"] == 0
    finally:
        thread.join(timeout=20)
    _raise_box(box)


def test_discarding_a_run_keeps_the_answered_dedup_record(client: TestClient) -> None:
    credential_id = _token(client)
    graph = _graph(
        _node(
            credential_id,
            "kept-answer",
            event_id={"from": "body", "key": "id"},
            response={
                "mode": "immediate",
                "content_type": "text/plain",
                "body": {"kind": "static", "text": "kept"},
            },
        )
    )
    graph["settings"]["keep_succeeded_runs"] = False
    channel_id = _publish(client, "Kept answer", graph)
    headers = {"X-Hook-Token": _SECRET}
    first = client.post("/hooks/kept-answer", json={"id": "evt-k"}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.text == "kept"
    _wait_finished(channel_id, 0)
    assert _runs(client, channel_id)["total"] == 0
    replay = client.post("/hooks/kept-answer", json={"id": "evt-k"}, headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.text == "kept"
    assert _runs(client, channel_id)["total"] == 0
    assert _rejections(client, channel_id)["hit_count"] == 1
    assert _rejections(client, channel_id)["total"] == 0


def test_expired_dedup_records_are_purged_without_clearing_the_hit_count(
    client: TestClient,
) -> None:
    from backend.worker.schedules import get_schedule_store

    row = get_schedule_store().get_by_key("channel_inbound_dedup_retention")
    assert row is not None
    assert row.hidden is True
    assert row.store_only is True
    assert row.locked is True
    assert row.undeletable is True
    assert row.enabled is True
    assert row.interval_seconds == 3600
    assert row.task_name == "backend.channel.tasks.purge_inbound_dedup"

    credential_id = _token(client)
    channel_id = _live(
        client,
        "Window",
        "window",
        credential_id,
        event_id={"from": "body", "key": "id"},
        dedup_window_sec=60,
        response={
            "mode": "immediate",
            "content_type": "text/plain",
            "body": {"kind": "static", "text": "windowed"},
        },
    )
    headers = {"X-Hook-Token": _SECRET}
    clock = FixedClock(row.next_run_at)
    set_clock(clock)
    try:
        first = client.post("/hooks/window", json={"id": "evt-w"}, headers=headers)
        assert first.status_code == 200, first.text
        clock.advance(timedelta(seconds=59))
        replay = client.post("/hooks/window", json={"id": "evt-w"}, headers=headers)
        assert replay.status_code == 200, replay.text
        assert replay.text == "windowed"
        assert _runs(client, channel_id)["total"] == 1
        clock.advance(timedelta(seconds=2))
        from backend.channel.tasks import purge_inbound_dedup

        deleted = purge_inbound_dedup()
        renewed = client.post("/hooks/window", json={"id": "evt-w"}, headers=headers)
    finally:
        reset_clock()
    assert deleted == {"status": "processed", "result": {"deleted": 1}}
    assert renewed.status_code == 200, renewed.text
    assert _runs(client, channel_id)["total"] == 2
    assert _rejections(client, channel_id)["hit_count"] == 1
    assert _rejections(client, channel_id)["total"] == 0


def _pause_node(*, wait_sec: int) -> dict:
    return {
        "id": "nd_delay",
        "ref": "delay",
        "type": "transform.code",
        "name": "Delay",
        "execution_order": 0,
        "config": {"code": "raise RuntimeError('pause')", "timeout_sec": 30},
        "on_error": "continue",
        "retry": {"max_tries": 2, "wait_sec": wait_sec},
    }


def _stop_node() -> dict:
    return {
        "id": "nd_stop",
        "ref": "stop",
        "type": "transform.code",
        "name": "Stop",
        "execution_order": 0,
        "config": {"code": "raise RuntimeError('stop')", "timeout_sec": 30},
        "on_error": "stop",
        "retry": None,
    }


def _call_in_thread(call: Callable[[], object]) -> tuple[threading.Thread, dict]:
    box: dict = {}

    def run() -> None:
        try:
            box["response"] = call()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, box


def _raise_box(box: dict) -> None:
    if "error" in box:
        raise box["error"]


def _wait_running(client: TestClient, channel_id: str) -> None:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        items = _runs(client, channel_id)["items"]
        if any(item["status"] == "running" for item in items):
            return
        time.sleep(0.05)
    raise AssertionError("inbound run did not stay in flight")


def _posted_run(channel_id: str) -> object:
    other = TestClient(app)
    _login(other, "admin", "secret")
    return other.post(f"/channels/{channel_id}/runs", json={"target": "published"})


def _trigger_output(client: TestClient, channel_id: str, job_id: str) -> dict:
    from backend.jobs.store import TERMINAL, get_job_store

    deadline = time.monotonic() + 5
    while get_job_store().get(job_id).status not in TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    response = client.get(f"/channels/{channel_id}/runs/{job_id}/executions/1/output")
    assert response.status_code == 200, response.text
    return response.json()["value"]


def test_inbound_retries_and_reruns_inherit_request(client: TestClient) -> None:
    from backend.jobs.store import get_job_store

    graph = _late_graph(_token(client), "retry-check", {})
    graph["nodes"][0]["config"].update(
        sample_request={"body": {"src": "sample"}},
        event_id={"from": "body", "key": "src"},
    )
    graph["nodes"][1].update(retry=None, on_error="stop")
    graph["settings"]["run_retry_limit"] = 2
    channel = _publish(client, "Retry Check", graph)
    reply = client.post(
        "/hooks/retry-check", json={"src": "live"}, headers={"X-Hook-Token": _SECRET}
    )
    assert reply.status_code == 503
    original = get_job_store().list(trigger_kind="inbound")[0][0]
    _wait_finished(channel, 3)
    rerun = client.post(f"/channels/{channel}/runs/{original.id}/rerun")
    assert rerun.status_code == 202
    jobs = _wait_finished(channel, 6)
    for job in jobs:
        assert _outputs_for(client, channel, job.id, "nd_hook") == [
            original.input["request"]
        ]
        if job.id != original.id:
            assert "request" not in job.input


def _wait_finished(channel_id: str, count: int):
    from backend.jobs.store import TERMINAL, get_job_store

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        jobs = [
            j
            for j in get_job_store().list(kind="channel_run")[0]
            if j.input.get("channel_id") == channel_id
        ]
        if len(jobs) == count and all(j.status in TERMINAL for j in jobs):
            return jobs
        time.sleep(0.01)
    pytest.fail(f"Expected {count} completed runs for {channel_id}")


def test_wait_does_not_block_same_loop_or_extend_for_dispatch(
    client: TestClient,
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    graph = _respond_graph(_token(client), "blocked")
    graph["nodes"][0]["config"]["response"]["wait_sec"] = 1
    _publish(client, "Block dispatch", graph)
    started, release = threading.Event(), threading.Event()

    def delayed(job_id):
        started.set()
        release.wait(5)

    previous = set_dispatcher(delayed)
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(_hook, client, "blocked")
            assert started.wait(2)
            assert (
                pool.submit(client.get, "/readyz").result(timeout=1).status_code == 200
            )
            assert first.result(timeout=2).status_code == 503
        finally:
            release.set()
            set_dispatcher(previous)


def test_sweep_at_job_creation_sees_run_and_wait(client, monkeypatch):
    from backend.channel import channel_run
    from backend.jobs.admission import sweep_admitted_jobs

    graph = _respond_graph(_token(client), "early")
    graph["nodes"][0]["config"]["event_id"] = {"from": "body", "key": "key"}
    channel = _publish(client, "Sweep", graph)
    create = channel_run.create_queued_job

    def create_then_sweep(**kwargs):
        job = create(**kwargs)
        assert sweep_admitted_jobs() == 1
        return job

    monkeypatch.setattr(channel_run, "create_queued_job", create_then_sweep)
    for _ in range(2):
        reply = client.post(
            "/hooks/early", json={"key": "same"}, headers={"X-Hook-Token": _SECRET}
        )
        assert reply.status_code == 200
    assert _runs(client, channel)["total"] == 1
    assert _rejections(client, channel)["hit_count"] == 1


def test_hour_and_path_are_checked_across_upload(client, monkeypatch):
    from backend.channel import inbound_http
    from backend.channel.inbound_paths import get_inbound_path_store
    from backend.channel.stats_store import get_stats_store

    channel = _live(client, "Arrival", "arrival", _token(client))
    clock = FixedClock(_WHEN - timedelta(seconds=1))
    set_clock(clock)
    read = inbound_http._read_admitted

    async def upload(request):
        clock.advance(timedelta(seconds=2))
        return await read(request)

    monkeypatch.setattr(inbound_http, "_read_admitted", upload)
    assert _hook(client, "arrival").status_code == 200
    _wait_finished(channel, 1)
    stats = get_stats_store()
    assert not stats.read_slices(
        channel_ids=frozenset({channel}), since=_WHEN, bucket="hour"
    ).inbound
    previous = stats.read_slices(
        channel_ids=frozenset({channel}),
        since=_WHEN - timedelta(hours=1),
        bucket="hour",
    )
    assert [(row.key, row.count) for row in previous.inbound] == [("accepted", 1)]

    async def withdraw(request):
        get_inbound_path_store().withdraw_channel(channel)
        return await read(request)

    monkeypatch.setattr(inbound_http, "_read_admitted", withdraw)
    assert _hook(client, "arrival").status_code == 404
    assert _runs(client, channel)["total"] == 1


def test_receive_error_is_not_a_disconnect(client, monkeypatch):
    from backend.channel import inbound_http, inbound_response
    from backend.jobs.store import claim_queued, get_job_store

    async def broken_receive(request):
        raise OSError("receive failed")

    _publish(client, "Receive error", _respond_graph(_token(client), "receive-error"))
    monkeypatch.setattr(inbound_http, "_disconnect", broken_receive)
    previous = set_dispatcher(lambda job_id: None)
    try:
        with pytest.raises(OSError, match="receive failed"):
            _hook(client, "receive-error")
        job = get_job_store().list(trigger_kind="inbound")[0][0]
        assert claim_queued(job.id)
        assert not inbound_response.respond(
            job.id, {"status": 200, "headers": {}, "body": "late"}
        )
    finally:
        set_dispatcher(previous)
