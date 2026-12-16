"""Eligibility for publishing a projection of the current Entity Table."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.entity.access.dsl import rule_warnings
from backend.entity.access.seed import ALL_CLEAR_KEY
from backend.entity.access.store import get_access_store
from backend.entity.dictionary_binding import freeze_publish_bindings
from backend.entity.errors import EntityAttributeInvalid, EntityPreserveRowsIneligible
from backend.entity.lifecycle import PUBLISHING, UNPUBLISHED, current_version_of, latest_published_of
from backend.entity.records import BusinessEntityRecord, EntityVersionRecord, attribute_to_dict
from backend.entity.reference_binding import freeze_reference_bindings
from backend.entity.store import get_entity_store
from backend.entity.table_name import table_present


@dataclass
class PreservationCheck:
    source: EntityVersionRecord | None
    removed_attributes: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    affected_policies: dict[str, list[str]] = field(default_factory=dict)


def require_preserve_rows(
    entity: BusinessEntityRecord,
    version: EntityVersionRecord,
    *,
    effective: tuple[bool, int | None],
) -> EntityVersionRecord:
    check = check_preserve_rows(entity, version, effective=effective)
    if check.blockers or check.source is None:
        raise EntityPreserveRowsIneligible(
            "Cannot preserve rows: " + ", ".join(check.blockers)
        )
    return check.source


def check_preserve_rows(
    entity: BusinessEntityRecord,
    version: EntityVersionRecord,
    *,
    effective: tuple[bool, int | None],
) -> PreservationCheck:
    versions = get_entity_store().list_all_versions(entity.id)
    previous = latest_published_of(versions)
    check = PreservationCheck(previous)
    current = current_version_of(versions)
    if (
        current is None or current.id != version.id
        or version.publish_status not in {UNPUBLISHED, PUBLISHING}
        or entity.deprecated_at is not None
        or previous is None or not table_present(previous)
    ):
        check.blockers.append("no_successor")
        return check
    kept = {attr.name for attr in version.attributes}
    removed = [attr for attr in previous.attributes if attr.name not in kept]
    check.removed_attributes = [attr.name for attr in removed]
    if (
        not kept or not removed or any(attr.business_key for attr in removed)
        or [attribute_to_dict(a) for a in previous.attributes if a.name in kept]
        != [attribute_to_dict(a) for a in version.attributes]
    ):
        check.blockers.append("shape_changed")
    if previous.change_log_policy == "pending":
        check.blockers.append("policy_pending")
    policy = (previous.change_log_enabled, previous.change_log_retention_days)
    if (
        policy != (version.change_log_enabled, version.change_log_retention_days)
        or policy != effective
    ):
        check.blockers.append("policy_changed")
    if not _same_bindings(previous, version):
        check.blockers.append("bindings_changed")
    if removed:
        check.affected_policies = _policy_references(
            previous, frozenset(a.attribute_id for a in removed if a.attribute_id)
        )
        if any(check.affected_policies.values()):
            check.blockers.append("access_dependencies")
    return check


def _same_bindings(previous: EntityVersionRecord, version: EntityVersionRecord) -> bool:
    try:
        references = freeze_reference_bindings(
            get_entity_store(), version.attributes, entity_id=version.entity_id
        )
        dictionaries = freeze_publish_bindings(version.attributes)
    except EntityAttributeInvalid:
        return False
    for name, binding in dictionaries.items():
        prior = previous.dictionary_snapshots.get(name) or {}
        if set(prior.get("codes", [])) != set(binding["codes"]):
            return False
    return all(
        previous.reference_snapshots.get(name) == binding
        for name, binding in references.items()
    )


def _policy_references(
    previous: EntityVersionRecord, removed: frozenset[str]
) -> dict[str, list[str]]:
    store = get_access_store()
    entity_id = previous.entity_id
    retained = frozenset(
        a.attribute_id for a in previous.attributes
        if a.attribute_id and a.attribute_id not in removed
    )

    def affected_rule(rule: dict[str, Any] | None) -> bool:
        return any(
            warning.attribute_id in removed
            for warning in rule_warnings(rule, visible_attribute_ids=retained)
        )

    profiles = []
    for profile in store.profiles(entity_id):
        columns = {c["attribute_id"]: c["level"] for c in profile.columns}
        if profile.key == ALL_CLEAR_KEY:
            # Publish refreshes this shared profile. Its projection must only narrow.
            if any(columns.get(key) != "clear" for key in retained):
                profiles.append(profile.id)
        elif removed.intersection(columns):
            profiles.append(profile.id)
    return {
        "profiles": profiles,
        "grants": [
            g.id for g in store.grants(entity_id)
            if g.profile_id in profiles or affected_rule(g.row_rule)
        ],
        "restrictions": [
            r.id for r in store.restrictions(entity_id)
            if affected_rule(r.row_rule) or removed.intersection(r.deny_columns)
            or any(c["attribute_id"] in removed for c in r.ceilings)
        ],
    }
