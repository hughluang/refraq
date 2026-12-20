"""Pure graph validation for a Data Channel draft.

`validate` reports every problem it finds. It does not read stores; callers
pass a reference resolver. Every cycle is illegal. A container frame is the
set of nodes whose parent is a container node type. An edge may enter a frame
only from that container's each port. Ancestors walk incoming edges and skip
edges that cross a frame.
"""

from __future__ import annotations

import keyword
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from jsonschema import Draft202012Validator

from backend.channel.nodes import list_node_types
from backend.channel.nodes.spec import (
    NodeType,
    Problem,
    ReferenceResolver,
    SubchannelContract,
)
from backend.channel.subchannel import param_input_schema
from backend.channel.template import (
    TemplateSyntaxError,
    TemplateTypeError,
    parse,
    static_check,
)
from backend.channel.values import attribute_value_schema

__all__ = [
    "RefinedPort",
    "TemplateSite",
    "execution_sort_key",
    "refine_ports",
    "template_site",
    "validate",
    "withdrawn_input_problems",
]

_RESERVED_REFS = frozenset({"nodes", "channel", "run", "platform"})

_WHITE = 0
_GRAY = 1
_BLACK = 2


@dataclass(frozen=True, slots=True)
class RefinedPort:
    node_id: str
    port: str
    direction: str
    coarse_type: str
    schema: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class TemplateSite:
    text: str
    value_schema: dict[str, Any] | None
    problems: tuple[Problem, ...]


def execution_sort_key(node: Mapping[str, Any]) -> tuple[int, str]:
    return node["execution_order"], str(node["id"])


def validate(
    graph: Mapping[str, Any],
    resolver: ReferenceResolver,
    catalog: Sequence[NodeType] | None = None,
) -> list[Problem]:
    types = list(catalog) if catalog is not None else list_node_types()
    by_type = {item.type_id: item for item in types}
    nodes = list(graph["nodes"])
    edges = list(graph["edges"])
    by_id = {str(node["id"]): node for node in nodes}
    problems: list[Problem] = []
    problems.extend(_name_problems(nodes))
    problems.extend(_ref_problems(nodes))
    problems.extend(_policy_problems(nodes, by_type))
    problems.extend(_type_and_config_problems(nodes, by_type))
    problems.extend(_configuration_problems(nodes, by_type, resolver))
    problems.extend(_expression_problems(nodes, edges, by_id, by_type, resolver))
    problems.extend(_edge_problems(edges, by_id, by_type))
    problems.extend(_trigger_problems(nodes, edges, by_id, by_type))
    problems.extend(_respond_problems(nodes, edges, by_id, by_type))
    problems.extend(_return_problems(nodes, by_type))
    problems.extend(_reachability_problems(nodes, edges, by_id, by_type))
    problems.extend(_cycle_problems(nodes, edges, by_id))
    problems.extend(_container_frame_problems(nodes, edges, by_id, by_type))
    problems.extend(_reference_problems(nodes, by_type, resolver))
    problems.extend(_subchannel_call_problems(nodes, by_type, resolver))
    problems.extend(_settings_problems(graph["settings"], resolver))
    return problems


def withdrawn_input_problems(graph: Mapping[str, Any]) -> list[Problem]:
    """Reject retired inputs on draft save, which otherwise permits incomplete graphs."""
    problems: list[Problem] = []
    for node in graph["nodes"]:
        node_type = node["type"]
        if node_type == "read.mirror":
            path = ("type",)
        elif node_type in {"read.changes", "volume.changes_dataset"} and "source" in node["config"]:
            path = ("config", "source")
        else:
            continue
        problems.append(Problem(
            "CHANNEL_NODE_INPUT_WITHDRAWN",
            "Source Mirror inputs are unavailable in Data Channels",
            node_id=node["id"],
            path=path,
        ))
    return problems


def _name_problems(nodes: list[dict[str, Any]]) -> list[Problem]:
    seen: set[str] = set()
    problems: list[Problem] = []
    for node in nodes:
        name = str(node["name"])
        if name in seen:
            problems.append(
                Problem(
                    "CHANNEL_NODE_NAME_DUP",
                    "Node name is duplicated",
                    node_id=str(node["id"]),
                )
            )
        else:
            seen.add(name)
    return problems


def _ref_problems(nodes: list[dict[str, Any]]) -> list[Problem]:
    seen: set[str] = set()
    problems: list[Problem] = []
    for node in nodes:
        ref = node.get("ref")
        node_id = str(node["id"])
        if (
            not isinstance(ref, str)
            or not ref.isidentifier()
            or keyword.iskeyword(ref)
            or ref.startswith("_")
            or ref in _RESERVED_REFS
        ):
            problems.append(
                Problem(
                    "CHANNEL_NODE_REF_INVALID",
                    "Node ref is not a usable Python identifier",
                    node_id=node_id,
                )
            )
            continue
        if ref in seen:
            problems.append(
                Problem(
                    "CHANNEL_NODE_REF_INVALID",
                    "Node ref is duplicated",
                    node_id=node_id,
                )
            )
        else:
            seen.add(ref)
    return problems


