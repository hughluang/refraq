"""Write a projected dataset or object array to one registered Source table."""

from __future__ import annotations

import time
from contextlib import closing, nullcontext
from itertools import batched
from typing import Any

from backend.channel.dataset_ref import DATASET_REFERENCE_SCHEMA
from backend.channel.dataset_registry import DatasetRegistry, get_dataset_store
from backend.channel.dataset_storage import get_dataset_storage
from backend.channel.item_limit import ITEM_LIMIT
from backend.channel.node_support import render_field
from backend.channel.nodes.spec import (
    ERROR_OUTPUT,
    MAIN_INPUT,
    MAIN_OUTPUT,
    EngineHooks,
    NodeResult,
    NodeType,
    OutputView,
    Problem,
    ReferenceResolver,
    object_schema,
)
from backend.channel.values import LIST_OF_OBJECTS
from backend.metadata.source_writes import WriteBatch, WriteError, write_source

__all__ = ["NODE_TYPE"]

_INPUT = {
    **DATASET_REFERENCE_SCHEMA,
    "type": ["array", "object"],
    "items": LIST_OF_OBJECTS["items"],
}
_OUTPUT = object_schema(
    {
        "inserted": {"type": ["integer", "null"]},
        "deleted": {"type": ["integer", "null"]},
        "elapsed_ms": {"type": "integer"},
        "table_created": {"type": "boolean"},
    },
    ["inserted", "deleted", "table_created", "elapsed_ms"],
)
_CHUNK_ROWS = 2000


def _check(config, resolver: ReferenceResolver):
    problems = []

    def reject(field, message):
        problems.append(Problem("CHANNEL_NODE_CONFIG_INVALID", message, path=(field,)))

    current = resolver.source_fingerprint(config["source_id"])
    if current is None:
        reject("source_id", "Select an active, configured Source.")
    elif current != config["target_fingerprint"]:
        reject("target_fingerprint", "Confirm the current Source location.")
    mapping = config.get("mapping", [])
    if config.get("mapping_mode") == "selected" and not mapping:
        reject("mapping", "Select at least one column.")
    if any(len({x[key] for x in mapping}) != len(mapping) for key in ("key", "column")):
        reject("mapping", "Each input and target name must occur once.")
    if config["mode"] == "append":
        if config.get("allow_empty_replace"):
            reject("allow_empty_replace", "Only Replace supports clearing a table.")
        if config.get("create_if_missing") and not config.get("primary_key"):
            reject("primary_key", "Append creation requires a primary key.")
    return problems


def _project(config, columns, count, chunks):
    expected = {c["name"] for c in columns}
    renames = {x["key"]: x["column"] for x in config.get("mapping", [])}
    if (count or expected) and not renames.keys() <= expected:
        raise WriteError("MAPPING", "A mapped input key is missing.")
    selected = config.get("mapping_mode") == "selected"
    included = [c for c in columns if not selected or c["name"] in renames]
    keys = [c["name"] for c in included]
    projected = [{**c, "name": renames.get(c["name"], c["name"])} for c in included]

    def rows():
        for chunk in chunks:
            out = []
            for ordinal, item in chunk:
                if set(item) != expected:
                    raise WriteError(
                        "MAPPING",
                        "Row fields differ from the declared columns.",
                        row_index=ordinal,
                    )
                out.append(tuple(item[k] for k in keys))
            yield out

    return WriteBatch(projected, count, rows())


