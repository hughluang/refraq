"""Which Entities one caller can see, without compiling access views.

List membership asks a boolean. View generation asks ``load_policy`` to load
every User so it can emit combination shapes. Those are different questions.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from backend.admin.subjects import (
    effective_subject_values,
    subject_attributes,
    user_group_ids,
)
from backend.admin.user_store import UserRecord
from backend.core.time import utc_now
from backend.entity.access.combos import grant_reaches
from backend.entity.access.compiler import (
    Policy,
    compile_decisions,
    subject_can_read,
    subject_outcome,
)
from backend.entity.access.facts import Person, SubjectAttrFact
from backend.entity.access.plan import (
    Head,
    _grant_spec,
    _ladder_map,
    _profile_spec,
    _reference_snapshots,
    _restriction_spec,
    head_from,
    load_head,
    load_policy,
    policy_for_membership,
)
from backend.entity.access.records import MembershipFacts
from backend.entity.access.scope import ReadScope
from backend.entity.access.store import get_access_store
from backend.entity.parameters import max_profile_combinations
from backend.entity.store import get_entity_store

__all__ = [
    "definition_read_names",
    "person_of",
    "read_shape_names_batch",
    "readable_entity_ids",
]


def person_of(user: UserRecord) -> Person:
    return Person(
        user_id=user.id,
        role_ids=tuple(sorted(user.role_ids)),
        group_ids=user_group_ids(user.id),
    )


def definition_read_names(entity_id: str, user: UserRecord) -> set[str] | None:
    """Attribute names a definition reader may see, or None when the Entity is hidden.

    An over-limit shape stays visible and contributes no names. This does not
    generate Profile Views.
    """
    head = load_head(entity_id)
    revision = get_access_store().revision(entity_id)
    person = person_of(user)
    policy = load_policy(head, revision, people=(person,))
    compiled = compile_decisions(policy)
    outcome = subject_outcome(compiled, policy, person, action="read", narrow=None)
    if not outcome.grant_ids and not outcome.over_limit:
        return None
    return {column.attr.name for column in outcome.columns}


def readable_entity_ids(
    entity_ids: Sequence[str], scope: ReadScope
) -> frozenset[str]:
    """Entity ids this scope can read. Missing ids are omitted.

    The decision matches ``subject_outcome(..., action="read", narrow=scope.narrow)``
    on a policy that carries this Entity's grants and head, and no population.
    """

    ids = frozenset(entity_ids)
    if not ids:
        return frozenset()
    now = utc_now()
    access_store = get_access_store()
    grants_map = access_store.grants_by_entity(ids)
    candidate_ids = frozenset(
        entity_id
        for entity_id, grants in grants_map.items()
        if any(
            grant_reaches(
                _grant_spec(grant),
                scope.person,
                action="read",
                narrow=scope.narrow,
                now=now,
                broken_grant_ids=frozenset(),
            )
            for grant in grants
        )
    )
    if not candidate_ids:
        return frozenset()
    sources = get_entity_store().membership_sources(candidate_ids)
    facts = access_store.membership_facts(frozenset(sources))
    subject_attrs = {
        item.key: SubjectAttrFact(
            key=item.key,
            value_type=item.value_type,
            dictionary_id=item.dictionary_id,
            multi_value=item.multi_value,
        )
        for item in subject_attributes()
    }
    visible: set[str] = set()
    for entity_id, (entity, version) in sources.items():
        if _can_read(
            head_from(entity, version),
            facts[entity_id],
            scope,
            subject_attrs=subject_attrs,
            now=now,
        ):
            visible.add(entity_id)
    return frozenset(visible)


def _can_read(
    head: Head,
    facts: MembershipFacts,
    scope: ReadScope,
    *,
    subject_attrs: dict[str, SubjectAttrFact],
    now: datetime,
) -> bool:
    policy = policy_for_membership(
        head,
        ladders=facts.ladders,
        profiles=facts.profiles,
        grants=facts.grants,
        restrictions=facts.restrictions,
        subject_attrs=subject_attrs,
        now=now,
    )
    return subject_can_read(policy, scope.person, narrow=scope.narrow)


def read_shape_names_batch(
    entity_ids: Sequence[str], scope: ReadScope
) -> dict[str, set[str] | None]:
    """Attribute names in this scope's read shape, batched across entities."""
    ids = frozenset(entity_ids)
    if not ids:
        return {}
    sources = get_entity_store().membership_sources(ids)
    valid_ids = frozenset(
        entity_id
        for entity_id, (_entity, version) in sources.items()
        if version is not None
    )
    if not valid_ids:
        return {entity_id: None for entity_id in ids}
    access_store = get_access_store()
    facts_by_entity = access_store.membership_facts(valid_ids)
    bindings_map = access_store.bindings_by_entity(valid_ids)
    subject_attrs = {
        item.key: SubjectAttrFact(
            key=item.key,
            value_type=item.value_type,
            dictionary_id=item.dictionary_id,
            multi_value=item.multi_value,
        )
        for item in subject_attributes()
    }
    person_values = {
        key: tuple(items)
        for key, items in effective_subject_values(scope.person.user_id).items()
    }
    cap = max_profile_combinations()
    now = utc_now()
    result: dict[str, set[str] | None] = {}
    for entity_id in ids:
        pair = sources.get(entity_id)
        if pair is None or pair[1] is None:
            result[entity_id] = None
            continue
        entity, version = pair
        head = head_from(entity, version)
        facts = facts_by_entity[entity_id]
        head_facts = {item.attribute_id: item for item in head.facts}
        existing = frozenset(
            item.combo_key
            for item in bindings_map.get(entity_id, ())
            if "," in item.combo_key
        )
        policy = Policy(
            entity_id=head.entity_id,
            table_name=head.table_name,
            revision=0,
            source_sql=head.source_sql or 'entity_data."unbound"',
            head_version_id=head.version_id,
            attributes=head.facts,
            ladders=_ladder_map(facts.ladders, head_facts),
            profiles=tuple(_profile_spec(item) for item in facts.profiles),
            grants=tuple(_grant_spec(item) for item in facts.grants),
            restrictions=tuple(_restriction_spec(item) for item in facts.restrictions),
            people=(scope.person,),
            subject_attrs=subject_attrs,
            subject_values={scope.person.user_id: person_values},
            cap=cap,
            existing_combos=existing,
            now=now,
            source_attributes=head.attributes,
            reference_snapshots=_reference_snapshots(head),
        )
        compiled = compile_decisions(policy)
        outcome = subject_outcome(
            compiled, policy, scope.person, action="read", narrow=scope.narrow
        )
        result[entity_id] = {column.attr.name for column in outcome.columns}
    return result
