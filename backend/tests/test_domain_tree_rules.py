"""Focused tests for Business Domain tree rules (issue 03)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from backend.admin.audit_store import get_audit_store
from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.domains.errors import (
    DomainInUse,
    DomainNameConflict,
    DomainParentNotFound,
)
from backend.domains.ids import new_domain_id
from backend.domains.records import DomainRecord
from backend.domains.store import DOMAIN_MAX_DEPTH, SqlDomainStore, reset_domain_store
from backend.main import app


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    del tmp_path
    reset_domain_store()
    roles = get_role_store()
    seed_roles(roles)
    role = roles.get_by_key(SUPER_ADMIN_KEY)
    assert role is not None
    if get_user_store().get_by_account("tree-admin") is None:
        get_user_store().create_user(
            account="tree-admin",
            display_name="Tree Admin",
            password_hash=hash_password("s3cret-pass"),
            role_ids=(role.id,),
            status="active",
        )
    with TestClient(app) as tc:
        res = tc.post(
            "/auth/login", json={"account": "tree-admin", "password": "s3cret-pass"}
        )
        assert res.status_code == 200, res.text
        yield tc
    reset_domain_store()


def test_tree_deeper_than_3_and_guard_at_64(client: TestClient) -> None:
    assert DOMAIN_MAX_DEPTH == 64

    parent_id: str | None = None
    chain_ids: list[str] = []
    for level in range(1, 65):
        res = client.post(
            "/domains",
            json={"name": f"Level {level}", "parent_id": parent_id},
        )
        assert res.status_code == 201, f"failed at level {level}: {res.text}"
        dom = res.json()["domain"]
        chain_ids.append(dom["id"])
        parent_id = dom["id"]

    # Tree endpoint handles depth 64 iteratively and reports depth=64 at leaf
    tree_res = client.get("/domains/tree")
    assert tree_res.status_code == 200, tree_res.text
    node = tree_res.json()["domains"][0]
    for expected_depth in range(1, 64):
        assert node["depth"] == expected_depth
        assert len(node["children"]) == 1
        node = node["children"][0]
    assert node["depth"] == 64
    assert len(node["path"]) == 64

    # Level 65 hits the engineering guard
    too_deep = client.post(
        "/domains",
        json={"name": "Level 65", "parent_id": chain_ids[-1]},
    )
    assert too_deep.status_code == 422
    body = too_deep.json()
    assert body["code"] == "DOMAIN_DEPTH_EXCEEDED"
    assert "64" in body["detail"]

    # Reparenting a 2-level subtree under level 63 would create depth 65 -> rejected
    sub_root = client.post("/domains", json={"name": "Sub Root"}).json()["domain"]
    client.post(
        "/domains", json={"name": "Sub Child", "parent_id": sub_root["id"]}
    )
    reparent_deep = client.patch(
        f"/domains/{sub_root['id']}",
        json={"parent_id": chain_ids[62]},
    )
    assert reparent_deep.status_code == 422
    assert reparent_deep.json()["code"] == "DOMAIN_DEPTH_EXCEEDED"


def test_reparent_into_own_descendant_and_sibling_conflict(client: TestClient) -> None:
    a = client.post("/domains", json={"name": "A"}).json()["domain"]
    b = client.post("/domains", json={"name": "B", "parent_id": a["id"]}).json()[
        "domain"
    ]
    c = client.post("/domains", json={"name": "C", "parent_id": b["id"]}).json()[
        "domain"
    ]

    # Reparent A under itself
    self_cycle = client.patch(f"/domains/{a['id']}", json={"parent_id": a["id"]})
    assert self_cycle.status_code == 422
    assert self_cycle.json()["code"] == "DOMAIN_CYCLE_INVALID"

    # Reparent A under its grandchild C
    desc_cycle = client.patch(f"/domains/{a['id']}", json={"parent_id": c["id"]})
    assert desc_cycle.status_code == 422
    assert desc_cycle.json()["code"] == "DOMAIN_CYCLE_INVALID"

    # Sibling name conflict after reparent (case-insensitive via name_key)
    other_root = client.post("/domains", json={"name": "Other"}).json()["domain"]
    dup_source = client.post(
        "/domains", json={"name": "b", "parent_id": other_root["id"]}
    ).json()["domain"]
    conflict = client.patch(
        f"/domains/{dup_source['id']}", json={"parent_id": a["id"]}
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "DOMAIN_NAME_CONFLICT"


def test_description_2000_and_2001_and_unknown_fields_rejected(
    client: TestClient,
) -> None:
    desc_2000 = "x" * 2000
    ok = client.post(
        "/domains",
        json={"name": "Valid Desc", "description": f"  {desc_2000}  "},
    )
    assert ok.status_code == 201, ok.text
    dom = ok.json()["domain"]
    assert dom["description"] == desc_2000

    desc_2001 = "x" * 2001
    too_long = client.post(
        "/domains",
        json={"name": "Too Long", "description": desc_2001},
    )
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "DOMAIN_DESCRIPTION_INVALID"

    too_long_patch = client.patch(
        f"/domains/{dom['id']}",
        json={"description": desc_2001},
    )
    assert too_long_patch.status_code == 422
    assert too_long_patch.json()["code"] == "DOMAIN_DESCRIPTION_INVALID"

    # Unknown fields and sort_order rejected on create, patch, reorder
    for bad_create in (
        {"name": "Bad1", "sort_order": 5},
        {"name": "Bad2", "unknown_field": "abc"},
    ):
        r = client.post("/domains", json=bad_create)
        assert r.status_code == 422, r.text
        assert r.json()["code"] == "REQUEST_INVALID"

    for bad_patch in ({"sort_order": 2}, {"extra": True}):
        r = client.patch(f"/domains/{dom['id']}", json=bad_patch)
        assert r.status_code == 422, r.text
        assert r.json()["code"] == "REQUEST_INVALID"

    bad_reorder = client.post(
        "/domains/reorder",
        json={"parent_id": None, "ordered_ids": [dom["id"]], "extra": 1},
    )
    assert bad_reorder.status_code == 422
    assert bad_reorder.json()["code"] == "REQUEST_INVALID"


def test_append_order_on_create_and_reparent(client: TestClient) -> None:
    # Create in reverse alphabetical order; append order must win over name_key
    z = client.post("/domains", json={"name": "Zebra"}).json()["domain"]
    m = client.post("/domains", json={"name": "Mango"}).json()["domain"]
    a = client.post("/domains", json={"name": "Alpha"}).json()["domain"]

    assert [z["sort_order"], m["sort_order"], a["sort_order"]] == [0, 1, 2]

    tree = client.get("/domains/tree").json()["domains"]
    assert [d["id"] for d in tree] == [z["id"], m["id"], a["id"]]

    # Child under Zebra gets sort_order 0; reparenting it to root appends after Alpha (sort_order 3)
    child = client.post(
        "/domains", json={"name": "Aardvark", "parent_id": z["id"]}
    ).json()["domain"]
    assert child["sort_order"] == 0

    moved = client.patch(f"/domains/{child['id']}", json={"parent_id": None})
    assert moved.status_code == 200, moved.text
    assert moved.json()["domain"]["sort_order"] == 3

    # Non-reparent PATCH keeps existing sort_order
    renamed = client.patch(
        f"/domains/{m['id']}", json={"name": "Mango Renamed"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["domain"]["sort_order"] == 1

    tree_after = client.get("/domains/tree").json()["domains"]
    assert [d["id"] for d in tree_after] == [
        z["id"],
        m["id"],
        a["id"],
        child["id"],
    ]


def test_reorder_happy_path_and_invalid_sets(client: TestClient) -> None:
    root = client.post("/domains", json={"name": "Root"}).json()["domain"]
    other = client.post("/domains", json={"name": "Other"}).json()["domain"]
    c1 = client.post(
        "/domains", json={"name": "First", "parent_id": root["id"]}
    ).json()["domain"]
    c2 = client.post(
        "/domains", json={"name": "Second", "parent_id": root["id"]}
    ).json()["domain"]
    c3 = client.post(
        "/domains", json={"name": "Third", "parent_id": root["id"]}
    ).json()["domain"]
    other_child = client.post(
        "/domains", json={"name": "Foreign", "parent_id": other["id"]}
    ).json()["domain"]

    # 1. Missing child
    r_missing = client.post(
        "/domains/reorder",
        json={"parent_id": root["id"], "ordered_ids": [c1["id"], c2["id"]]},
    )
    assert r_missing.status_code == 422
    assert r_missing.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 2. Empty list when children exist
    r_empty = client.post(
        "/domains/reorder",
        json={"parent_id": root["id"], "ordered_ids": []},
    )
    assert r_empty.status_code == 422
    assert r_empty.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 3. Duplicate ID
    r_dup = client.post(
        "/domains/reorder",
        json={
            "parent_id": root["id"],
            "ordered_ids": [c1["id"], c1["id"], c2["id"]],
        },
    )
    assert r_dup.status_code == 422
    assert r_dup.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 4. Extra / nonexistent ID
    r_extra = client.post(
        "/domains/reorder",
        json={
            "parent_id": root["id"],
            "ordered_ids": [c1["id"], c2["id"], c3["id"], "dom_missing0000"],
        },
    )
    assert r_extra.status_code == 422
    assert r_extra.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 5. Child belonging to a different parent
    r_foreign = client.post(
        "/domains/reorder",
        json={
            "parent_id": root["id"],
            "ordered_ids": [c1["id"], c2["id"], other_child["id"]],
        },
    )
    assert r_foreign.status_code == 422
    assert r_foreign.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 6. Non-empty list when parent has no children
    r_leaf = client.post(
        "/domains/reorder",
        json={"parent_id": c1["id"], "ordered_ids": [c2["id"]]},
    )
    assert r_leaf.status_code == 422
    assert r_leaf.json()["code"] == "DOMAIN_ORDER_INVALID"

    # 7. Happy path reorder
    r_ok = client.post(
        "/domains/reorder",
        json={
            "parent_id": root["id"],
            "ordered_ids": [c3["id"], c1["id"], c2["id"]],
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    returned = r_ok.json()["domains"]
    assert [d["id"] for d in returned] == [c3["id"], c1["id"], c2["id"]]
    assert [d["sort_order"] for d in returned] == [0, 1, 2]

    # Verify tree reflects new order
    tree = client.get("/domains/tree").json()["domains"]
    root_node = next(d for d in tree if d["id"] == root["id"])
    assert [d["id"] for d in root_node["children"]] == [
        c3["id"],
        c1["id"],
        c2["id"],
    ]

    # Verify audit event recorded
    events, _ = get_audit_store().list_events(
        action="reorder", resource_type="domain", limit=10
    )
    assert len(events) == 1
    assert events[0].resource_id == root["id"]

    # Root-level reorder also works
    r_root_ok = client.post(
        "/domains/reorder",
        json={"parent_id": None, "ordered_ids": [other["id"], root["id"]]},
    )
    assert r_root_ok.status_code == 200
    assert [d["id"] for d in r_root_ok.json()["domains"]] == [
        other["id"],
        root["id"],
    ]


def _integrity(pgcode: str, constraint: str | None) -> IntegrityError:
    orig = SimpleNamespace(
        pgcode=pgcode,
        diag=SimpleNamespace(constraint_name=constraint),
    )
    return IntegrityError("SQL", {}, orig)


def test_sql_store_integrity_error_mapping_and_delete_race(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = SqlDomainStore()
    now = utc_now()
    rec = DomainRecord(
        id=new_domain_id(),
        name="Alpha",
        name_key="alpha",
        description=None,
        parent_id=None,
        sort_order=0,
        created_at=now,
        updated_at=now,
    )

    class _FakeScalarResult:
        def __init__(self, value):
            self._value = value

        def scalars(self):
            return self

        def all(self):
            return self._value

        def scalar_one(self):
            return self._value

    class _FakeSession:
        def __init__(self, *, flush_exc: IntegrityError | None = None, row=None):
            self._flush_exc = flush_exc
            self._row = row

        def execute(self, stmt, params=None):
            del params
            sql = str(stmt)
            if "pg_advisory_xact_lock" in sql:
                return _FakeScalarResult(1)
            if "count(" in sql.lower():
                return _FakeScalarResult(0)
            return _FakeScalarResult([])

        def get(self, model, pk, with_for_update=False):
            del model, pk, with_for_update
            return self._row

        def add(self, row):
            del row

        def delete(self, row):
            del row

        def flush(self):
            if self._flush_exc is not None:
                raise self._flush_exc

    @contextmanager
    def _scope_for(session):
        yield session

    # 1. Sibling unique index -> DomainNameConflict
    monkeypatch.setattr(
        "backend.domains.store.session_scope",
        lambda: _scope_for(
            _FakeSession(flush_exc=_integrity("23505", "uq_domains_parent_name_key"))
        ),
    )
    with pytest.raises(DomainNameConflict):
        store.create(rec)

    # 2. Parent FK -> DomainParentNotFound
    monkeypatch.setattr(
        "backend.domains.store.session_scope",
        lambda: _scope_for(
            _FakeSession(flush_exc=_integrity("23503", "domains_parent_id_fkey"))
        ),
    )
    with pytest.raises(DomainParentNotFound):
        store.create(rec)

    # 3. Unrelated IntegrityError is re-raised
    monkeypatch.setattr(
        "backend.domains.store.session_scope",
        lambda: _scope_for(
            _FakeSession(flush_exc=_integrity("23505", "domains_pkey"))
        ),
    )
    with pytest.raises(IntegrityError):
        store.create(rec)

    # 4. Delete race FK -> DomainInUse
    existing_row = SimpleNamespace(id=rec.id)
    for fk_name in (
        "domains_parent_id_fkey",
        "business_entities_domain_id_fkey",
        "channels_domain_id_fkey",
    ):
        monkeypatch.setattr(
            "backend.domains.store.session_scope",
            lambda fk=fk_name: _scope_for(
                _FakeSession(
                    flush_exc=_integrity("23503", fk),
                    row=existing_row,
                )
            ),
        )
        with pytest.raises(DomainInUse):
            store.delete(rec.id, usage_counts=lambda _id: (0, 0))


def test_sql_store_tree_rules_integration(monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    from sqlalchemy import create_engine, text
    from backend.core.config import reset_settings_cache
    from backend.core.db import reset_db_singletons
    from backend.core.entry import migrate_with_advisory_lock
    from backend.domains.store import get_domain_store

    db_url = os.getenv(
        "REFRAQ_INTEGRATION_DATABASE_URL",
        "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq_test",
    )
    maint_url = os.getenv(
        "REFRAQ_INTEGRATION_MAINTENANCE_DATABASE_URL",
        "postgresql+psycopg://refraq:refraq@127.0.0.1:5432/refraq",
    )
    try:
        probe = create_engine(maint_url)
        with probe.connect() as conn:
            conn.execute(text("SELECT 1"))
        probe.dispose()
    except Exception:
        pytest.skip("Postgres not available (start: docker compose up -d)")

    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "persistent")
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_settings_cache()
    reset_db_singletons()
    reset_domain_store()
    migrate_with_advisory_lock(db_url)
    eng = create_engine(db_url)
    with eng.begin() as conn:
        conn.execute(text("TRUNCATE TABLE domains RESTART IDENTITY CASCADE"))
    eng.dispose()

    try:
        store = get_domain_store()
        assert isinstance(store, SqlDomainStore)
        now = utc_now()

        def _rec(name: str, parent_id: str | None = None) -> DomainRecord:
            return DomainRecord(
                id=new_domain_id(),
                name=name,
                name_key=name.lower(),
                description=None,
                parent_id=parent_id,
                sort_order=0,
                created_at=now,
                updated_at=now,
            )

        r1 = store.create(_rec("Zebra"))
        r2 = store.create(_rec("Alpha"))
        assert (r1.sort_order, r2.sort_order) == (0, 1)

        reordered = store.reorder(parent_id=None, ordered_ids=[r2.id, r1.id])
        assert [r.id for r in reordered] == [r2.id, r1.id]
        assert [r.sort_order for r in reordered] == [0, 1]

        # Depth 4 works in SQL store too
        c1 = store.create(_rec("C1", r1.id))
        c2 = store.create(_rec("C2", c1.id))
        c3 = store.create(_rec("C3", c2.id))
        assert c3.parent_id == c2.id
    finally:
        reset_domain_store()
        reset_db_singletons()
        reset_settings_cache()
