"""Multi-Role Entity access, membership, Source levels, and stale views."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("REFRAQ_STORE_BACKEND", "memory")
os.environ.setdefault("REFRAQ_SKIP_SEED", "1")

from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.core.time import utc_now  # noqa: E402
from backend.entity.access.compiler import (  # noqa: E402
    Policy,
    compile_policy,
    is_current_role_script,
    subject_outcome,
)
from backend.entity.access.facts import (  # noqa: E402
    AttrFact,
    GrantSpec,
    Narrow,
    Person,
    ProfileSpec,
    RestrictionSpec,
)
from backend.entity.access.records import BindingRecord  # noqa: E402
from backend.entity.access.reconcile import enqueue_stale_view_jobs  # noqa: E402
from backend.entity.access.store import get_access_store  # noqa: E402
from backend.entity.ids import new_entity_id, new_version_id  # noqa: E402
from backend.entity.lifecycle import PUBLISHED  # noqa: E402
from backend.entity.management.authorization import (  # noqa: E402
    resolve_management_capabilities,
)
from backend.entity.management.service import create_membership  # noqa: E402
from backend.entity.records import (  # noqa: E402
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_to_dict,
)
from backend.entity.store import get_entity_store  # noqa: E402
from backend.jobs.store import get_job_store  # noqa: E402
from backend.main import app  # noqa: E402
from backend.metadata.source_access import create_membership as create_source_membership  # noqa: E402
from backend.metadata.source_access import effective_level, reset_source_access_store  # noqa: E402
from backend.metadata.sources.store import SourceRecord, get_source_store, new_source_id  # noqa: E402
from backend.tests.entity_access_oracle import project_subject  # noqa: E402

NOW = datetime(2026, 10, 7, tzinfo=timezone.utc)


@pytest.fixture
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="root",
        display_name="Root",
        password_hash=hash_password("s3cret"),
        role_ids=(admin.id,),
        status="active",
    )
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "root", "password": "s3cret"}
        )
        assert login.status_code == 200, login.text
        yield test_client


def _policy(
    *,
    grants: tuple[GrantSpec, ...],
    restrictions: tuple[RestrictionSpec, ...] = (),
    people: tuple[Person, ...],
) -> Policy:
    name = AttrFact("att_name", "name", "string", max_length=32)
    note = AttrFact("att_note", "note", "text")
    return Policy(
        entity_id="ent_material",
        table_name="material",
        revision=1,
        source_sql='entity_data."material"',
        head_version_id="ver",
        attributes=(name, note),
        ladders={},
        profiles=(
            ProfileSpec("p_name", "name", (("att_name", "clear"),)),
            ProfileSpec("p_note", "note", (("att_note", "clear"),)),
        ),
        grants=grants,
        restrictions=restrictions,
        people=people,
        subject_attrs={},
        subject_values={},
        cap=64,
        existing_combos=frozenset(),
        now=NOW,
    )


def test_two_roles_union_grants_and_keep_restrictions_under_narrow() -> None:
    person = Person("user_1", role_ids=("role_sales", "role_finance"))
    grants = (
        GrantSpec(
            "g_sales",
            "role",
            "role_sales",
            "p_name",
            None,
            frozenset({"read", "write"}),
            "active",
            None,
        ),
        GrantSpec(
            "g_finance",
            "role",
            "role_finance",
            "p_note",
            None,
            frozenset({"read", "write"}),
            "active",
            None,
        ),
    )
    restriction = RestrictionSpec(
        "r_finance",
        "only",
        (("role", "role_finance"),),
        None,
        ("att_note",),
        (),
        frozenset({"read", "write"}),
    )
    policy = _policy(grants=grants, restrictions=(restriction,), people=(person,))
    compiled = compile_policy(policy)
    rows = [{"row_id": 1, "name": "Bolt", "note": "secret"}]
    full = project_subject(compiled, policy, person, rows)
    assert full.rows is not None
    assert full.rows[0]["name"] == "Bolt"
    assert "note" not in full.rows[0] or full.rows[0]["note"] is None

    narrowed = project_subject(
        compiled, policy, person, rows, narrow=Narrow("role", "role_sales")
    )
    assert narrowed.rows is not None
    assert narrowed.rows[0]["name"] == "Bolt"
    assert "note" not in narrowed.rows[0]

    sql = "\n".join(item.sql for item in compiled.bindings)
    assert "acl.subject_text_array('__access_roles')" in sql
    assert "acl.subject_text('__access_role')" not in sql
    assert is_current_role_script(sql) is True


def test_except_restriction_applies_only_when_no_held_role_matches() -> None:
    holder = Person("user_1", role_ids=("role_sales", "role_finance"))
    outsider = Person("user_2", role_ids=("role_sales",))
    grants = (
        GrantSpec(
            "g_sales",
            "role",
            "role_sales",
            "p_name",
            None,
            frozenset({"read"}),
            "active",
            None,
        ),
    )
    restriction = RestrictionSpec(
        "r_except_finance",
        "except",
        (("role", "role_finance"),),
        None,
        ("att_name",),
        (),
        frozenset({"read"}),
    )
    policy = _policy(
        grants=grants, restrictions=(restriction,), people=(holder, outsider)
    )
    compiled = compile_policy(policy)
    rows = [{"row_id": 1, "name": "Bolt"}]
    held = project_subject(compiled, policy, holder, rows)
    missed = project_subject(compiled, policy, outsider, rows)
    assert held.rows is not None and held.rows[0]["name"] == "Bolt"
    assert missed.rows is not None
    assert missed.rows[0].get("name") is None


def test_write_does_not_splice_grants_from_two_roles() -> None:
    person = Person("user_1", role_ids=("role_sales", "role_finance"))
    grants = (
        GrantSpec(
            "g_sales",
            "role",
            "role_sales",
            "p_name",
            None,
            frozenset({"read", "write"}),
            "active",
            None,
        ),
        GrantSpec(
            "g_finance",
            "role",
            "role_finance",
            "p_note",
            None,
            frozenset({"read", "write"}),
            "active",
            None,
        ),
    )
    policy = _policy(grants=grants, people=(person,))
    compiled = compile_policy(policy)
    outcome = subject_outcome(compiled, policy, person, action="write", narrow=None)
    assert set(outcome.grant_ids) == {"g_sales", "g_finance"}
    assert outcome.shape is not None
    covered = {column.attr.attribute_id for column in outcome.columns}
    assert covered == {"att_name", "att_note"}
    sales_only = subject_outcome(
        compiled, policy, person, action="write", narrow=Narrow("role", "role_sales")
    )
    sales_cols = {column.attr.attribute_id for column in sales_only.columns}
    assert sales_cols == {"att_name"}


def test_membership_and_permission_can_come_from_different_roles() -> None:
    roles = get_role_store()
    seed_roles(roles)
    reader = create_role(
        roles,
        key="reader_only",
        name="Reader",
        permissions=["console:access", "entity:read"],
    )
    manager = create_role(
        roles,
        key="policy_only",
        name="Policy",
        permissions=["console:access", "entity:access_manage_assigned"],
    )
    user = get_user_store().create_user(
        account="split",
        display_name="Split",
        password_hash=hash_password("secret"),
        role_ids=[reader.id, manager.id],
        status="active",
    )
    now = utc_now()
    attr = AttributeRecord(name="sku", type="string", max_length=32, attribute_id="att_sku")
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="split_material",
        name="Split Material",
        description="",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[attr],
        materialized_attributes=[],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    create_membership(
        entity_id=entity.id,
        subject_type="role",
        subject_id=reader.id,
        capabilities=["access_policy"],
    )
    caps = resolve_management_capabilities(user, entity.id)
    assert caps.access_policy is True
    paused = resolve_management_capabilities(
        replace(user, role_ids=(reader.id,)), entity.id
    )
    assert paused.access_policy is False


def test_source_level_uses_the_highest_held_role() -> None:
    reset_source_access_store()
    roles = get_role_store()
    seed_roles(roles)
    viewer = create_role(
        roles, key="src_viewer", name="Viewer", permissions=["sources:read"]
    )
    steward = create_role(
        roles,
        key="src_steward",
        name="Steward",
        permissions=["sources:read", "metadata:read"],
    )
    user = get_user_store().create_user(
        account="src_dual",
        display_name="Src Dual",
        password_hash=None,
        role_ids=[viewer.id, steward.id],
        status="active",
    )
    now = utc_now()
    source = get_source_store().create_source(
        SourceRecord(
            id=new_source_id(),
            key="dual_src",
            locator_key="src/postgresql/dual_src",
            name="dual_src",
            kind="database",
            status="active",
            description=None,
            engine="postgresql",
            access_ciphertext=None,
            access_updated_at=None,
            created_at=now,
            updated_at=now,
        )
    )
    create_source_membership(
        subject_type="role", subject_id=viewer.id, target=source.id, level="viewer"
    )
    create_source_membership(
        subject_type="role", subject_id=steward.id, target=source.id, level="steward"
    )
    assert effective_level(user.id, source.id) == "steward"


def test_old_single_role_view_script_is_queued_for_rebuild() -> None:
    now = utc_now()
    attr = AttributeRecord(name="name", type="string", max_length=32, attribute_id="att_name")
    entity = BusinessEntityRecord(
        id=new_entity_id(),
        table_name="stale_customer",
        name="Stale Customer",
        description="",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    version = EntityVersionRecord(
        id=new_version_id(),
        entity_id=entity.id,
        version=1,
        attributes=[attr],
        materialized_attributes=[{**attribute_to_dict(attr), "attribute_id": "att_name"}],
        publish_status=PUBLISHED,
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    get_entity_store().create_entity(entity, version)
    store = get_access_store()
    store.set_revision(entity.id, 2)
    store.set_views_revision(entity.id, 2)
    store.replace_bindings(
        entity.id,
        [
            BindingRecord(
                entity_id=entity.id,
                head_version_id=version.id,
                policy_revision=2,
                combo_key="p_name",
                shape_key="old",
                action="read",
                view_name="stale_customer__p_old",
                columns=[],
                ddl_sha256="x",
                status="ready",
                sql="SELECT acl.subject_text('__access_role')",
            )
        ],
    )
    assert enqueue_stale_view_jobs() == 1
    jobs, _total = get_job_store().list(kind="entity_access_views")
    assert any(job.input.get("entity_id") == entity.id for job in jobs)


def test_oauth_union_without_console_access(client: TestClient) -> None:
    roles = get_role_store()
    consumer = create_role(
        roles, key="oauth_consumer", name="OAuth Consumer", permissions=["entity:data_read"]
    )
    manager = create_role(
        roles,
        key="oauth_manager",
        name="OAuth Manager",
        permissions=["entity:access_manage_assigned"],
    )
    user = get_user_store().create_user(
        account="oauth_dual",
        display_name="OAuth Dual",
        password_hash=hash_password("secret"),
        role_ids=[consumer.id, manager.id],
        status="active",
    )
    client.post("/auth/logout")
    denied = client.post(
        "/auth/login", json={"account": "oauth_dual", "password": "secret"}
    )
    assert denied.status_code == 403
    from backend.admin.user_permissions import user_effective_permissions

    perms = set(user_effective_permissions(user, roles))
    assert "entity:data_read" in perms
    assert "entity:access_manage_assigned" in perms
    assert "console:access" not in perms