def _policy_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    problems: list[Problem] = []
    for node in nodes:
        if node.get("on_error", "stop") != "error_output":
            continue
        spec = by_type.get(str(node.get("type")))
        if spec is not None and any(port.port == "error" for port in spec.outputs):
            continue
        problems.append(
            Problem(
                "CHANNEL_NODE_POLICY_UNSUPPORTED",
                "on_error error_output requires an error output",
                node_id=str(node["id"]),
            )
        )
    return problems


def _expression_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
    resolver: ReferenceResolver,
) -> list[Problem]:
    problems: list[Problem] = []
    ancestors = _ancestors(by_id, edges)
    for node in nodes:
        spec = by_type.get(str(node["type"]))
        if spec is None or not isinstance(node.get("config"), dict):
            continue
        node_id = str(node["id"])
        upstream = ancestors.get(node_id, set())
        for text, value_schema, path in _template_fields(
            spec.config_schema,
            node["config"],
            None,
            resolver,
        ):
            problems.extend(
                _template_problems(
                    text, value_schema, node_id, upstream, by_id, path, spec
                )
            )
    return problems


def template_site(
    graph: Mapping[str, Any],
    node_id: str,
    path: Sequence[str | int],
    resolver: ReferenceResolver,
    catalog: Sequence[NodeType] | None = None,
) -> TemplateSite | None:
    """The template at `path` in one node's configuration, as validation sees it.

    `None` when the node or the path does not name a template field.
    """
    by_id = {str(node["id"]): node for node in graph["nodes"]}
    node = by_id.get(node_id)
    if node is None or not isinstance(node.get("config"), dict):
        return None
    types = list(catalog) if catalog is not None else list_node_types()
    spec = next((item for item in types if item.type_id == node["type"]), None)
    if spec is None:
        return None
    upstream = _ancestors(by_id, list(graph["edges"])).get(node_id, set())
    wanted = tuple(path)
    for text, value_schema, found in _template_fields(
        spec.config_schema, node["config"], None, resolver
    ):
        if found == wanted:
            problems = _template_problems(
                text, value_schema, node_id, upstream, by_id, found, spec
            )
            return TemplateSite(text, value_schema, tuple(problems))
    return None


def _template_upstream(
    node_id: str,
    upstream: set[str],
    by_id: Mapping[str, Mapping[str, Any]],
    path: tuple[str | int, ...],
    spec: NodeType,
) -> set[str]:
    """Nodes a template may name.

    Ancestors only, except a Round Template path, which may also name that
    Container's direct children.
    """
    allowed = set(upstream)
    templates = () if spec.container is None else spec.container.round_templates
    if len(path) == 1 and path[0] in templates:
        for other_id, other in by_id.items():
            if other.get("parent") == node_id:
                allowed.add(str(other_id))
    return allowed


def _template_problems(
    text: str,
    value_schema: dict[str, Any] | None,
    node_id: str,
    upstream: set[str],
    by_id: dict[str, dict[str, Any]],
    path: tuple[str | int, ...],
    spec: NodeType,
) -> list[Problem]:
    try:
        template = parse(text)
    except TemplateSyntaxError:
        return [
            Problem(
                "CHANNEL_EXPRESSION_INVALID",
                "A template expression does not parse",
                node_id=node_id,
                path=path,
            )
        ]
    problems: list[Problem] = []
    allowed = _template_upstream(node_id, upstream, by_id, path, spec)
    by_ref = {str(item.get("ref")): str(item["id"]) for item in by_id.values()}
    by_name = {str(item.get("name")): str(item["id"]) for item in by_id.values()}
    for ref in template.refs:
        target = by_ref.get(ref)
        if target is None or target not in allowed:
            problems.append(
                Problem(
                    "CHANNEL_TEMPLATE_REF_INVALID",
                    f"Template names a node that is not upstream: {ref}",
                    node_id=node_id,
                    path=path,
                )
            )
    for name in template.node_names:
        target = by_name.get(name)
        if target is None or target not in allowed:
            problems.append(
                Problem(
                    "CHANNEL_TEMPLATE_REF_INVALID",
                    f"Template names a node that is not upstream: {name}",
                    node_id=node_id,
                    path=path,
                )
            )
    if value_schema is None:
        return problems
    try:
        status = static_check(template, value_schema)
    except TemplateTypeError:
        problems.append(
            Problem(
                "CHANNEL_TEMPLATE_TYPE_MISMATCH",
                "Template value does not match the declared type",
                node_id=node_id,
                path=path,
            )
        )
        return problems
    if status == "unknown":
        problems.append(
            Problem(
                "CHANNEL_TEMPLATE_TYPE_UNKNOWN",
                "This template's type is checked when the channel runs",
                node_id=node_id,
                path=path,
                severity="warning",
            )
        )
    return problems


def _template_active(
    schema: Mapping[str, Any], config: Mapping[str, Any], key: str
) -> bool:
    """Only conditionally required templates follow the catalog selector."""
    if key not in schema.get("required", ()):
        for clause in schema.get("allOf", ()):
            if key in clause.get("then", {}).get("required", ()):
                return Draft202012Validator(clause["if"]).is_valid(config)
    return True


