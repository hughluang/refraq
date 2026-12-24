"""Check stored Profile Views against compiler decisions without rendering DDL."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from backend.admin.subjects import subject_attributes
from backend.core.time import utc_now
from backend.entity.access.compiler import (
    CompiledPolicy,
    Shape,
    compile_decisions,
    is_current_exposure_script,
    is_current_role_script,
)
from backend.entity.access.facts import SubjectAttrFact
from backend.entity.access.plan import (
    Head,
    head_from,
    policy_for_membership,
    _population,
)
from backend.entity.access.records import BindingRecord, ViewProgress
from backend.entity.access.store import get_access_store
from backend.entity.parameters import max_profile_combinations
from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
from backend.entity.state import derive_entity_state


def matches(binding: BindingRecord, head: Head, revision: int, shape: Shape) -> bool:
    return (
        binding.status == "ready"
        and binding.head_version_id == head.version_id
        and binding.policy_revision == revision
        and binding.shape_key == shape.shape_key
        and binding.view_name == shape.view_name
        and is_current_role_script(binding.sql)
    )


def covers(
    head: Head,
    revision: int,
    compiled: CompiledPolicy,
    bindings: Sequence[BindingRecord],
) -> bool:
    # Grant expiry can leave harmless extra shapes. Only required shapes must exist.
    stored = {item.shape_key: item for item in bindings}
    return all(
        (item := stored.get(shape.shape_key)) is not None
        and matches(item, head, revision, shape)
        for shape in compiled.shapes
    ) and all(
        is_current_role_script(item.sql) and is_current_exposure_script(item.sql)
        for item in bindings
    )


def aligned(
    head: Head,
    progress: ViewProgress,
    compiled: CompiledPolicy,
    bindings: Sequence[BindingRecord],
) -> bool:
    return not progress.pending and covers(head, progress.revision, compiled, bindings)


class ViewInventory:
    """Read shared compiler inputs once for startup or a monitoring assessment."""

    def __init__(
        self,
        entities: Sequence[BusinessEntityRecord],
        versions: dict[str, list[EntityVersionRecord]],
    ) -> None:
        ids = frozenset(entity.id for entity in entities)
        store = get_access_store()
        self.versions = versions
        self.progress = store.view_progress(list(ids))
        self.facts = store.membership_facts(ids)
        self.bindings = store.bindings_by_entity(ids)
        self.people = _population()
        self.cap = max_profile_combinations()
        self.now = utc_now()
        self.attrs = {
            item.key: SubjectAttrFact(
                item.key, item.value_type, item.dictionary_id, item.multi_value
            )
            for item in subject_attributes()
        }

    def pending(self, entity: BusinessEntityRecord) -> bool:
        eid = entity.id
        version = derive_entity_state(entity, self.versions.get(eid, [])).metadata_head
        if version is None:
            return False
        progress = self.progress[eid]
        head = head_from(entity, version)
        rows = self.facts[eid]
        stored = self.bindings.get(eid, ())
        policy = policy_for_membership(
            head,
            ladders=rows.ladders,
            profiles=rows.profiles,
            grants=rows.grants,
            restrictions=rows.restrictions,
            subject_attrs=self.attrs,
            now=self.now,
        )
        # Single profiles have all action shapes independent of holders, unless
        # a subject-specific restriction creates additional variants.
        needs_people = len(rows.profiles) > 1 or bool(rows.restrictions)
        policy = replace(
            policy,
            revision=progress.revision,
            people=self.people if needs_people else (),
            cap=self.cap,
            existing_combos=frozenset(
                b.combo_key for b in stored if "," in b.combo_key
            ),
        )
        return not aligned(head, progress, compile_decisions(policy), stored)


def pending_view_entity_ids(
    entities: Sequence[BusinessEntityRecord],
    versions: dict[str, list[EntityVersionRecord]],
) -> set[str]:
    inventory = ViewInventory(entities, versions)
    return {entity.id for entity in entities if inventory.pending(entity)}
