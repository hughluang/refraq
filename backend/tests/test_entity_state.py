"""Pure lifecycle and pillar-health derivation."""

from datetime import datetime, timezone

from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
from backend.entity.state import (
    KnownPillarHealth,
    KnownSeverity,
    UnknownPillarHealth,
    derive_entity_state,
    fold_pillar_health,
    status_of,
)


def _entity(**kwargs) -> BusinessEntityRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    base = dict(
        id="ent_1",
        table_name="material",
        name="Material",
        description="",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    base.update(kwargs)
    return BusinessEntityRecord(**base)


def _version(**kwargs) -> EntityVersionRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    base = dict(
        id="v1",
        entity_id="ent_1",
        version=1,
        attributes=[],
        materialized_attributes=[{"name": "sku"}],
        publish_status="published",
        latest_reconcile_job_id="job_1",
        created_at=now,
        updated_at=now,
    )
    base.update(kwargs)
    return EntityVersionRecord(**base)


def test_fold_unknown_does_not_outrank_healthy():
    folded = fold_pillar_health(
        [
            UnknownPillarHealth("NO_VOLUME_SNAPSHOT"),
            KnownPillarHealth(KnownSeverity.HEALTHY, None),
        ]
    )
    status, reason = status_of(folded)
    assert status == "healthy"
    assert reason is None


def test_fold_all_unknown_stays_unknown():
    folded = fold_pillar_health(
        [UnknownPillarHealth("NO_TRAFFIC"), UnknownPillarHealth("NOT_PUBLISHED")]
    )
    status, reason = status_of(folded)
    assert status == "unknown"
    assert reason == "NOT_PUBLISHED"


def test_fold_unhealthy_wins():
    folded = fold_pillar_health(
        [
            KnownPillarHealth(KnownSeverity.ATTENTION, "ERRORS_OBSERVED"),
            KnownPillarHealth(KnownSeverity.UNHEALTHY, "PUBLISH_FAILED"),
            UnknownPillarHealth("NO_VOLUME_SNAPSHOT"),
        ]
    )
    status, reason = status_of(folded)
    assert status == "unhealthy"
    assert reason == "PUBLISH_FAILED"


def test_metadata_head_requires_a_live_table_and_ignores_a_later_empty_publish():
    older = _version(id="v1", version=1)
    newer = _version(
        id="v2",
        version=2,
        materialized_attributes=[],
        latest_reconcile_job_id="job_2",
    )
    state = derive_entity_state(_entity(), [newer, older])
    assert state.metadata_head is not None
    assert state.metadata_head.id == "v1"
    assert state.head_physical_table == "material__v1__v1"
    assert state.alignments["v1"].is_serving_head is True
    assert state.alignments["v1"].can_drop_table is False
    assert state.alignments["v2"].can_drop_table is False
    assert state.list_status == "serving"


def test_superseded_table_can_drop_while_head_cannot():
    head = _version(id="v2", version=2)
    old = _version(id="v1", version=1, latest_reconcile_job_id="job_old")
    state = derive_entity_state(_entity(), [old, head])
    assert state.metadata_head is not None and state.metadata_head.id == "v2"
    assert state.alignments["v1"].can_drop_table is True
    assert state.alignments["v2"].can_drop_table is False


def test_deprecated_entity_retains_every_table():
    version = _version()
    state = derive_entity_state(
        _entity(deprecated_at=datetime(2026, 2, 1, tzinfo=timezone.utc)),
        [version],
    )
    assert state.metadata_head is None
    assert state.list_status == "deprecated"
    assert state.alignments["v1"].can_drop_table is True
    assert state.alignments["v1"].is_serving_head is False


def test_failed_draft_is_publish_failed_and_retryable():
    draft = _version(
        publish_status="unpublished",
        materialized_attributes=[],
        latest_reconcile_job_id="job_fail",
    )
    state = derive_entity_state(
        _entity(), [draft], reconcile_jobs={"job_fail": "failed"}
    )
    assert state.publish_failed is True
    assert state.list_status == "not_serving"
    status, reason = status_of(state.structure)
    assert status == "unhealthy"
    assert reason == "PUBLISH_FAILED"
    assert state.alignments["v1"].retry_action == "publish"


def test_pending_policy_without_a_failed_job_is_attention():
    published = _version(change_log_policy="pending")
    state = derive_entity_state(
        _entity(), [published], reconcile_jobs={"job_1": "succeeded"}
    )
    assert state.publish_failed is False
    assert state.change_log_policy_pending is True
    status, reason = status_of(state.structure)
    assert status == "attention"
    assert reason == "CHANGE_LOG_POLICY_PENDING"
    assert state.alignments["v1"].retry_action == "retry_change_log_policy"


def test_pending_policy_with_failed_job_is_unhealthy():
    published = _version(change_log_policy="pending")
    state = derive_entity_state(
        _entity(), [published], reconcile_jobs={"job_1": "failed"}
    )
    status, reason = status_of(state.structure)
    assert status == "unhealthy"
    assert reason == "PUBLISH_FAILED"


def test_inflight_policy_retry_is_not_offered():
    published = _version(change_log_policy="pending")
    state = derive_entity_state(
        _entity(), [published], reconcile_jobs={"job_1": "running"}
    )
    assert state.alignments["v1"].retry_action is None
    status, _reason = status_of(state.structure)
    assert status == "attention"


def test_views_pending_on_a_serving_head_is_attention():
    state = derive_entity_state(_entity(), [_version()], views_pending=True)
    status, reason = status_of(state.structure)
    assert status == "attention"
    assert reason == "VIEWS_PENDING"


def test_never_published_is_unknown():
    draft = _version(publish_status="unpublished", materialized_attributes=[], latest_reconcile_job_id=None)
    state = derive_entity_state(_entity(), [draft])
    status, reason = status_of(state.structure)
    assert status == "unknown"
    assert reason == "NOT_PUBLISHED"
    assert state.alignments["v1"].retry_action is None


def test_guard_entity_disposal_blocks_deprecated_head_drop_in_use():
    import pytest

    from backend.entity.channel_links import (
        EntityChannelLinkSummary,
        EntityChannelLinkTarget,
        bind_channel_link_port,
        guard_entity_disposal,
    )
    from backend.entity.errors import EntityInUse

    deprecated = _entity(deprecated_at=datetime(2026, 2, 1, tzinfo=timezone.utc))
    old = _version(id="v1", version=1)
    head = _version(id="v2", version=2)

    class _Links:
        def links_for_entities(self, entity_ids, *, user):  # type: ignore[no-untyped-def]
            return {
                deprecated.id: EntityChannelLinkSummary(
                    reads=(EntityChannelLinkTarget(channel_id="ch_1"),)
                )
            }

    bind_channel_link_port(_Links())
    try:
        with pytest.raises(EntityInUse):
            guard_entity_disposal(
                deprecated, [old, head], mode="drop", version_id="v2"
            )
        # Empty superseded table remains droppable while channels reference the Entity.
        guard_entity_disposal(
            deprecated, [old, head], mode="drop", version_id="v1"
        )
    finally:
        bind_channel_link_port(None)


def test_service_pillar_ignores_client_4xx_errors():
    from backend.entity.access.records import (
        OUTCOME_OK,
        LogAggregateFacts,
        LogVerbOutcomeCount,
    )
    from backend.entity.monitoring.pillars import PillarContext, evaluate_pillars

    ent = _entity()
    v1 = _version()
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    empty_facts = LogAggregateFacts(
        counts=(),
        p95_overall_ms=None,
        p95_by_entity_ms={},
        last_write_ok_by_entity={},
        actors=(),
        sql_digests=(),
        hourly=(),
    )
    ctx_4xx = PillarContext(
        now=now,
        entities=[ent],
        versions_by_entity={ent.id: [v1]},
        current_by_entity={ent.id: v1},
        pending_view_ids=set(),
        log_facts=empty_facts,
        channel_links={},
        volumes_by_entity={},
        inbound_refs_by_entity={},
        counts_by_entity={
            ent.id: [
                LogVerbOutcomeCount(ent.id, "query", OUTCOME_OK, 5, 10, now),
                LogVerbOutcomeCount(ent.id, "query", "REQUEST_INVALID", 5, 0, now),
                LogVerbOutcomeCount(ent.id, "sql", "ENTITY_SQL_INVALID", 3, 0, now),
            ]
        },
    )
    service_4xx = evaluate_pillars(ctx_4xx)[ent.id]["service"]
    assert service_4xx.status == "healthy"
    assert service_4xx.detail["errors"] == 0
    assert service_4xx.detail["service_errors"] == 0
    assert service_4xx.detail["caller_rejects"] == 8

    ctx_5xx = PillarContext(
        now=now,
        entities=[ent],
        versions_by_entity={ent.id: [v1]},
        current_by_entity={ent.id: v1},
        pending_view_ids=set(),
        log_facts=empty_facts,
        channel_links={},
        volumes_by_entity={},
        inbound_refs_by_entity={},
        counts_by_entity={
            ent.id: [
                LogVerbOutcomeCount(ent.id, "query", OUTCOME_OK, 5, 10, now),
                LogVerbOutcomeCount(ent.id, "query", "ENTITY_ACCESS_PENDING", 1, 0, now),
            ]
        },
    )
    service_5xx = evaluate_pillars(ctx_5xx)[ent.id]["service"]
    assert service_5xx.status == "attention"
    assert service_5xx.reason_code == "ERRORS_OBSERVED"
    assert service_5xx.detail["errors"] == 1
    assert service_5xx.detail["service_errors"] == 1
    assert service_5xx.detail["caller_rejects"] == 0
