"""Load one Entity head and the policy the compiler and view generator share."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.admin.subjects import (
    all_user_group_ids,
    effective_subject_values,
    subject_attributes,
)
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.entity.access.compiler import Policy
from backend.entity.errors import EntityNotFound
from backend.entity.access.facts import (
    AttrFact,
    GrantSpec,
    Level,
    Person,
    ProfileSpec,
    RestrictionSpec,
    SubjectAttrFact,
)
from backend.entity.access.records import (
    GrantRecord,
    LadderRecord,
    ProfileRecord,
    RestrictionRecord,
)
from backend.entity.access.store import get_access_store
from backend.entity.ddl import ENTITY_DATA_SCHEMA, qualified_table
from backend.entity.lifecycle import latest_published_of
from backend.entity.state import derive_entity_state
from backend.entity.parameters import max_profile_combinations
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
)
from backend.entity.store import get_entity_store
from backend.entity.table_name import physical_table_name, published_attributes, table_present

__all__ = [
    "Head",
    "attribute_fact",
    "head_from",
    "load_head",
    "load_policy",
    "make_head",
    "policy_for_membership",
]


@dataclass
class Head:
    entity_id: str
    table_name: str
    version_id: str | None
    version: Any
    attributes: tuple[AttributeRecord, ...]
    facts: tuple[AttrFact, ...]
    physical: str | None
    source_sql: str


def make_head(
    *,
    entity_id: str,
    table_name: str,
    version_id: str | None,
    version: Any,
    attributes: tuple[AttributeRecord, ...],
    physical: str | None,
) -> Head:
    facts = tuple(
        attribute_fact(attr, version) for attr in attributes if attr.attribute_id
    )
    source = qualified_table(ENTITY_DATA_SCHEMA, physical) if physical else ""
    return Head(
        entity_id=entity_id,
        table_name=table_name,
        version_id=version_id,
        version=version,
        attributes=attributes,
        facts=facts,
        physical=physical,
        source_sql=source,
    )


def head_from(
    entity: BusinessEntityRecord, version: EntityVersionRecord | None
) -> Head:
    """Head for one Entity. A missing version has no attributes."""

    if version is None:
        return make_head(
            entity_id=entity.id,
            table_name=entity.table_name,
            version_id=None,
            version=None,
            attributes=(),
            physical=None,
        )
    attributes = tuple(published_attributes(version))
    physical = (
        physical_table_name(version, entity.table_name) if table_present(version) else None
    )
    return make_head(
        entity_id=entity.id,
        table_name=entity.table_name,
        version_id=version.id,
        version=version,
        attributes=attributes,
        physical=physical,
    )


def load_head(entity_id: str) -> Head:
    entity = get_entity_store().get_entity(entity_id)
    if entity is None:
        raise EntityNotFound()
    versions = get_entity_store().list_all_versions(entity_id)
    # The serving head is the live table. A deprecated Entity keeps its last
    # published shape so access can still name ENTITY_DEPRECATED.
    version = derive_entity_state(entity, versions).metadata_head
    if version is None:
        version = latest_published_of(versions)
    return head_from(entity, version)


def attribute_fact(attr: AttributeRecord, head: Any) -> AttrFact:
    version = head.version if isinstance(head, Head) else head
    codes: tuple[str, ...] | None = None
    reference_type = None
    reference_length = None
    if version is not None:
        snapshot = version.dictionary_snapshots.get(attr.name)
        if isinstance(snapshot, dict):
            codes = tuple(str(code) for code in (snapshot.get("codes") or []))
        ref = version.reference_snapshots.get(attr.name)
        if isinstance(ref, dict):
            reference_type = ref.get("type") if isinstance(ref.get("type"), str) else None
            length = ref.get("max_length")
            reference_length = length if isinstance(length, int) else None
    return AttrFact(
        attribute_id=attr.attribute_id or "",
        name=attr.name,
        type=attr.type,
        dictionary_id=attr.dictionary_id,
        max_length=attr.max_length,
        precision=attr.precision,
        scale=attr.scale,
        codes=codes,
        reference_key_type=reference_type,
        reference_max_length=reference_length,
    )


def load_policy(
    head: Head,
    revision: int,
    *,
    people: tuple[Person, ...] | None = None,
    extra_grants: tuple[GrantRecord, ...] | list[GrantRecord] | None = None,
) -> Policy:
    """``people=None`` loads every User the compiler can authorize, including the System Identity.

    View generation needs that population to emit a shape a subject can hold.
    A request passes only its subject: shapes and view names do not depend on the
    rest of the population, but the combination cap does (see ``enforce``).
    """
    store = get_access_store()
    facts = {item.attribute_id: item for item in head.facts}
    ladders = _ladder_map(store.ladders(head.entity_id), facts)
    profiles = tuple(_profile_spec(item) for item in store.profiles(head.entity_id))
    stored_grants = list(store.grants(head.entity_id))
    if extra_grants:
        known = {item.id for item in stored_grants}
        stored_grants.extend(item for item in extra_grants if item.id not in known)
    grants = tuple(_grant_spec(item) for item in stored_grants)
    restrictions = tuple(
        _restriction_spec(item) for item in store.restrictions(head.entity_id)
    )
    values: dict[str, dict[str, tuple[Any, ...]]]
    if people is None:
        people = _population()
        values = {}
    else:
        values = {person.user_id: _values_of(person.user_id) for person in people}
    existing = frozenset(
        item.combo_key for item in store.bindings(head.entity_id) if "," in item.combo_key
    )
    return Policy(
        entity_id=head.entity_id,
        table_name=head.table_name,
        revision=revision,
        source_sql=head.source_sql or 'entity_data."unbound"',
        head_version_id=head.version_id,
        attributes=head.facts,
        ladders=ladders,
        profiles=profiles,
        grants=grants,
        restrictions=restrictions,
        people=people,
        subject_attrs={
            item.key: SubjectAttrFact(
                key=item.key,
                value_type=item.value_type,
                dictionary_id=item.dictionary_id,
                multi_value=item.multi_value,
            )
            for item in subject_attributes()
        },
        subject_values=values,
        cap=max_profile_combinations(),
        existing_combos=existing,
        now=utc_now(),
        source_attributes=head.attributes,
        reference_snapshots=_reference_snapshots(head),
    )


def policy_for_membership(
    head: Head,
    *,
    ladders: tuple[LadderRecord, ...] | list[LadderRecord],
    profiles: tuple[ProfileRecord, ...] | list[ProfileRecord],
    grants: tuple[GrantRecord, ...] | list[GrantRecord],
    restrictions: tuple[RestrictionRecord, ...] | list[RestrictionRecord],
    subject_attrs: dict[str, SubjectAttrFact],
    now: datetime,
) -> Policy:
    """Policy whose read outcome does not depend on the user population.

    ``people``, subject values, and emitted combinations stay empty. The
    combination cap does not change that outcome. View generation keeps using
    ``load_policy``.
    """

    facts = {item.attribute_id: item for item in head.facts}
    return Policy(
        entity_id=head.entity_id,
        table_name=head.table_name,
        revision=0,
        source_sql=head.source_sql,
        head_version_id=head.version_id,
        attributes=head.facts,
        ladders=_ladder_map(ladders, facts),
        profiles=tuple(_profile_spec(item) for item in profiles),
        grants=tuple(_grant_spec(item) for item in grants),
        restrictions=tuple(_restriction_spec(item) for item in restrictions),
        people=(),
        subject_attrs=subject_attrs,
        subject_values={},
        cap=1,
        existing_combos=frozenset(),
        now=now,
        source_attributes=head.attributes,
        reference_snapshots=_reference_snapshots(head),
    )


def _reference_snapshots(head: Head) -> dict[str, Any]:
    version = head.version
    raw = getattr(version, "reference_snapshots", None)
    if isinstance(raw, dict):
        return dict(raw)
    return {}


def _ladder_map(
    records: tuple[LadderRecord, ...] | list[LadderRecord],
    facts: dict[str, AttrFact],
) -> dict[str, tuple[Level, ...]]:
    return {
        record.attribute_id: tuple(
            Level(str(item["key"]), item["mode"]) for item in record.levels
        )
        for record in records
        if record.attribute_id in facts
    }


def _profile_spec(item: ProfileRecord) -> ProfileSpec:
    return ProfileSpec(
        id=item.id,
        key=item.key,
        columns=tuple(
            (str(column["attribute_id"]), str(column["level"])) for column in item.columns
        ),
    )


def _grant_spec(item: GrantRecord) -> GrantSpec:
    return GrantSpec(
        id=item.id,
        subject_type=item.subject_type,  # type: ignore[arg-type]
        subject_id=item.subject_id,
        profile_id=item.profile_id,
        row_rule=item.row_rule,
        actions=frozenset(item.actions),
        status=item.status,
        valid_until=item.valid_until,
    )


def _restriction_spec(item: RestrictionRecord) -> RestrictionSpec:
    applies = item.applies_to
    subjects = tuple(
        (str(subject["type"]), str(subject["id"])) for subject in applies.get("subjects") or []
    )
    return RestrictionSpec(
        id=item.id,
        mode=str(applies.get("mode") or "all"),  # type: ignore[arg-type]
        subjects=subjects,
        row_rule=item.row_rule,
        deny_columns=tuple(item.deny_columns),
        ceilings=tuple(
            (str(ceiling["attribute_id"]), str(ceiling["level"])) for ceiling in item.ceilings
        ),
        actions=frozenset(item.actions),
    )


def _population() -> tuple[Person, ...]:
    """Subjects a grant or restriction can name, including the System Identity.

    The directory list hides that identity by default. This population is the
    set of holders whose shapes must be bound before a summary can say ready.
    Policy compilation and view DDL rendering do not read per-user subject
    values, so only the subject identities and group memberships are loaded.
    """
    users, _total = get_user_store().list_users(limit=None, include_system=True)
    groups_by_user = all_user_group_ids()
    return tuple(
        Person(
            user_id=user.id,
            role_ids=tuple(sorted(user.role_ids)),
            group_ids=groups_by_user.get(user.id, ()),
        )
        for user in users
    )


def _values_of(user_id: str) -> dict[str, tuple[Any, ...]]:
    return {key: tuple(items) for key, items in effective_subject_values(user_id).items()}