def _template_fields(
    schema: Mapping[str, Any],
    value: Any,
    entity_id: str | None,
    resolver: ReferenceResolver | None,
    path: tuple[str | int, ...] = (),
    subchannel_id: str | None = None,
) -> list[tuple[str, dict[str, Any] | None, tuple[str | int, ...]]]:
    found: list[tuple[str, dict[str, Any] | None, tuple[str | int, ...]]] = []
    marker = schema.get("x-refraq-template")
    if isinstance(marker, dict) and isinstance(value, str):
        found.append(
            (
                value,
                _declared_schema(
                    marker, None, entity_id, resolver, subchannel_id=subchannel_id, path=path
                ),
                path,
            )
        )
    if schema.get("type") == "object" and isinstance(value, dict):
        properties = schema.get("properties")
        local_entity = entity_id
        local_subchannel = subchannel_id
        if isinstance(properties, dict):
            for key, subschema in properties.items():
                if not isinstance(subschema, dict) or not isinstance(value.get(key), str):
                    continue
                if subschema.get("x-refraq-ref") == "entity":
                    local_entity = str(value[key])
                elif subschema.get("x-refraq-ref") == "subchannel":
                    local_subchannel = str(value[key])
            for key, subschema in properties.items():
                if not isinstance(subschema, dict) or key not in value:
                    continue
                item = value[key]
                if (
                    subschema.get("x-refraq-ref") == "entity"
                    and subschema.get("x-refraq-resolve") == "execution"
                    and isinstance(item, str)
                    and ("{{" in item or "}}" in item)
                ):
                    found.append(
                        (item, {"type": "string", "minLength": 1}, (*path, str(key)))
                    )
                    continue
                nested_marker = subschema.get("x-refraq-template")
                if isinstance(nested_marker, dict) and isinstance(item, str):
                    if not _template_active(schema, value, key):
                        continue
                    next_path = (*path, str(key))
                    found.append(
                        (
                            item,
                            _declared_schema(
                                nested_marker,
                                value,
                                local_entity,
                                resolver,
                                subchannel_id=local_subchannel,
                                path=next_path,
                            ),
                            next_path,
                        )
                    )
                    continue
                found.extend(
                    _template_fields(
                        subschema,
                        item,
                        local_entity,
                        resolver,
                        (*path, str(key)),
                        subchannel_id=local_subchannel,
                    )
                )
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict) and isinstance(
            additional.get("x-refraq-template"), dict
        ):
            named = set(properties) if isinstance(properties, dict) else set()
            for key, item in value.items():
                if str(key) in named:
                    continue
                found.extend(
                    _template_fields(
                        additional,
                        item,
                        local_entity,
                        resolver,
                        (*path, str(key)),
                        subchannel_id=local_subchannel,
                    )
                )
    if schema.get("type") == "array" and isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                found.extend(
                    _template_fields(
                        item_schema,
                        item,
                        entity_id,
                        resolver,
                        (*path, index),
                        subchannel_id=subchannel_id,
                    )
                )
    return found


def _resolver_has_cycle(resolver: ReferenceResolver, target_channel_id: str) -> bool:
    self_id = resolver.self_channel_id
    if not self_id:
        return False
    if target_channel_id == self_id:
        return True
    visited: set[str] = set()
    stack = [target_channel_id]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        contract = resolver.published_subchannel_contract(current)
        if contract is None:
            continue
        for callee in contract.callees:
            if callee == self_id:
                return True
            if callee not in visited:
                stack.append(callee)
    return False


def _declared_schema(
    marker: Mapping[str, Any],
    parent: Mapping[str, Any] | None,
    entity_id: str | None,
    resolver: ReferenceResolver | None,
    *,
    subchannel_id: str | None = None,
    path: tuple[str | int, ...] = (),
) -> dict[str, Any] | None:
    if resolver is None:  # Static template references need no live type resolution.
        return None
    source = marker.get("from")
    if source == "subchannel_input":
        if (
            not subchannel_id
            or not path
            or not resolver.channel_exists(subchannel_id)
            or resolver.published_trigger_type(subchannel_id) != "trigger.subchannel"
        ):
            return None
        contract = resolver.published_subchannel_contract(subchannel_id)
        if contract is None:
            return None
        param_name = str(path[-1])
        param = next((item for item in contract.inputs if item.name == param_name), None)
        return None if param is None else param_input_schema(param)
    if source != "entity_attribute":
        return dict(marker)
    if parent is None or not isinstance(parent.get("attribute"), str) or not entity_id:
        return None
    attr_name = parent["attribute"]
    if attr_name == "row_id":
        base = attribute_value_schema("integer")
    else:
        head = resolver.entity_head(entity_id)
        if head is None:
            return None
        named = next(
            (attr for attr in head.attributes if attr.name == attr_name), None
        )
        if named is None:
            return None
        base = attribute_value_schema(named.value_type)
    op = parent.get("op")
    if isinstance(op, str):
        if op in ("in", "not_in"):
            return {"type": "array", "items": base}
        if op == "between":
            return {"type": "array", "items": base, "minItems": 2, "maxItems": 2}
        if op in (
            "ieq",
            "contains",
            "not_contains",
            "starts_with",
            "ends_with",
            "has_key",
        ):
            return {"type": "string"}
        if op in ("has_any_keys", "has_all_keys"):
            return {"type": "array", "items": {"type": "string"}}
        if op == "json_contains":
            return {"type": ["object", "array", "string", "number", "boolean", "null"]}
    return base


