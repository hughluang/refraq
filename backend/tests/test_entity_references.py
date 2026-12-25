from __future__ import annotations

import os
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.pop("ENTITY_DATABASE_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.roles import seed_roles
from backend.admin.role_store import get_role_store
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.entity.access.enforce import begin_data
from backend.entity.access.store import get_access_store
from backend.entity.data.references import resolve_references_for_rows
from backend.main import app
from backend.tests.entity_access_oracle import (
    prepare_legacy_entity,
    seed_entity_entitlements,
)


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
    with TestClient(app) as test_client:
        yield test_client


def _make_target_and_source(
    client: TestClient, *, self_reference: bool = False
) -> tuple[str, str]:
    login = client.post("/auth/login", json={"account": "admin", "password": "secret"})
    assert login.status_code == 200, login.text

    target_res = client.post(
        "/entities",
        json={
            "table_name": "locators",
            "name": "Locators",
            "description": "Locators",
            "title_attribute": "label",
            "attributes": [
                {
                    "name": "code",
                    "display_name": "Code",
                    "type": "string",
                    "config": {"max_length": 32},
                    "required": True,
                    "unique": True,
                    "indexed": True,
                    "business_key": True,
                    "description": "Code",
                },
                {
                    "name": "label",
                    "display_name": "Label",
                    "type": "string",
                    "config": {"max_length": 120},
                    "required": False,
                    "unique": False,
                    "indexed": False,
                    "business_key": False,
                    "description": "Label",
                },
            ],
        },
    )
    assert target_res.status_code == 201, target_res.text
    target = target_res.json()["entity"]
    pub_t = client.post(
        f"/entities/{target['id']}/versions/{target['current_version']['id']}/publish"
    )
    assert pub_t.status_code == 201, pub_t.text
    seed_entity_entitlements(target["id"])
    prepare_legacy_entity(target["id"])

    source_res = client.post(
        "/entities",
        json={
            "table_name": "items",
            "name": "Items",
            "description": "Items",
            "attributes": [
                {
                    "name": "sku",
                    "display_name": "SKU",
                    "type": "string",
                    "config": {"max_length": 32},
                    "required": True,
                    "unique": True,
                    "indexed": True,
                    "business_key": True,
                    "description": "SKU",
                },
                {
                    "name": "primary_loc",
                    "display_name": "Primary Locator",
                    "type": "reference",
                    "config": {
                        "target_entity_id": "self" if self_reference else target["id"]
                    },
                    "required": False,
                    "unique": False,
                    "indexed": False,
                    "business_key": False,
                    "description": "Primary",
                },
                {
                    "name": "backup_loc",
                    "display_name": "Backup Locator",
                    "type": "reference",
                    "config": {"target_entity_id": target["id"]},
                    "required": False,
                    "unique": False,
                    "indexed": False,
                    "business_key": False,
                    "description": "Backup",
                },
            ],
        },
    )
    assert source_res.status_code == 201, source_res.text
    source = source_res.json()["entity"]
    pub_s = client.post(
        f"/entities/{source['id']}/versions/{source['current_version']['id']}/publish"
    )
    assert pub_s.status_code == 201, pub_s.text
    seed_entity_entitlements(source["id"])
    prepare_legacy_entity(source["id"])
    return target["id"], source["id"]


def test_resolve_references_deduplicates_skips_withheld_and_logs_resolve(
    client: TestClient,
) -> None:
    target_id, _source_id = _make_target_and_source(client)
    user = get_user_store().get_by_account("admin")
    assert user is not None

    with (
        patch("backend.entity.access.enforce.issue_context", return_value="ctx_src"),
        patch("backend.entity.access.enforce.issue_contexts", return_value="ctx_tgt"),
    ):
        access = begin_data("items", user, {}, action="read", for_write=False)

    rows = [
        {
            "row_id": 1,
            "sku": "SKU-1",
            "primary_loc": "LOC-1",
            "backup_loc": "LOC-2",
            "__withheld": ["backup_loc"],
        },
        {
            "row_id": 2,
            "sku": "SKU-2",
            "primary_loc": "LOC-1",
            "backup_loc": "LOC-9",
            "__withheld": [],
        },
    ]

    queried_batches: list[list[object]] = []

    def fake_query_in_rows(
        _conn: object,
        _target: object,
        *,
        compiled: object,
        **_kwargs: object,
    ) -> list[dict[str, object]]:
        params = getattr(compiled, "params")
        values = list(params.values()) if isinstance(params, dict) else list(params)
        queried_batches.append(values)
        return [
            {"row_id": 10, "code": "LOC-1", "label": "Bin A1", "__withheld": []},
            {"row_id": 11, "code": "LOC-9", "label": None, "__withheld": ["label"]},
        ]

    with (
        patch(
            "backend.entity.data.references.read_contexts",
            return_value="ctx_tgt",
        ),
        patch(
            "backend.entity.data.references.data_sql.entity_read_connection",
            return_value=nullcontext(object()),
        ),
        patch(
            "backend.entity.data.references.data_sql.query_in_rows",
            side_effect=fake_query_in_rows,
        ),
    ):
        result = resolve_references_for_rows(access, rows)

    assert queried_batches == [["LOC-1", "LOC-2", "LOC-9"]]
    group = result["locators"]
    assert group["available"] is True
    assert group["title_attribute"] == "label"
    assert group["resolved"] == [
        {"business_key": "LOC-1", "row_id": 10, "label": "Bin A1"},
        {"business_key": "LOC-9", "row_id": 11, "label": None},
    ]

    logs = get_access_store().logs_for_entity(target_id)
    assert any(log.verb == "resolve" and log.outcome_code == "ok" for log in logs)


def test_resolve_references_fail_open_on_pending_target(
    client: TestClient,
) -> None:
    _target_id, _source_id = _make_target_and_source(client)
    user = get_user_store().get_by_account("admin")
    assert user is not None

    with (
        patch("backend.entity.access.enforce.issue_context", return_value="ctx_src"),
        patch("backend.entity.access.enforce.issue_contexts", return_value="ctx_tgt"),
    ):
        access = begin_data("items", user, {}, action="read", for_write=False)

    rows = [
        {
            "row_id": 1,
            "sku": "SKU-1",
            "primary_loc": "LOC-1",
            "__withheld": [],
        }
    ]

    with patch("backend.entity.access.enforce.view_ready", return_value=False):
        result = resolve_references_for_rows(access, rows)

    assert result["locators"]["available"] is False
    assert result["locators"]["resolved"] == []


def test_unheld_narrow_is_request_invalid(client: TestClient) -> None:
    target_id, _source_id = _make_target_and_source(client)
    schema = client.post(
        "/data/v1/entities/items/schema",
        json={"narrow": {"type": "role", "id": "role_missing"}},
    )
    assert schema.status_code == 422, schema.text
    assert schema.json()["code"] == "REQUEST_INVALID"

    extra = client.post(
        "/data/v1/entities/items/schema",
        json={"narrow": {"type": "role", "id": "role_missing", "extra": True}},
    )
    assert extra.status_code == 422, extra.text
    assert extra.json()["code"] == "REQUEST_INVALID"

    admin = get_user_store().get_by_account("admin")
    assert admin is not None
    preview = client.post(
        f"/entities/{target_id}/access/preview",
        json={
            "subject": {"type": "user", "id": admin.id},
            "narrow": {"type": "role", "id": "role_missing"},
        },
    )
    assert preview.status_code == 422, preview.text
    assert preview.json()["code"] == "REQUEST_INVALID"


def test_narrowed_cross_entity_target_is_invisible(client: TestClient) -> None:
    from backend.admin.roles import create_role
    from backend.entity.access.service import create_grant, list_profiles
    from backend.tests.entity_access_oracle import rebuild_entity_views
    from backend.entity.data.service import schema_for

    target_id, source_id = _make_target_and_source(client)
    role = create_role(
        get_role_store(),
        key="viewer",
        name="Viewer",
        permissions=["entity:data_read"],
    )
    reader = get_user_store().create_user(
        account="reader",
        display_name="Reader",
        password_hash=hash_password("secret"),
        role_ids=(role.id,),
        status="active",
    )
    admin = get_user_store().get_by_account("admin")
    assert admin is not None

    def grant(entity_id: str, subject: dict[str, str]) -> None:
        profiles = list_profiles(entity_id)["profiles"]
        profile_id = next(item["id"] for item in profiles if item["key"] == "all_clear")
        create_grant(
            entity_id,
            subject=subject,
            profile_id=profile_id,
            row_rule=None,
            actions=["read"],
            status="active",
            valid_until=None,
            actor_user_id=admin.id,
            actor_token_id=None,
        )
        rebuild_entity_views(entity_id)

    grant(source_id, {"type": "user", "id": reader.id})
    grant(target_id, {"type": "user", "id": reader.id})
    grant(source_id, {"type": "role", "id": role.id})

    plain = schema_for("items", {}, reader)
    primary = next(
        attr for attr in plain["attributes"] if attr["name"] == "primary_loc"
    )
    assert primary["target"]["entity_id"] == target_id

    narrowed = schema_for(
        "items",
        {"narrow": {"type": "role", "id": role.id}},
        reader,
    )
    hidden = next(
        attr for attr in narrowed["attributes"] if attr["name"] == "primary_loc"
    )
    assert hidden["target"] is None

    access = begin_data(
        "items",
        reader,
        {"narrow": {"type": "role", "id": role.id}},
        action="read",
        for_write=False,
    )
    with patch(
        "backend.entity.data.references.data_sql.query_in_rows",
        side_effect=AssertionError("cross-entity query"),
    ):
        resolved = resolve_references_for_rows(
            access,
            [{"row_id": 1, "sku": "SKU-1", "primary_loc": "LOC-1", "__withheld": []}],
        )
    assert "locators" not in resolved

    # The management schema names the target even for this narrowed identity.
    # It does not authorize looking up its records.
    grant_id = access.outcome.grant_ids[0]
    with (
        patch(
            "backend.entity.access.service.query_preview_page",
            return_value=(
                [{"row_id": 1, "primary_loc": "LOC-1", "__g_" + grant_id: True}],
                1,
            ),
        ),
        patch("backend.entity.data.references.data_sql.query_in_rows") as query,
    ):
        preview = client.post(
            f"/entities/{source_id}/access/preview",
            json={
                "subject": {"type": "user", "id": reader.id},
                "narrow": {"type": "role", "id": role.id},
                "include_rows": True,
                "resolve_references": True,
            },
        )
        assert preview.status_code == 200, preview.text
        cell = preview.json()["rows"]["items"][0]["__references"]["primary_loc"]
        assert cell == {"status": "inaccessible"}
        query.assert_not_called()

    request = {
        "subject": {"type": "user", "id": reader.id},
        "include_rows": True,
        "resolve_references": True,
    }
    # The subject can read this record but the operator's row policy excludes it.
    match = [{"row_id": 2, "code": "LOC-1", "label": "Bin A"}]
    with (
        patch(
            "backend.entity.access.service.query_preview_page",
            return_value=(
                [{"row_id": 1, "primary_loc": "LOC-1", "__g_" + grant_id: True}],
                1,
            ),
        ),
        patch(
            "backend.entity.data.references.data_sql.entity_read_connection",
            return_value=nullcontext(object()),
        ),
        patch(
            "backend.entity.data.references.data_sql.query_in_rows",
            side_effect=[match, [], match, match],
        ),
    ):
        for expected in (
            {"status": "inaccessible"},
            {"status": "resolved", "label": "Bin A"},
        ):
            response = client.post(
                f"/entities/{source_id}/access/preview", json=request
            )
            assert (
                response.json()["rows"]["items"][0]["__references"]["primary_loc"]
                == expected
            )
    logs = get_access_store().logs_for_entity(target_id)
    assert all(
        log.user_id == admin.id and log.preview_subject_user_id == reader.id
        for log in logs[-4:]
    )


def test_preview_self_reference_uses_target_view(client: TestClient) -> None:
    _, source_id = _make_target_and_source(client, self_reference=True)
    admin = get_user_store().get_by_account("admin")
    assert admin
    access = begin_data("items", admin, {}, action="read", for_write=False)
    flag = "__g_" + access.outcome.grant_ids[0]
    with (
        patch(
            "backend.entity.access.service.query_preview_page",
            return_value=([{"row_id": 1, "primary_loc": "S", flag: True}], 1),
        ),
        patch(
            "backend.entity.data.references.data_sql.entity_read_connection",
            return_value=nullcontext(object()),
        ),
        patch(
            "backend.entity.data.references.data_sql.query_in_rows",
            return_value=[{"row_id": 2, "sku": "S"}],
        ) as query,
    ):
        response = client.post(
            f"/entities/{source_id}/access/preview",
            json={
                "subject": {"type": "user", "id": admin.id},
                "include_rows": True,
                "resolve_references": True,
            },
        )
        assert response.json()["rows"]["items"][0]["__references"]["primary_loc"] == {
            "status": "resolved"
        }
        assert query.call_args.args[1].read_relation == access.target.read_relation


def test_preview_reference_titles_are_opt_in_and_scoped_to_each_cell(
    client: TestClient,
) -> None:
    target_id, source_id = _make_target_and_source(client)
    admin = get_user_store().get_by_account("admin")
    assert admin
    access = begin_data("items", admin, {}, action="read", for_write=False)
    flag = "__g_" + access.outcome.grant_ids[0]
    source = [
        {"row_id": 1, "primary_loc": "X", "backup_loc": "X", flag: True},
        {"row_id": 2, "primary_loc": "Y", flag: True},
        {"row_id": 3, "primary_loc": "Z", flag: True},
    ]
    target = [
        {"row_id": 100, "code": "X", "label": "Bin A1"},
        {"row_id": 101, "code": "Y", "label": None},
    ]
    url = f"/entities/{source_id}/access/preview"
    body = {"subject": {"type": "user", "id": admin.id}}
    with (
        patch(
            "backend.entity.access.service.query_preview_page", return_value=(source, 3)
        ) as page,
        patch(
            "backend.entity.data.references.data_sql.entity_read_connection",
            return_value=nullcontext(object()),
        ),
        patch(
            "backend.entity.data.references.data_sql.query_in_rows", return_value=target
        ) as query,
    ):
        assert (
            client.post(url, json={**body, "resolve_references": True}).json()["rows"]
            is None
        )
        page.assert_not_called()
        body["include_rows"] = True
        assert (
            "__references" not in client.post(url, json=body).json()["rows"]["items"][0]
        )
        query.assert_not_called()
        body["resolve_references"] = True
        response = client.post(url, json=body)
        assert response.status_code == 200, response.text
        first, second, third = response.json()["rows"]["items"]
        assert first["primary_loc"] == "X"
        assert first["__sources"]["primary_loc"] == [access.outcome.grant_ids[0]]
        assert first["__references"] == {
            name: {"status": "resolved", "label": "Bin A1"}
            for name in ("primary_loc", "backup_loc")
        }
        assert second["__references"] == {"primary_loc": {"status": "resolved"}}
        assert third["__references"] == {"primary_loc": {"status": "inaccessible"}}
        query.assert_called_once()
        log = get_access_store().logs_for_entity(target_id)[-1]
        assert (log.verb, log.user_id, log.preview_subject_user_id, log.surface) == (
            "resolve",
            admin.id,
            admin.id,
            "console",
        )
        query.side_effect = RuntimeError("target unavailable")
        fallback = client.post(url, json=body).json()["rows"]["items"][0]
        assert fallback["__references"]["primary_loc"] == {"status": "unavailable"}


def test_preview_never_reuses_a_clear_label_for_a_masked_or_withheld_key(
    client: TestClient,
) -> None:
    from dataclasses import replace

    from backend.entity.access.scope import ReadScope
    from backend.entity.data.references import resolve_preview_references

    _make_target_and_source(client)
    admin = get_user_store().get_by_account("admin")
    assert admin
    access = begin_data("items", admin, {}, action="read", for_write=False)
    column = next(c for c in access.outcome.columns if c.attr.name == "primary_loc")
    mixed = replace(
        column, grant_modes=(("clear", "clear"), ("masked", {"type": "redact"}))
    )
    outcome = replace(access.outcome, columns=(mixed,))
    rows = [
        {"primary_loc": "X", "__sources": {"primary_loc": ["clear"]}},
        {"primary_loc": "X", "__sources": {"primary_loc": ["masked"]}},
        {
            "primary_loc": "X",
            "__sources": {"primary_loc": ["clear"]},
            "__withheld": ["primary_loc"],
        },
    ]
    with (
        patch(
            "backend.entity.data.references.data_sql.entity_read_connection",
            return_value=nullcontext(object()),
        ),
        patch(
            "backend.entity.data.references.data_sql.query_in_rows",
            return_value=[{"row_id": 7, "code": "X", "label": "Visible"}],
        ),
    ):
        resolve_preview_references(
            rows,
            access.head.attributes,
            outcome,
            ReadScope(access.person, None),
            caller_user_id=admin.id,
        )
    assert rows[0]["__references"]["primary_loc"]["label"] == "Visible"
    assert rows[1]["__references"] == rows[2]["__references"] == {}


def test_preview_reference_resolution_marks_unavailable_when_caller_is_missing(
    client: TestClient,
) -> None:
    from backend.entity.access.scope import ReadScope
    from backend.entity.data.references import resolve_preview_references

    _make_target_and_source(client)
    admin = get_user_store().get_by_account("admin")
    assert admin
    access = begin_data("items", admin, {}, action="read", for_write=False)
    rows = [{"primary_loc": "X", "__sources": {"primary_loc": list(access.outcome.grant_ids)}}]
    resolve_preview_references(
        rows,
        access.head.attributes,
        access.outcome,
        ReadScope(access.person, None),
        caller_user_id="missing-caller",
    )
    assert rows[0]["__references"]["primary_loc"] == {"status": "unavailable"}
