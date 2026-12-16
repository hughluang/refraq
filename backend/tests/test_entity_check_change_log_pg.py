"""Recovery from drift between Entity metadata and the recording database."""

from dataclasses import replace

import pytest

from backend.entity import change_log
from backend.entity.entity_db import get_entity_engine
from backend.entity.store import get_entity_store
from backend.tests.test_entity_change_log_publish_pg import (
    _ARMED,
    _create,
    _current,
    _effective,
    _entries,
    _insert_sku,
    _open,
    _physical,
    _publish,
    _relation,
    _triggers,
    client,  # noqa: F401
    publish_database,  # noqa: F401
)

pytestmark = pytest.mark.integration


def test_check_change_log_reports_then_repairs_published_version(client):  # noqa: F811
    from backend.entity.check_change_log import check_change_log

    entity = _create(client, change_log_enabled=True)
    eid = entity["id"]
    old_id = entity["current_version"]["id"]
    old = _physical(entity["table_name"], 1, old_id)
    _publish(client, entity)
    previous = _effective(eid)
    version_id = _open(client, eid)["id"]
    _publish(client, _current(client, eid))
    current = _physical(entity["table_name"], 2, version_id)
    _insert_sku(current, "kept")
    store = get_entity_store()
    version = store.get_version(version_id)
    store.save_version(replace(version, change_log_policy="pending"))
    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql(f"DROP TABLE {_relation(old)}")
        conn.exec_driver_sql(f"DROP TRIGGER change_log_insert ON {_relation(current)}")
        conn.exec_driver_sql(f"ALTER TABLE {_relation(current)} DISABLE TRIGGER change_log_update")
        change_log.write_effective(conn, previous)
    report = check_change_log(eid)
    assert not report["ok"]
    assert report["missing_historical"] == [old]
    assert report["trigger_drift"][current] == ["change_log_insert", "change_log_update"]
    assert _effective(eid) == previous
    assert store.get_version(old_id).materialized_attributes
    with pytest.raises(ValueError, match="latest published"):
        check_change_log(eid, repair=old_id)
    assert check_change_log(eid, repair=version_id)["ok"]
    assert not store.get_version(old_id).materialized_attributes
    assert store.get_version(version_id).change_log_policy == "applied"
    assert _effective(eid).applied_version_id == version_id
    assert _triggers(current) == _ARMED
    assert len(_entries(eid)) == 1
    _insert_sku(current, "new")
    assert len(_entries(eid)) == 2
    assert check_change_log(eid, repair=version_id)["ok"]


def test_check_change_log_never_changes_retention_or_enables_recording(client):  # noqa: F811
    from backend.entity.check_change_log import check_change_log

    entity = _create(client, change_log_enabled=True, change_log_retention_days=7)
    _publish(client, entity)
    eid = entity["id"]
    version_id = entity["current_version"]["id"]
    effective = _effective(eid)
    for blocked in (replace(effective, retention_days=8), replace(effective, recording=False)):
        with get_entity_engine().begin() as conn:
            change_log.write_effective(conn, blocked)
        assert not check_change_log(eid)["ok"]
        with pytest.raises(ValueError, match="policy"):
            check_change_log(eid, repair=version_id)
        assert _effective(eid) == blocked


def test_check_change_log_refuses_publishing_and_misdirected_views(client):  # noqa: F811
    from backend.entity.check_change_log import check_change_log

    entity = _create(client, change_log_enabled=True)
    _publish(client, entity)
    eid = entity["id"]
    version_id = entity["current_version"]["id"]
    draft = _open(client, eid)
    store = get_entity_store()
    original = store.get_version(draft["id"])
    store.save_version(replace(original, publish_status="publishing"))
    assert check_change_log(eid)["publishing"]
    with pytest.raises(ValueError, match="publication in progress"):
        check_change_log(eid, repair=version_id)
    store.save_version(original)
    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql(f"DROP VIEW {_relation(entity['table_name'])}")
    assert not check_change_log(eid)["head_matches"]
    with pytest.raises(ValueError, match="serving head"):
        check_change_log(eid, repair=version_id)