def _type_and_config_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    problems: list[Problem] = []
    for node in nodes:
        spec = by_type.get(str(node["type"]))
        if spec is None:
            problems.append(
                Problem(
                    "CHANNEL_NODE_TYPE_UNKNOWN",
                    "Unknown node type",
                    node_id=str(node["id"]),
                )
            )
            continue
        version = node.get("type_version", 1)
        if version != spec.type_version:
            problems.append(
                Problem(
                    "CHANNEL_NODE_TYPE_VERSION",
                    "Node type version is not the current version",
                    node_id=str(node["id"]),
                )
            )
        errors = _config_errors(spec.config_schema, node["config"])
        if errors:
            for message, path in errors:
                problems.append(
                    Problem(
                        "CHANNEL_NODE_CONFIG_INVALID",
                        message,
                        node_id=str(node["id"]),
                        path=path,
                    )
                )
            continue
        repeated = _repeated_mapping(node["config"]) or _repeated_fields(node["config"])
        if repeated is not None:
            problems.append(
                Problem(
                    "CHANNEL_NODE_CONFIG_INVALID",
                    repeated,
                    node_id=str(node["id"]),
                )
            )
    return problems


def _configuration_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
    resolver: ReferenceResolver,
) -> list[Problem]:
    problems: list[Problem] = []
    by_id = {str(node["id"]): node for node in nodes}
    for node in nodes:
        node_id = str(node["id"])
        node_type = str(node["type"])
        spec = by_type.get(node_type)
        if spec is None:
            continue
        if _config_errors(spec.config_schema, node["config"]):
            continue
        if node_type == "state.checkpoint":
            raw_ids = node["config"].get("node_ids")
            if isinstance(raw_ids, list):
                for idx, target in enumerate(raw_ids):
                    target_id = str(target)
                    target_node = by_id.get(target_id)
                    if target_node is None:
                        problems.append(
                            Problem(
                                code="CHANNEL_NODE_CONFIG_INVALID",
                                detail=f"Checkpoint target node {target_id} is not in this graph",
                                node_id=node_id,
                                path=("node_ids", idx),
                            )
                        )
                    elif str(target_node["type"]) not in (
                        "read.changes",
                        "volume.changes_dataset",
                    ):
                        problems.append(
                            Problem(
                                code="CHANNEL_NODE_CONFIG_INVALID",
                                detail=(
                                    f"Checkpoint target node {target_id} does not own a Change Log checkpoint"
                                ),
                                node_id=node_id,
                                path=("node_ids", idx),
                            )
                        )
        if spec.check is None:
            continue
        problems.extend(
            replace(problem, node_id=node_id) for problem in spec.check(node["config"], resolver)
        )
    return problems


def _config_errors(
    schema: dict[str, Any], config: Any
) -> list[tuple[str, tuple[str | int, ...]]]:
    if not isinstance(config, dict):
        return [("Node configuration must be an object", ())]
    validator = Draft202012Validator(schema)
    found = sorted(validator.iter_errors(config), key=lambda item: list(item.path))
    return [(item.message, _error_path(item)) for item in found]


def _error_path(error: Any) -> tuple[str | int, ...]:
    raw = list(error.path)
    if error.validator == "required":
        raw.append(_missing_required(error))
    return tuple(raw)


def _missing_required(error: Any) -> str:
    message = error.message
    return next(
        name
        for name in error.validator_value
        if name not in error.instance and message.startswith(repr(name))
    )


def _repeated_fields(config: Any) -> str | None:
    fields = config.get("fields") if isinstance(config, dict) else None
    if not isinstance(fields, list):
        return None
    names = [
        item["name"]
        for item in fields
        if isinstance(item, dict) and isinstance(item.get("name"), str) and "value" in item
    ]
    if len(names) != len(set(names)):
        return "Field names are not unique"
    return None


def _repeated_mapping(config: Any) -> str | None:
    mapping = config.get("mapping")
    if not isinstance(mapping, list):
        return None
    names = [
        item["attribute"]
        for item in mapping
        if isinstance(item, dict) and isinstance(item.get("attribute"), str)
    ]
    if len(names) != len(set(names)):
        return "Mapping names an attribute more than once"
    return None


