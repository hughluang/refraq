"""Checkpoint commit node type."""

from __future__ import annotations

from typing import Any, Mapping

from backend.channel.nodes.spec import (
    MAIN_INPUT,
    MAIN_OUTPUT,
    EngineHooks,
    NodeResult,
    NodeType,
    OutputView,
    object_schema,
)

__all__ = ["NODE_TYPE"]

_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["applied", "committed", "cursors"],
    "properties": {
        "applied": {"type": "boolean"},
        "committed": {"type": "integer", "minimum": 0},
        "cursors": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["node_id", "stream", "sequence"],
                "properties": {
                    "node_id": {"type": "string"},
                    "stream": {"type": "string"},
                    "sequence": {"type": "integer"},
                },
            },
        },
    },
}


def _refine(
    config: Mapping[str, Any],
    upstream: Mapping[str, Any],
    resolver: Any,
) -> dict[str, Any]:
    del config, upstream, resolver
    return {"main": _OUTPUT}


def _execute(node: Mapping[str, Any], hooks: EngineHooks) -> NodeResult:
    config = node["config"]
    raw_ids = config.get("node_ids")
    node_ids = (
        [str(item) for item in raw_ids]
        if isinstance(raw_ids, list) and raw_ids
        else None
    )
    applied, cursors = hooks.checkpoints.commit(node_ids)
    return NodeResult(
        status="succeeded",
        output={
            "applied": applied,
            "committed": len(cursors),
            "cursors": [
                {
                    "node_id": cursor.node_id,
                    "stream": cursor.stream,
                    "sequence": cursor.sequence,
                }
                for cursor in cursors
            ],
        },
    )


NODE_TYPE = NodeType(
    type_id="state.checkpoint",
    family="state",
    label="Commit Checkpoints",
    summary="Commits proposed Change Log checkpoints for this run.",
    description=(
        "Advances durable checkpoints using positions already proposed during "
        "this run, without waiting for the entire run to finish. Use inside an "
        "Until loop after downstream delivery succeeds for a batch. Partial runs "
        "with a stop node do not commit."
    ),
    trigger=False,
    inputs=(MAIN_INPUT,),
    outputs=(MAIN_OUTPUT,),
    config_schema=object_schema(
        {
            "node_ids": {
                "type": "array",
                "title": "Checkpoint nodes",
                "description": (
                    "Optional Read Changes or Changes Dataset node ids to commit. "
                    "Absent or empty commits every checkpoint proposed so far in this run."
                ),
                "items": {"type": "string", "minLength": 1},
                "uniqueItems": True,
            },
        },
        [],
    ),
    output_view=OutputView(kind="record", metrics=("committed",)),
    execute=_execute,
    refine=_refine,
)
