"""Native incremental snapshot notification progress."""

from uuid import uuid4

import pytest

from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.snapshot import advance, signal_for


class Profile:
    scope = {"connector_name": "orders"}

    def collection_id(self, table):
        return table


def note(operation, kind, timestamp, **data):
    return {"id": operation, "type": kind, "aggregate_type": "Incremental Snapshot",
            "timestamp": timestamp, "additional_data": {"connector_name": "orders", **data}}


def test_signal_and_completion_reach_catching_up():
    operation = str(uuid4())
    profile = Profile()
    assert signal_for(profile, "public.orders", operation)["id"] == operation
    scan = dict(id=operation, binding={"qualified_table": "public.orders"}, cursor=0, state="snapshotting")
    advance(profile, scan, [
        (0, {"id": operation}, note(operation, "STARTED", 1, data_collections="public.orders")),
        (1, {"id": operation}, note(operation, "DATA_COLLECTIONS_RESOLVED", 2, data_collections="public.orders")),
        (2, {"id": operation}, note(operation, "TABLE_SCAN_COMPLETED", 3, scanned_collection="public.orders",
                                    status="SUCCEEDED", total_rows_scanned=4)),
        (3, {"id": operation}, note(operation, "COMPLETED", 4)),
    ])
    assert scan["state"] == "catching_up" and scan["completion"]["offset"] == 3


def test_notification_gap_is_rejected():
    operation = str(uuid4())
    scan = dict(id=operation, binding={"qualified_table": "public.orders"}, cursor=0, state="snapshotting")
    with pytest.raises(RuntimeBlocked, match="snapshot_notification_gap"):
        advance(Profile(), scan, [(1, {"id": operation}, note(operation, "STARTED", 1, data_collections="public.orders"))])
