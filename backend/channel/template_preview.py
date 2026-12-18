"""Read execution history and bind author previews against one Channel Run.

History uses the snapshot and the selected attempt. Author previews use a submitted graph.
Executions match by node id. A container the node sits in contributes that
round's step, not the container's stored output. No node executes, no Source
is read, and nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from backend.channel.errors import ChannelRequestInvalid, ChannelRunNotFound
from backend.channel.graph import (
    _crosses_frame,
    _template_fields,
    ancestor_closure,
    execution_sort_key,
    template_site,
)
from backend.channel.nodes.spec import NodeType
from backend.channel.references import ChannelReferenceResolver
from backend.channel.run_store import (
    PREVIEW_LIST_CAP,
    ChannelRunRecord,
    NodeExecutionRecord,
    RunStore,
    output_preview_with_truncated,
)
from backend.channel.sandbox import ExpressionError, SandboxFailed, SandboxSession
from backend.channel.template import TemplateSyntaxError, TemplateTypeError, parse, render

__all__ = ["inspect_node", "node_sample", "preview_template"]

_OK_STATUSES = ("succeeded", "skipped")


@dataclass
class _Slot:
    node_id: str
    source: str
    state: str
    seq: int | None
    stored: Any
    totals: dict[str, int]
    error: dict[str, Any] | None
    referenced: bool
    ref: str
    name: str
    type_id: str
    preview_only: bool


@dataclass
class _Sample:
    scope: list[dict[str, Any]]
    config_changed: bool
    upstream: list[_Slot]
    node: dict[str, Any]


def preview_template(
    *,
    store: RunStore,
    run: ChannelRunRecord,
    catalog: Sequence[NodeType],
    graph: Mapping[str, Any],
    node_id: str,
    path: Sequence[str | int],
    scope: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    sample = _bind(store, run, graph, node_id, scope, None, catalog)
    site = template_site(graph, node_id, path, ChannelReferenceResolver(run.channel_id), catalog)
    if site is None:
        raise ChannelRequestInvalid("node_id and path do not name a template field")
    bindings = _bindings(sample.upstream)
    refused = next((item for item in site.problems if item.severity == "error"), None)
    if refused is not None:
        return _failed(refused.code, refused.detail, sample.scope, bindings)
    if site.value_schema is None:
        return _failed(
            "CHANNEL_REFERENCE_UNRESOLVED",
            "Declared value type does not resolve",
            sample.scope,
            bindings,
        )
    template = parse(site.text)
    named = _named_ids(template, graph)
    slots = {slot.node_id: slot for slot in sample.upstream}
    order = [
        str(node["id"])
        for node in graph["nodes"]
        if isinstance(node, dict) and "id" in node
    ]
    missing = [
        key
        for key in order
        if key in named and (key not in slots or slots[key].state == "not_recorded")
    ]
    context_missing = bool(template.contexts) and run.context is None
    if missing or context_missing:
        return {
            "state": "missing",
            "node_ids": missing,
            "context": context_missing,
            "scope": sample.scope,
            "bindings": bindings,
        }
    nodes = {
        str(node["id"]): node
        for node in graph["nodes"]
        if isinstance(node, dict) and "id" in node
    }
    try:
        with SandboxSession() as sandbox:
            if run.context is not None:
                sandbox.set_context(**run.context)
            for slot in sample.upstream:
                if slot.node_id not in named or slot.state == "not_recorded":
                    continue
                node = nodes[slot.node_id]
                sandbox.put_output(
                    ref=str(node["ref"]),
                    name=str(node["name"]),
                    output=slot.stored,
                )
            try:
                value = render(site.text, sandbox.evaluate, site.value_schema)
            except TemplateTypeError as exc:
                return _failed("CHANNEL_VALUE_TYPE_MISMATCH", str(exc), sample.scope, bindings)
            except (ExpressionError, SandboxFailed) as exc:
                return _failed("CHANNEL_NODE_FAILED", str(exc), sample.scope, bindings)
    except SandboxFailed as exc:
        return _failed("CHANNEL_SANDBOX_FAILED", str(exc), sample.scope, bindings)
    shown, truncated = output_preview_with_truncated(value)
    return {
        "state": "ok",
        "value": shown,
        "truncated": truncated,
        "scope": sample.scope,
        "bindings": bindings,
    }


def node_sample(
    *,
    store: RunStore,
    run: ChannelRunRecord,
    catalog: Sequence[NodeType],
    graph: Mapping[str, Any],
    node_id: str,
    scope: Sequence[Mapping[str, Any]] | None = None,
    container_round: int | None = None,
) -> dict[str, Any]:
    sample = _bind(store, run, graph, node_id, scope, container_round, catalog)
    return {
        "scope": sample.scope,
        "config_changed": sample.config_changed,
        "upstream": [_present_upstream(slot) for slot in sample.upstream],
        "node": sample.node,
    }


def _bind(
    store: RunStore,
    run: ChannelRunRecord,
    graph: Mapping[str, Any],
    node_id: str,
    scope: Sequence[Mapping[str, Any]] | None,
    container_round: int | None,
    catalog: Sequence[NodeType],
) -> _Sample:
    frames = _frames(graph, node_id, catalog)
    if frames is None:
        raise ChannelRequestInvalid("node_id is not a node of the graph")
    if scope is None:
        selected = store.latest_execution(run.job_id, node_id=node_id)
        resolved = (
            _scope_from_execution(store, run.job_id, selected)
            if selected is not None
            else _scope_from_frames(store, run.job_id, frames)
        )
    else:
        requested = _requested_scope(scope, frames)
        resolved = _scope_from_frames(store, run.job_id, frames, requested=requested)
        selected = _select_node(store, run.job_id, node_id, resolved)
    node = _nodes(graph)[node_id]
    upstream = _upstream(store, run.job_id, graph, node_id, resolved, catalog)
    presented = _present_node(selected)
    if container_round is not None and selected is not None:
        entries = _round_input(store, run.job_id, node, selected.seq, container_round, catalog)
        if entries:
            presented["input"] = {**(presented["input"] or {}), **entries}
    return _Sample(
        scope=resolved,
        config_changed=_config_changed(run.graph, node_id, node.get("config")),
        upstream=upstream,
        node=presented,
    )


def inspect_node(
    store: RunStore,
    run: ChannelRunRecord,
    node_id: str,
    *,
    seq: int | None,
    container_seq: int | None,
    round_index: int | None,
    container_round: int | None,
    catalog: Sequence[NodeType],
) -> tuple[NodeExecutionRecord | None, dict[str, Any]]:
    """Resolve an immutable run selection without a submitted graph or live references."""
    graph = run.graph
    job_id = run.job_id
    if graph is None:
        raise ChannelRunNotFound()
    frames = _frames(graph, node_id, catalog)
    if frames is None:
        raise ChannelRunNotFound()
    if (container_seq is None) != (round_index is None) or (
        seq is not None and container_seq is not None
    ):
        raise ChannelRequestInvalid("Choose an execution or a container execution and round")
    if container_seq is not None and round_index is not None:
        parent = store.get_execution(job_id, container_seq)
        if parent is None:
            raise ChannelRunNotFound()
        if parent.node_id not in frames or store.get_round(job_id, container_seq, round_index) is None:
            raise ChannelRequestInvalid("Unknown container frame or round")
        prefix = _scope_from_execution(store, job_id, parent)
        prefix.append(_level(store, job_id, parent.node_id, container_seq, round_index))
        scope = _scope_from_frames(store, job_id, frames, prefix=prefix)
        selected = _select_node(store, job_id, node_id, scope)
    else:
        if seq is None:
            selected = store.latest_execution(job_id, node_id=node_id)
        else:
            selected = store.get_execution(job_id, seq)
            if selected is None or selected.node_id != node_id:
                raise ChannelRunNotFound()
        scope = (
            _scope_from_execution(store, job_id, selected)
            if selected is not None
            else _scope_from_frames(store, job_id, frames)
        )
    if [level["container_node_id"] for level in scope] != frames:
        raise ChannelRunNotFound()
    upstream = _upstream(
        store, job_id, graph, node_id, scope, catalog,
        before=selected.seq if selected is not None else None,
    )
    round_input = None
    if selected is not None:
        round_input = _round_input(
            store, job_id, _nodes(graph)[node_id], selected.seq, container_round or 0, catalog,
        )
    return selected, {
        "scope": scope,
        "upstream": [_present_upstream(slot) for slot in upstream],
        "round_input": round_input,
        "output_totals": _output_totals(selected.output, selected.preview_totals) if selected else {},
    }


def _upstream(
    store: RunStore, job_id: str, graph: Mapping[str, Any], node_id: str,
    resolved: list[dict[str, Any]], catalog: Sequence[NodeType],
    *, before: int | None = None,
) -> list[_Slot]:
    by_id = _nodes(graph)
    node = by_id[node_id]
    referenced = _referenced_ids(graph, node, catalog)
    ancestors = ancestor_closure(graph, node_id)
    assert ancestors is not None  # _frames verified membership in this graph.
    ancestors.discard(node_id)
    ordered = _ordered_ancestors(graph, ancestors)
    ranked = [item for item in ordered if item in referenced]
    ranked.extend(item for item in ordered if item not in referenced)
    levels = {level["container_node_id"]: level for level in resolved}
    return [
        _ancestor_slot(
            store,
            job_id,
            by_id[item],
            levels,
            referenced=item in referenced,
            before=before,
        )
        for item in ranked
    ]


def _frames(
    graph: Mapping[str, Any], node_id: str, catalog: Sequence[NodeType]
) -> list[str] | None:
    by_id = _nodes(graph)
    if node_id not in by_id:
        return None
    containers = {item.type_id for item in catalog if item.container is not None}
    chain: list[str] = []
    seen = {node_id}
    current = node_id
    while True:
        parent = by_id[current].get("parent")
        if not isinstance(parent, str) or not parent or parent in seen or parent not in by_id:
            break
        seen.add(parent)
        if str(by_id[parent].get("type")) in containers:
            chain.append(parent)
        current = parent
    chain.reverse()
    return chain


def _requested_scope(
    raw: Sequence[Mapping[str, Any]],
    frames: list[str],
) -> dict[str, int]:
    if len(raw) != len(frames):
        raise ChannelRequestInvalid("scope does not match the node's container frames")
    parsed: dict[str, int] = {}
    for item, expected in zip(raw, frames, strict=True):
        if not isinstance(item, Mapping) or item.get("container_node_id") != expected:
            raise ChannelRequestInvalid("scope does not match the node's container frames")
        round_index = item.get("round")
        if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 0:
            raise ChannelRequestInvalid("round must be an integer greater than or equal to 0")
        parsed[expected] = round_index
    return parsed


def _scope_from_execution(store: RunStore, job_id: str, execution: NodeExecutionRecord) -> list[dict[str, Any]]:
    chain: list[tuple[str, int, int]] = []
    seen: set[int] = set()
    container_seq = execution.container_seq
    round_index = execution.round
    while container_seq is not None and container_seq not in seen:
        seen.add(container_seq)
        container = store.get_execution(job_id, container_seq)
        if container is None:
            break
        chain.append(
            (str(container.node_id), container_seq, 0 if round_index is None else int(round_index))
        )
        round_index = container.round
        container_seq = container.container_seq
    chain.reverse()
    return [
        _level(store, job_id, container_node_id, seq, index)
        for container_node_id, seq, index in chain
    ]


def _scope_from_frames(
    store: RunStore,
    job_id: str,
    frames: list[str],
    *,
    prefix: Sequence[dict[str, Any]] = (),
    requested: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Keep the selected outer chain and resolve each remaining frame within its parent."""
    levels = list(prefix)
    for node_id in frames[len(levels):]:
        parent = levels[-1] if levels else None
        chosen = None
        if parent is None or parent["container_seq"] is not None:
            chosen = store.latest_execution(
                job_id,
                node_id=node_id,
                container_seq=parent["container_seq"] if parent else None,
                round_index=parent["round"] if parent else None,
            )
        seq = chosen.seq if chosen else None
        index = requested[node_id] if requested is not None else None
        levels.append(_level(store, job_id, node_id, seq, index))
    return levels