def _edge_problems(
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    problems: list[Problem] = []
    for edge in edges:
        source_id = str(edge["source"]["node_id"])
        target_id = str(edge["target"]["node_id"])
        source = by_id.get(source_id)
        target = by_id.get(target_id)
        if source is None or target is None:
            problems.append(
                Problem(
                    "CHANNEL_GRAPH_EDGE_INVALID",
                    "Edge names an unknown node or port",
                    node_id=source_id if source is None else target_id,
                    edge_id=str(edge["id"]),
                )
            )
            continue
        source_type = by_type.get(str(source["type"]))
        target_type = by_type.get(str(target["type"]))
        source_port = str(edge["source"]["port"])
        target_port = str(edge["target"]["port"])
        bad_source = source_type is not None and not any(
            port.port == source_port for port in source_type.outputs
        )
        bad_target = target_type is not None and not any(
            port.port == target_port for port in target_type.inputs
        )
        if bad_source or bad_target:
            problems.append(
                Problem(
                    "CHANNEL_GRAPH_EDGE_INVALID",
                    "Edge names an unknown node or port",
                    node_id=source_id if bad_source else target_id,
                    edge_id=str(edge["id"]),
                )
            )
            continue
        if source_type is None or target_type is None:
            continue
        source_coarse = _coarse(source_type.outputs, source_port)
        target_coarse = _coarse(target_type.inputs, target_port)
        verdict = _port_verdict(source_coarse, target_coarse)
        if verdict == "error":
            problems.append(
                Problem(
                    "CHANNEL_PORT_TYPE_MISMATCH",
                    "Ports have incompatible types",
                    node_id=target_id,
                    edge_id=str(edge["id"]),
                )
            )
        elif verdict == "warning":
            problems.append(
                Problem(
                    "CHANNEL_PORT_TYPE_UNKNOWN",
                    "Upstream port type is not known yet",
                    node_id=target_id,
                    edge_id=str(edge["id"]),
                    severity="warning",
                )
            )
    return problems


def _trigger_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    problems: list[Problem] = []
    triggers = [node for node in nodes if _is_trigger(node, by_type)]
    if not triggers:
        problems.append(
            Problem("CHANNEL_GRAPH_NO_TRIGGER", "Graph has no trigger node")
        )
    elif len(triggers) > 1:
        for node in triggers:
            problems.append(
                Problem(
                    "CHANNEL_GRAPH_MULTIPLE_TRIGGERS",
                    "Graph has more than one trigger node",
                    node_id=str(node["id"]),
                )
            )
    for edge in edges:
        target = by_id.get(str(edge["target"]["node_id"]))
        if target is not None and _is_trigger(target, by_type):
            problems.append(
                Problem(
                    "CHANNEL_GRAPH_TRIGGER_INPUT",
                    "Trigger node has an inbound edge",
                    node_id=str(target["id"]),
                    edge_id=str(edge["id"]),
                )
            )
    return problems


def _reachable_ids(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
) -> set[str]:
    outgoing = _outgoing(edges, by_id)
    seen: set[str] = set()
    stack = [str(node["id"]) for node in nodes if _is_trigger(node, by_type)]
    while stack:
        node_id = stack.pop()
        if node_id in seen:
            continue
        seen.add(node_id)
        for edge in outgoing.get(node_id, []):
            target_id = str(edge["target"]["node_id"])
            if target_id in by_id:
                stack.append(target_id)
    return seen


def _respond_mode(node: Mapping[str, Any]) -> bool:
    if node.get("type") != "trigger.inbound":
        return False
    config = node.get("config") if isinstance(node.get("config"), dict) else {}
    response = config.get("response") if isinstance(config.get("response"), dict) else {}
    return response.get("mode") == "respond_node"


def _respond_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    responds = [node for node in nodes if node.get("type") == "action.respond"]
    triggers = [node for node in nodes if _is_trigger(node, by_type)]
    inbound = triggers[0] if len(triggers) == 1 and _respond_mode(triggers[0]) else None
    if inbound is None:
        return [
            Problem(
                "CHANNEL_NODE_CONFIG_INVALID",
                "Respond requires an Inbound Trigger in respond_node mode",
                node_id=str(node["id"]),
            )
            for node in responds
        ]
    reachable = _reachable_ids(nodes, edges, by_id, by_type)
    if any(str(node["id"]) in reachable for node in responds):
        return []
    return [
        Problem(
            "CHANNEL_NODE_CONFIG_INVALID",
            "respond_node mode requires a Respond node reachable from the trigger",
            node_id=str(inbound["id"]),
        )
    ]


def _return_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    returns = [node for node in nodes if node.get("type") == "action.return"]
    triggers = [node for node in nodes if _is_trigger(node, by_type)]
    if len(triggers) == 1 and triggers[0].get("type") == "trigger.subchannel":
        return []
    return [
        Problem(
            "CHANNEL_NODE_CONFIG_INVALID",
            "Return requires a Sub-channel Trigger",
            node_id=str(node["id"]),
        )
        for node in returns
    ]


def _reachability_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: dict[str, NodeType],
) -> list[Problem]:
    seen = _reachable_ids(nodes, edges, by_id, by_type)
    return [
        Problem(
            "CHANNEL_GRAPH_UNREACHABLE",
            "Node is not reachable from a trigger",
            node_id=str(node["id"]),
        )
        for node in nodes
        if str(node["id"]) not in seen
    ]


def _cycle_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> list[Problem]:
    outgoing = _outgoing(edges, by_id)
    color = {node_id: _WHITE for node_id in by_id}
    problems: list[Problem] = []

    def dfs(node_id: str) -> None:
        color[node_id] = _GRAY
        for edge in outgoing.get(node_id, []):
            target_id = str(edge["target"]["node_id"])
            if target_id not in by_id:
                continue
            if color[target_id] == _GRAY:
                problems.append(
                    Problem(
                        "CHANNEL_GRAPH_CYCLE",
                        "Graph contains a cycle",
                        node_id=str(edge["source"]["node_id"]),
                        edge_id=str(edge["id"]),
                    )
                )
            elif color[target_id] == _WHITE:
                dfs(target_id)
        color[node_id] = _BLACK

    for node in nodes:
        node_id = str(node["id"])
        if color[node_id] == _WHITE:
            dfs(node_id)
    return problems


