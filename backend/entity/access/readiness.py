"""Whether a Profile View is current, and the enqueue when a read finds it is not.

Data-plane reads and historical reads share this. Policy editing stays in
``access.service``.
"""

from __future__ import annotations

from datetime import timedelta

from backend.admin.subjects import user_group_ids
from backend.admin.user_store import get_user_store
from backend.core.time import utc_now
from backend.entity.access.alignment import matches
from backend.entity.access.compiler import Outcome
from backend.entity.access.errors import EntityAccessInvalid, EntityAccessPending
from backend.entity.access.facts import Person
from backend.entity.access.jobs import enqueue_view_job, failed_recently
from backend.entity.access.plan import Head
from backend.entity.access.store import get_access_store

_SYSTEM_RETRY_AFTER = timedelta(seconds=60)


def _person(user_id: str) -> Person:
    user = get_user_store().get_by_id(user_id)
    if user is None:
        raise EntityAccessInvalid(f"unknown user '{user_id}'")
    return Person(
        user_id=user.id,
        role_ids=tuple(sorted(user.role_ids)),
        group_ids=user_group_ids(user.id),
    )


def view_ready(head: Head, outcome: Outcome, revision: int) -> bool:
    """True when nothing is left to generate for this outcome at this revision."""
    if outcome.shape is None or head.physical is None:
        return True
    store = get_access_store()
    if store.views_revision(head.entity_id) != revision:
        return False
    return any(
        matches(item, head, revision, outcome.shape)
        for item in store.bindings(head.entity_id)
    )


def _ensure_generated(
    head: Head, outcome: Outcome, revision: int, *, user_id: str
) -> None:
    if view_ready(head, outcome, revision):
        return
    if failed_recently(head.entity_id, now=utc_now(), within=_SYSTEM_RETRY_AFTER):
        raise EntityAccessPending("access configuration generation failed; retrying later")
    enqueue_view_job(
        head.entity_id,
        policy_revision=revision,
        trigger_kind="system",
        trigger_ref=user_id,
        created_by=None,
        label=head.table_name,
    )
    raise EntityAccessPending("access configuration generating")