def _level(
    store: RunStore,
    job_id: str,
    container_node_id: str,
    container_seq: int | None,
    round_index: int | None,
) -> dict[str, Any]:
    total = 0
    if container_seq is not None:
        items, total = store.query_rounds(job_id, container_seq, limit=1, offset=0)
        if round_index is None and total:
            if total > 1:
                items, _ = store.query_rounds(job_id, container_seq, limit=1, offset=total - 1)
            if not items:
                raise ChannelRunNotFound()
            round_index = items[0].round
    return {
        "container_node_id": container_node_id,
        "container_seq": container_seq if total else None,
        "round": round_index if round_index is not None else 0,
        "rounds_total": total,
    }


def _preferred(
    store: RunStore,
    job_id: str,
    *,
    node_id: str,
    level: Mapping[str, Any] | None,
    before: int | None,
) -> tuple[NodeExecutionRecord | None, str]:
    filters: dict[str, Any] = {"before": before}
    if level is not None:
        if level["container_seq"] is None:
            return None, "not_recorded"
        filters.update(container_seq=level["container_seq"], round_index=level["round"])
    best: NodeExecutionRecord | None = None
    for status in _OK_STATUSES:
        found = store.latest_execution(job_id, node_id=node_id, status=status, **filters)
        if found is not None and (best is None or found.seq > best.seq):
            best = found
    if best is not None:
        return best, "ok"
    failed = store.latest_execution(job_id, node_id=node_id, status="failed", **filters)
    if failed is not None:
        return failed, "failed"
    cancelled = store.latest_execution(job_id, node_id=node_id, status="cancelled", **filters)
    if cancelled is not None:
        return cancelled, "cancelled"
    return None, "not_recorded"