def _reference_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
    resolver: ReferenceResolver,
) -> list[Problem]:
    problems: list[Problem] = []
    for node in nodes:
        spec = by_type.get(str(node["type"]))
        if spec is None or _config_errors(spec.config_schema, node["config"]):
            continue
        for kind, value, entity_id, resolve_at in _refs(
            spec.config_schema, node["config"], None
        ):
            if kind == "entity":
                if resolve_at == "execution":
                    continue
                if resolver.entity_head(value) is None:
                    problems.append(
                        Problem(
                            "CHANNEL_REFERENCE_UNRESOLVED",
                            f"Entity does not resolve: {value}",
                            node_id=str(node["id"]),
                        )
                    )
                continue
            if kind == "source":
                if not resolver.source_exists(value):
                    problems.append(
                        Problem(
                            "CHANNEL_REFERENCE_UNRESOLVED",
                            f"Source does not resolve: {value}",
                            node_id=str(node["id"]),
                        )
                    )
                continue
            if value == "row_id" and node.get("type") == "read.entity":
                continue
            head = resolver.entity_head(entity_id) if entity_id else None
            if head is None:
                continue
            if not any(attr.name == value for attr in head.attributes):
                problems.append(
                    Problem(
                        "CHANNEL_REFERENCE_UNRESOLVED",
                        f"Attribute does not resolve: {value}",
                        node_id=str(node["id"]),
                    )
                )
    return problems


def _subchannel_call_problems(
    nodes: list[dict[str, Any]],
    by_type: dict[str, NodeType],
    resolver: ReferenceResolver,
) -> list[Problem]:
    problems: list[Problem] = []
    for node in nodes:
        if node.get("type") != "action.call_channel":
            continue
        spec = by_type.get("action.call_channel")
        config = node.get("config")
        if spec is None or _config_errors(spec.config_schema, config):
            continue
        node_id = str(node["id"])
        channel_id = str(config["channel_id"])
        if not resolver.channel_exists(channel_id):
            problems.append(
                Problem(
                    "CHANNEL_REFERENCE_UNRESOLVED",
                    f"Data Channel does not resolve: {channel_id}",
                    node_id=node_id,
                    path=("channel_id",),
                )
            )
            continue
        if resolver.published_trigger_type(channel_id) != "trigger.subchannel":
            problems.append(
                Problem(
                    "CHANNEL_SUBCHANNEL_TRIGGER_REQUIRED",
                    "Sub-channel must have a published version using trigger.subchannel",
                    node_id=node_id,
                    path=("channel_id",),
                )
            )
            continue
        if _resolver_has_cycle(resolver, channel_id):
            problems.append(
                Problem(
                    "CHANNEL_SUBCHANNEL_CYCLE",
                    f"Sub-channel call forms a cycle: {channel_id}",
                    node_id=node_id,
                    path=("channel_id",),
                )
            )
            continue
        contract = resolver.published_subchannel_contract(channel_id)
        if contract is None:
            continue
        params = contract.inputs
        raw_inputs = config.get("inputs") if isinstance(config.get("inputs"), dict) else {}
        by_name = {param.name: param for param in params}
        for param in params:
            if not param.required:
                continue
            raw_val = raw_inputs.get(param.name)
            if param.name not in raw_inputs or (
                isinstance(raw_val, str) and raw_val.strip() == ""
            ):
                problems.append(
                    Problem(
                        "CHANNEL_NODE_CONFIG_INVALID",
                        f"Missing required sub-channel input: {param.name}",
                        node_id=node_id,
                        path=("inputs", param.name),
                    )
                )
        for key in raw_inputs:
            name = str(key)
            if name not in by_name:
                problems.append(
                    Problem(
                        "CHANNEL_NODE_CONFIG_INVALID",
                        f"Sub-channel does not declare input parameter: {name}",
                        node_id=node_id,
                        path=("inputs", name),
                    )
                )
    return problems


def _settings_problems(
    settings: Mapping[str, Any],
    resolver: ReferenceResolver,
) -> list[Problem]:
    channel_id = settings.get("error_channel_id")
    if not isinstance(channel_id, str):
        return []
    if not resolver.channel_exists(channel_id):
        return [
            Problem(
                "CHANNEL_REFERENCE_UNRESOLVED",
                f"Data Channel does not resolve: {channel_id}",
            )
        ]
    if resolver.published_trigger_type(channel_id) == "trigger.error":
        return []
    return [
        Problem(
            "CHANNEL_ERROR_TRIGGER_REQUIRED",
            "Error workflow must use trigger.error",
        )
    ]