def _execute(node, hooks: EngineHooks):
    c = node["config"]
    data, error = render_field(hooks, c["source"], _INPUT, path="source")
    if error is not None:
        return error
    started = time.monotonic()
    deadline = started + c.get("statement_timeout_sec", 300)

    def pulse():
        if hooks.cancelled() or hooks.superseded():
            raise WriteError("STOPPED", "Source write was interrupted.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WriteError("TIMEOUT", "Source write exceeded the operation timeout.")
        return max(1, int(remaining * 1000))

    try:
        if isinstance(data, list):
            if len(data) > ITEM_LIMIT:
                return NodeResult(
                    status="failed",
                    error_code="CHANNEL_ITEM_LIMIT_EXCEEDED",
                    error_message="Use a Dataset for large writes.",
                )
            columns = [{"name": key} for key in data[0]] if data else []
            count = len(data)
            stream = nullcontext(batched(enumerate(data), _CHUNK_ROWS))
        else:
            registry = DatasetRegistry(get_dataset_store(), get_dataset_storage())
            record, reason = registry.resolve_available(
                data["dataset_id"], run_id=hooks.run_id
            )
            if record is None:
                return NodeResult(
                    status="failed",
                    error_code="CHANNEL_DATASET_UNAVAILABLE",
                    error_message="Dataset is not available",
                    error_detail={"reason": reason},
                )
            columns, count = record.columns, record.row_count
            stream = closing(
                registry.iter_chunks(record, chunk_size=_CHUNK_ROWS, timeout_ms=pulse())
            )
        with stream as chunks:
            batch = _project(c, columns, count, chunks)
            pulse()
            output = write_source(
                c["source_id"],
                c["target_fingerprint"],
                c["table"],
                batch,
                mode=c["mode"],
                create=c.get("create_if_missing", False),
                primary_key=c.get("primary_key", []),
                allow_empty=c.get("allow_empty_replace", False),
                pulse=pulse,
            )
        output["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        return NodeResult(status="succeeded", output=output)
    except WriteError as exc:
        return NodeResult(
            status="failed",
            error_code=exc.code,
            error_message=exc.message,
            error_detail=exc.context,
        )
    except Exception:
        return NodeResult(
            status="failed",
            error_code="CHANNEL_NODE_FAILED",
            error_message="Cannot read the write input.",
        )


def _field(title, description, kind="string", **kwargs: Any):
    return {"title": title, "description": description, "type": kind, **kwargs}


NODE_TYPE = NodeType(
    type_id="write.source",
    family="write",
    label="Write Source",
    summary="Appends or replaces rows in a registered database table.",
    description="Writes a dataset or object array to a bound target. Each execution uses one data transaction.",
    trigger=False,
    inputs=(MAIN_INPUT,),
    outputs=(MAIN_OUTPUT, ERROR_OUTPUT),
    source_access=("source_id", "maintainer"),
    config_schema=object_schema(
        {
            "source": {
                **_field(
                    "Input data", "Dataset or object array template.", minLength=1
                ),
                "x-refraq-template": _INPUT,
            },
            "source_id": {
                **_field("Destination", "Registered database Source.", minLength=1),
                "x-refraq-ref": "source",
            },
            "target_fingerprint": _field(
                "Location", "Location confirmed by the author.", minLength=1
            ),
            "table": _field(
                "Table",
                "Unqualified table name in the Source scope.",
                minLength=1,
                maxLength=128,
            ),
            "mode": _field(
                "Mode",
                "Append by a unique key or replace all rows.",
                enum=["append", "replace"],
                default="append",
            ),
            "mapping_mode": _field(
                "Columns",
                "Include all or only selected columns.",
                enum=["all", "selected"],
                default="all",
            ),
            "mapping": _field(
                "Mapping",
                "Rename input keys before writing.",
                "array",
                items=object_schema(
                    {
                        "key": _field("Input key", "Original input name.", minLength=1),
                        "column": _field(
                            "Target column", "Destination column name.", minLength=1
                        ),
                    },
                    ["key", "column"],
                ),
            ),
            "create_if_missing": _field(
                "Create if missing",
                "Use typed Dataset columns for a new table.",
                "boolean",
                default=False,
            ),
            "primary_key": _field(
                "Primary key",
                "Target names for new tables only.",
                "array",
                uniqueItems=True,
                items={"type": "string", "minLength": 1},
            ),
            "allow_empty_replace": _field(
                "Allow empty replacement",
                "Permit deletion of all rows for empty input.",
                "boolean",
                default=False,
            ),
            "statement_timeout_sec": _field(
                "Database timeout",
                "Operation budget in seconds.",
                "integer",
                minimum=1,
                maximum=3600,
                default=300,
            ),
        },
        ["source", "source_id", "target_fingerprint", "table", "mode"],
    ),
    output_view=OutputView(
        kind="counts", metrics=("inserted", "deleted", "table_created", "elapsed_ms")
    ),
    execute=_execute,
    check=_check,
    refine=lambda *_: {"main": _OUTPUT, "error": None},
)