def _select_node(
    store: RunStore,
    job_id: str,
    node_id: str,
    scope: list[dict[str, Any]],
) -> NodeExecutionRecord | None:
    if not scope:
        return store.latest_execution(job_id, node_id=node_id)
    inner = scope[-1]
    if inner["container_seq"] is None:
        return None
    return store.latest_execution(
        job_id,
        node_id=node_id,
        container_seq=inner["container_seq"],
        round_index=inner["round"],
    )


def _ancestor_slot(
    store: RunStore,
    job_id: str,
    node: Mapping[str, Any],
    levels: Mapping[str, Mapping[str, Any]],
    *,
    referenced: bool,
    before: int | None,
) -> _Slot:
    node_id = str(node["id"])
    if node_id in levels:
        return _round_slot(store, job_id, node, levels[node_id], referenced=referenced)
    parent = node.get("parent")
    record, state = _preferred(
        store, job_id, node_id=node_id,
        level=levels.get(parent) if isinstance(parent, str) else None,
        before=before,
    )
    if record is None:
        return _filled_slot(
            node,
            source="execution",
            state="not_recorded",
            seq=None,
            stored=None,
            totals={},
            error=None,
            referenced=referenced,
            preview_only=False,
        )
    return _filled_slot(
        node,
        source="execution",
        state=state,
        seq=record.seq,
        stored=record.output,
        totals=dict(record.preview_totals or {}),
        error=_error(record),
        referenced=referenced,
        preview_only=bool(record.preview_only),
    )