def _refs(
    schema: Mapping[str, Any],
    value: Any,
    entity_id: str | None,
) -> list[tuple[str, str, str | None, str | None]]:
    found: list[tuple[str, str, str | None, str | None]] = []
    ref = schema.get("x-refraq-ref")
    if (
        isinstance(ref, str)
        and isinstance(value, str)
        and ref not in {"match_key", "expression", "json", "subchannel"}
    ):
        resolve_at = schema.get("x-refraq-resolve")
        found.append(
            (ref, value, entity_id, resolve_at if isinstance(resolve_at, str) else None)
        )
    if schema.get("type") == "object" and isinstance(value, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            local_entity = entity_id
            for key, subschema in properties.items():
                if (
                    isinstance(subschema, dict)
                    and subschema.get("x-refraq-ref") == "entity"
                    and isinstance(value.get(key), str)
                ):
                    local_entity = str(value[key])
            for key, subschema in properties.items():
                if isinstance(subschema, dict) and key in value:
                    found.extend(_refs(subschema, value[key], local_entity))
    if schema.get("type") == "array" and isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for item in value:
                found.extend(_refs(item_schema, item, entity_id))
    return found


def _outgoing(
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    outgoing: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        source_id = str(edge["source"]["node_id"])
        target_id = str(edge["target"]["node_id"])
        if source_id in by_id and target_id in by_id:
            outgoing.setdefault(source_id, []).append(edge)
    return outgoing


def _is_trigger(node: Mapping[str, Any], by_type: dict[str, NodeType]) -> bool:
    spec = by_type.get(str(node["type"]))
    return spec is not None and spec.trigger


def _is_container(type_id: object, by_type: Mapping[str, NodeType]) -> bool:
    spec = by_type.get(str(type_id))
    return spec is not None and spec.container is not None


def _parent_ref(node: Mapping[str, Any]) -> str | None:
    parent = node.get("parent")
    if isinstance(parent, str) and parent:
        return parent
    return None


def _crosses_frame(
    source_id: str,
    target_id: str,
    by_id: Mapping[str, Mapping[str, Any]],
) -> bool:
    """An edge crosses a frame when the endpoints have different parents and the source is not the target's parent."""
    parent_source = _parent_ref(by_id[source_id])
    parent_target = _parent_ref(by_id[target_id])
    if parent_source == parent_target:
        return False
    return parent_target != source_id


def _parent_cycle(
    start: str,
    by_id: Mapping[str, Mapping[str, Any]],
    by_type: Mapping[str, NodeType],
) -> bool:
    seen = {start}
    current = start
    while True:
        parent = _parent_ref(by_id[current])
        if parent is None or parent not in by_id:
            return False
        if parent in seen:
            return True
        if not _is_container(by_id[parent].get("type"), by_type):
            return False
        seen.add(parent)
        current = parent


def _container_frame_problems(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    by_type: Mapping[str, NodeType],
) -> list[Problem]:
    problems: list[Problem] = []
    for node in nodes:
        parent = node.get("parent")
        if parent is None:
            continue
        node_id = str(node["id"])
        if (
            not isinstance(parent, str)
            or not parent
            or parent not in by_id
            or not _is_container(by_id[parent].get("type"), by_type)
        ):
            problems.append(
                Problem(
                    "CHANNEL_LOOP_BODY_INVALID",
                    "parent does not name a container",
                    node_id=node_id,
                )
            )
            continue
        if _parent_cycle(node_id, by_id, by_type):
            problems.append(
                Problem(
                    "CHANNEL_LOOP_BODY_INVALID",
                    "parent chain contains a cycle",
                    node_id=node_id,
                )
            )
    for edge in edges:
        source_id = str(edge["source"]["node_id"])
        target_id = str(edge["target"]["node_id"])
        if source_id not in by_id or target_id not in by_id:
            continue
        if _crosses_frame(source_id, target_id, by_id):
            problems.append(
                Problem(
                    "CHANNEL_LOOP_BODY_INVALID",
                    "Edge crosses a container frame",
                    node_id=source_id,
                    edge_id=str(edge["id"]),
                )
            )
            continue
        source = by_id[source_id]
        if not _is_container(source.get("type"), by_type):
            continue
        source_port = str(edge["source"]["port"])
        target_parent = _parent_ref(by_id[target_id])
        if target_parent == source_id and source_port != "each":
            problems.append(
                Problem(
                    "CHANNEL_LOOP_BODY_INVALID",
                    "A container frame is entered only from each",
                    node_id=source_id,
                    edge_id=str(edge["id"]),
                )
            )
        elif source_port == "each" and target_parent != source_id:
            problems.append(
                Problem(
                    "CHANNEL_LOOP_BODY_INVALID",
                    "each connects only to a direct child of this container",
                    node_id=source_id,
                    edge_id=str(edge["id"]),
                )
            )
    return problems


class _Upstream(dict[str, Any]):
    """Ancestor port schemas keyed by ref, plus name and frame hints."""

    def __init__(
        self,
        schemas: Mapping[str, Any],
        names: Mapping[str, str],
        inside: set[str] | frozenset[str],
    ) -> None:
        super().__init__(schemas)
        self.names = dict(names)
        self.inside = frozenset(inside)


def _containing_refs(
    node_id: str,
    by_id: Mapping[str, Mapping[str, Any]],
    by_type: Mapping[str, NodeType],
) -> frozenset[str]:
    """Refs of container ancestors whose frame holds ``node_id``."""
    refs: set[str] = set()
    seen: set[str] = set()
    current = node_id
    while current not in seen and current in by_id:
        seen.add(current)
        parent = _parent_ref(by_id[current])
        if parent is None or parent not in by_id:
            break
        parent_node = by_id[parent]
        if _is_container(parent_node.get("type"), by_type):
            ref = parent_node.get("ref")
            if isinstance(ref, str):
                refs.add(ref)
        current = parent
    return frozenset(refs)


def _name_to_ref(ancestors: set[str], by_id: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    ambiguous: set[str] = set()
    for ancestor_id in ancestors:
        ancestor = by_id.get(ancestor_id)
        if ancestor is None:
            continue
        name = ancestor.get("name")
        ref = ancestor.get("ref")
        if not isinstance(name, str) or not isinstance(ref, str):
            continue
        previous = names.get(name)
        if previous is not None and previous != ref:
            ambiguous.add(name)
        else:
            names[name] = ref
    for name in ambiguous:
        names.pop(name, None)
    return names


def refine_ports(
    graph: Mapping[str, Any],
    resolver: ReferenceResolver,
    catalog: Sequence[NodeType] | None = None,
) -> list[RefinedPort]:
    """Coarse type and refined schema for every declared port."""
    types = list(catalog) if catalog is not None else list_node_types()
    by_type = {item.type_id: item for item in types}
    nodes = list(graph["nodes"])
    edges = list(graph["edges"])
    by_id = {str(node["id"]): node for node in nodes}
    ancestors = _ancestors(by_id, edges)
    outputs: dict[str, dict[str, Any]] = {}
    for node in _topo(nodes, edges, by_id):
        node_id = str(node["id"])
        spec = by_type.get(str(node["type"]))
        produced: dict[str, Any] = {}
        if (
            spec is not None
            and spec.refine is not None
            and isinstance(node.get("config"), dict)
        ):
            found = ancestors.get(node_id, set())
            upstream: dict[str, Any] = {}
            for anc in found:
                if anc not in by_id:
                    continue
                ref = by_id[anc].get("ref")
                if isinstance(ref, str):
                    upstream[ref] = outputs.get(anc, {})
            produced = spec.refine(
                node["config"],
                _Upstream(
                    upstream,
                    _name_to_ref(found, by_id),
                    _containing_refs(node_id, by_id, by_type),
                ),
                resolver,
            )
        outputs[node_id] = produced if isinstance(produced, dict) else {}
    refined: list[RefinedPort] = []
    for node in nodes:
        spec = by_type.get(str(node["type"]))
        if spec is None:
            continue
        node_id = str(node["id"])
        produced = outputs.get(node_id, {})
        for port in spec.outputs:
            schema = produced.get(port.port)
            refined.append(
                RefinedPort(
                    node_id=node_id,
                    port=port.port,
                    direction="output",
                    coarse_type=port.coarse_type,
                    schema=schema if isinstance(schema, dict) else None,
                )
            )
        for port in spec.inputs:
            refined.append(
                RefinedPort(
                    node_id=node_id,
                    port=port.port,
                    direction="input",
                    coarse_type=port.coarse_type,
                    schema=_input_schema(node_id, port.port, edges, outputs),
                )
            )
    return refined


def ancestor_closure(graph: Mapping[str, Any], node_id: str) -> set[str] | None:
    """Ancestors of `node_id` plus itself. `None` when the node is not in the graph."""
    by_id = {str(node["id"]): node for node in graph.get("nodes") or []}
    if node_id not in by_id:
        return None
    edges = [edge for edge in graph.get("edges") or [] if isinstance(edge, dict)]
    return _ancestors(by_id, edges).get(node_id, set()) | {node_id}


def _ancestors(
    by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, set[str]]:
    incoming: dict[str, set[str]] = {node_id: set() for node_id in by_id}
    for edge in edges:
        source_id = str(edge["source"]["node_id"])
        target_id = str(edge["target"]["node_id"])
        if source_id not in by_id or target_id not in by_id:
            continue
        if _crosses_frame(source_id, target_id, by_id):
            continue
        incoming[target_id].add(source_id)
    found: dict[str, set[str]] = {}
    for node_id in by_id:
        seen: set[str] = set()
        stack = list(incoming[node_id])
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            stack.extend(incoming.get(current, ()))
        found[node_id] = seen
    return found


def _topo(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    incoming = {node_id: 0 for node_id in by_id}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    for edge in edges:
        source_id = str(edge["source"]["node_id"])
        target_id = str(edge["target"]["node_id"])
        if source_id in by_id and target_id in by_id:
            outgoing[source_id].append(target_id)
            incoming[target_id] += 1
    ready = [node_id for node_id, count in incoming.items() if count == 0]
    ordered: list[str] = []
    while ready:
        node_id = ready.pop()
        ordered.append(node_id)
        for child in outgoing[node_id]:
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    seen = set(ordered)
    ordered.extend(node_id for node_id in by_id if node_id not in seen)
    return [by_id[node_id] for node_id in ordered]


def _input_schema(
    node_id: str,
    port: str,
    edges: list[dict[str, Any]],
    outputs: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    schemas: list[dict[str, Any] | None] = []
    for edge in edges:
        if str(edge["target"]["node_id"]) != node_id:
            continue
        if str(edge["target"]["port"]) != port:
            continue
        source_id = str(edge["source"]["node_id"])
        source_port = str(edge["source"]["port"])
        schema = outputs.get(source_id, {}).get(source_port)
        schemas.append(schema if isinstance(schema, dict) else None)
    if len(schemas) != 1:
        return None
    return schemas[0]


def _coarse(ports: tuple[Any, ...], name: str) -> str:
    for port in ports:
        if port.port == name:
            return str(port.coarse_type)
    return "unknown"


def _port_verdict(source: str, target: str) -> str:
    if source == target:
        return "ok"
    if source == "unknown" and target != "unknown":
        return "warning"
    if source == "unknown" or target == "unknown":
        return "ok"
    return "error"
