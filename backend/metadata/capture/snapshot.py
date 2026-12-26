"""Native Debezium incremental snapshot progress, scoped to one active table."""
import re
from backend.metadata.capture.runtime_store import RuntimeBlocked

def signal_for(profile,table,operation_id):
    return {"id":operation_id,"type":"execute-snapshot","data":{"type":"incremental",
            "data-collections":[re.escape(profile.collection_id(table))]}}


def _decimal(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        return int(value)
    return None


def _record_notification(binding, operation, record, offset, collection):
    if (not isinstance(record, dict) or type(record.get("offset")) is not int or record["offset"] != offset
            or not isinstance(record.get("value"), dict)):
        return False
    value = record["value"]
    data = value.get("additional_data")
    timestamp = _decimal(value.get("timestamp"))
    if not isinstance(data, dict) or data.get("connector_name") != binding.scope["connector_name"] or not timestamp:
        return False
    kind, aggregate = value.get("type"), value.get("aggregate_type")
    if aggregate == "Initial Snapshot" and kind == "SKIPPED":
        if "scan" in operation:
            return False
        operation.pop("notification_phase", None)
        operation.pop("notification_timestamp", None)
        operation.pop("progress_sample", None)
        operation.pop("byte_sample", None)
        return True
    if (aggregate != "Incremental Snapshot" or value.get("id") != operation["id"]
            or record.get("key") != {"id": operation["id"]} or "completion" in operation):
        return False
    phase = operation.get("notification_phase")
    if timestamp < operation.get("notification_timestamp", 0):
        return False
    if kind == "STARTED" and phase is None:
        if data.get("data_collections") != collection:
            return False
    elif kind == "DATA_COLLECTIONS_RESOLVED" and phase == "STARTED":
        if data.get("data_collections") != collection:
            return False
    elif kind == "IN_PROGRESS" and phase in {"DATA_COLLECTIONS_RESOLVED", "IN_PROGRESS"}:
        if data.get("current_collection_in_progress") != collection:
            return False
    elif kind == "TABLE_SCAN_COMPLETED" and phase in {"DATA_COLLECTIONS_RESOLVED", "IN_PROGRESS"}:
        status, rows = data.get("status"), _decimal(data.get("total_rows_scanned"))
        if ("scan" in operation or data.get("scanned_collection") != collection
                or not ((status == "EMPTY" and rows == 0) or (status == "SUCCEEDED" and rows is not None and rows > 0))):
            return False
        operation["scan"] = dict(offset=offset, timestamp=timestamp, status=status, rows=rows)
    elif kind == "COMPLETED" and phase == "TABLE_SCAN_COMPLETED":
        operation["completion"] = dict(offset=offset, timestamp=timestamp)
    else:
        return False
    if kind in {"STARTED", "DATA_COLLECTIONS_RESOLVED", "IN_PROGRESS", "TABLE_SCAN_COMPLETED"}:
        previous = operation.get("byte_sample")
        if previous is None:
            legacy = operation.get("progress_sample", {})
            if "scanned_bytes" in legacy:
                # Earlier ledgers carried bytes forward under a later notification's timestamp.
                previous = {key: legacy[key] for key in ("scanned_bytes", "scan_total_bytes") if key in legacy}
                operation["byte_sample"] = previous
        operation["progress_sample"] = dict(offset=offset, timestamp=timestamp)
        measured = _decimal(data.get("scanned_bytes"))
        if measured is not None and (previous is None or measured >= previous["scanned_bytes"]):
            sample = dict(scanned_bytes=measured, offset=offset, timestamp=timestamp)
            total = _decimal(data.get("scan_total_bytes"))
            if "scan_total_bytes" not in data and previous is not None:
                total = previous.get("scan_total_bytes")
            if total and measured <= total:
                sample["scan_total_bytes"] = total
            operation["byte_sample"] = sample
    operation.update(notification_phase=kind, notification_timestamp=timestamp)
    return True

def advance(profile, scan, records):
    for offset, key, value in records:
        if offset!=scan["cursor"]:
            raise RuntimeBlocked("snapshot_notification_gap")
        scan["cursor"]+=1
        if not isinstance(value,dict) or value.get("id")!=scan["id"]:
            continue
        record=dict(offset=offset,key=key,value=value)
        if not _record_notification(profile,scan,record,offset,profile.collection_id(scan["binding"]["qualified_table"])):
            raise RuntimeBlocked("snapshot_notification_conflict")
        if scan.get("completion"):
            scan["state"]="catching_up"
            break