def _round_slot(
    store: RunStore,
    job_id: str,
    node: Mapping[str, Any],
    level: Mapping[str, Any],
    *,
    referenced: bool,
) -> _Slot:
    seq = level["container_seq"]
    found = None if seq is None else store.get_round(job_id, seq, level["round"])
    if found is None:
        return _filled_slot(
            node,
            source="round_step",
            state="not_recorded",
            seq=None,
            stored=None,
            totals={},
            error=None,
            referenced=referenced,
            preview_only=False,
        )
    return _filled_slot(
        node,
        source="round_step",
        state="ok",
        seq=None,
        stored=found.step,
        totals=dict(found.step_totals or {}),
        error=None,
        referenced=referenced,
        preview_only=False,
    )


def _filled_slot(
    node: Mapping[str, Any],
    *,
    source: str,
    state: str,
    seq: int | None,
    stored: Any,
    totals: dict[str, int],
    error: dict[str, Any] | None,
    referenced: bool,
    preview_only: bool,
) -> _Slot:
    return _Slot(
        node_id=str(node["id"]),
        source=source,
        state=state,
        seq=seq,
        stored=stored,
        totals=totals,
        error=error,
        referenced=referenced,
        ref=str(node.get("ref")),
        name=str(node.get("name")),
        type_id=str(node.get("type")),
        preview_only=preview_only,
    )


def _present_upstream(slot: _Slot) -> dict[str, Any]:
    value, truncated, totals = _clip(slot.stored, slot.totals)
    return {
        "node_id": slot.node_id,
        "ref": slot.ref,
        "name": slot.name,
        "type_id": slot.type_id,
        "referenced": slot.referenced,
        "state": slot.state,
        "source": slot.source,
        "seq": slot.seq,
        "value": value,
        "truncated": truncated,
        "totals": totals,
        "error": slot.error,
        "preview_only": slot.preview_only,
    }


def _round_input(
    store: RunStore,
    job_id: str,
    node: Mapping[str, Any],
    seq: int,
    round_index: int,
    catalog: Sequence[NodeType],
) -> dict[str, Any] | None:
    """Read only declared Round Templates present on this recorded step."""
    spec = next(
        (item for item in catalog if item.type_id == str(node.get("type"))),
        None,
    )
    if spec is None or spec.container is None or not spec.container.round_templates:
        return None
    found = store.get_round(job_id, seq, round_index)
    if found is None:
        return None
    entries = {
        path: found.step[path]
        for path in spec.container.round_templates
        if path in found.step
    }
    return entries or None


def _present_node(record: NodeExecutionRecord | None) -> dict[str, Any]:
    if record is None:
        return {
            "state": "not_recorded",
            "seq": None,
            "status": None,
            "output": None,
            "output_truncated": False,
            "totals": {},
            "input": None,
            "input_totals": None,
            "error": None,
            "preview_only": False,
        }
    output, truncated, totals = _clip(record.output, record.preview_totals)
    if record.input is None:
        shown_input: Any = None
        input_totals = None
    else:
        shown_input, _input_truncated = output_preview_with_truncated(
            record.input, totals=record.input_totals
        )
        input_totals = record.input_totals
    return {
        "state": "ok" if record.status == "succeeded" else record.status,
        "seq": record.seq,
        "status": record.status,
        "output": output,
        "output_truncated": truncated,
        "totals": totals,
        "input": shown_input,
        "input_totals": input_totals,
        "error": _error(record),
        "preview_only": bool(record.preview_only),
    }


def _clip(value: Any, stored: Mapping[str, int] | None) -> tuple[Any, bool, dict[str, int]]:
    """Fold stored length maps with lists this response shortens.

    Stored ``preview_totals`` and ``step_totals`` already name every list the
    clipper walked, including lists that were not shortened. Those keys stay.
    A non-preview output stores an empty map, so an unshortened list adds nothing.
    """
    totals = _output_totals(value, stored)
    preview, truncated = output_preview_with_truncated(value, totals=stored)
    return preview, truncated, totals


def _output_totals(value: Any, stored: Mapping[str, int] | None) -> dict[str, int]:
    totals = {str(key): int(length) for key, length in (stored or {}).items()}
    for path, length in _shortened(value).items():
        current = totals.get(path)
        if current is None or length > current:
            totals[path] = length
    return totals


def _shortened(value: Any, path: str = "") -> dict[str, int]:
    found: dict[str, int] = {}
    if isinstance(value, list):
        if len(value) > PREVIEW_LIST_CAP:
            found[path] = len(value)
        for index, item in enumerate(value[:PREVIEW_LIST_CAP]):
            child = str(index) if path == "" else f"{path}.{index}"
            found.update(_shortened(item, child))
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            child = str(key) if path == "" else f"{path}.{key}"
            found.update(_shortened(item, child))
    return found


def _error(record: NodeExecutionRecord) -> dict[str, Any] | None:
    if record.error_code is None and record.error_message is None:
        return None
    return {"code": record.error_code, "message": record.error_message}


def _config_changed(snapshot: Any, node_id: str, submitted: Any) -> bool:
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("nodes"), list):
        return True
    for node in snapshot["nodes"]:
        if isinstance(node, dict) and str(node.get("id")) == node_id:
            return node.get("config") != submitted
    return True


def _referenced_ids(
    graph: Mapping[str, Any],
    node: Mapping[str, Any],
    catalog: Sequence[NodeType],
) -> set[str]:
    spec = next(
        (item for item in catalog if item.type_id == str(node.get("type"))),
        None,
    )
    config = node.get("config")
    if spec is None or not isinstance(config, dict):
        return set()
    found: set[str] = set()
    for text, _schema, _path in _template_fields(spec.config_schema, config, None, None):
        try:
            template = parse(text)
        except TemplateSyntaxError:
            continue
        found.update(_named_ids(template, graph))
    return found


def _named_ids(template: Any, graph: Mapping[str, Any]) -> set[str]:
    by_ref: dict[str, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or "id" not in node:
            continue
        by_ref.setdefault(str(node.get("ref")), []).append(str(node["id"]))
        by_name.setdefault(str(node.get("name")), []).append(str(node["id"]))
    found: set[str] = set()
    for ref in template.refs:
        found.update(by_ref.get(ref, ()))
    for name in template.node_names:
        found.update(by_name.get(name, ()))
    return found


def _nodes(graph: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(node["id"]): node
        for node in graph.get("nodes") or []
        if isinstance(node, dict) and "id" in node
    }


def _ordered_ancestors(graph: Mapping[str, Any], ancestors: set[str]) -> list[str]:
    by_id = _nodes(graph)
    incoming = {item: 0 for item in ancestors}
    outgoing: dict[str, list[str]] = {item: [] for item in ancestors}
    for edge in graph.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        source = edge.get("source")
        target = edge.get("target")
        if not isinstance(source, dict) or not isinstance(target, dict):
            continue
        source_id = str(source.get("node_id"))
        target_id = str(target.get("node_id"))
        if source_id not in ancestors or target_id not in ancestors:
            continue
        if source_id not in by_id or target_id not in by_id:
            continue
        if _crosses_frame(source_id, target_id, by_id):
            continue
        outgoing[source_id].append(target_id)
        incoming[target_id] += 1
    ready = [item for item, count in incoming.items() if count == 0]
    ordered: list[str] = []
    seen: set[str] = set()
    while ready:
        ready.sort(key=lambda item: _position(by_id[item]))
        current = ready.pop(0)
        if current in seen:
            continue
        seen.add(current)
        ordered.append(current)
        for child in outgoing[current]:
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    rest = [item for item in ancestors if item not in seen and item in by_id]
    rest.sort(key=lambda item: _position(by_id[item]))
    ordered.extend(rest)
    return ordered


def _position(node: Mapping[str, Any]) -> tuple[int, float, float, str]:
    raw = node.get("position")
    position = raw if isinstance(raw, dict) else {}

    def coordinate(axis: str) -> float:
        value = position.get(axis)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        return float(value)

    return execution_sort_key(
        {**node, "position": {"x": coordinate("x"), "y": coordinate("y")}},
        legacy_id_tiebreak=True,
    )


def _bindings(upstream: list[_Slot]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for slot in upstream:
        item: dict[str, Any] = {"node_id": slot.node_id, "source": slot.source}
        if slot.source == "execution" and slot.seq is not None:
            item["seq"] = slot.seq
        found.append(item)
    return found


def _failed(
    code: str,
    message: str,
    scope: list[dict[str, Any]],
    bindings: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "state": "failed",
        "code": code,
        "message": message,
        "scope": scope,
        "bindings": bindings,
    }
