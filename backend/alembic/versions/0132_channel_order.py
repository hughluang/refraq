"""Replace node geometry with execution priorities. Run as a module for read-only preflight."""

from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0132_channel_order"
down_revision = "0131_inbound_delivery"
branch_labels = None
depends_on = None

MAX_ORDER = 9_007_199_254_740_991
TABLES = (
    ("channels", "draft_graph", "id", "draft_revision"),
    ("channel_versions", "graph", "channel_id", "number"),
    ("channel_runs", "graph", "channel_id", "job_id"),
)


def priorities(graph, channel, decisions, conflicts):
    """Only same-parent siblings released together can depend on a geometry tie."""
    nodes = graph["nodes"]
    orders = {}
    groups = defaultdict(list)
    incoming = defaultdict(dict)
    for index, edge in enumerate(graph["edges"]):
        incoming[edge["target"]["node_id"]].setdefault(edge["source"]["node_id"], index)
    for node in nodes:
        key = node["id"]
        if "execution_order" in node:
            value = node["execution_order"]
            if type(value) is not int or not 0 <= value <= MAX_ORDER:
                raise ValueError(f"Invalid priority for {key}")
            orders[key] = value
        else:
            point = node.get("position")
            if not isinstance(point, dict) or not all(
                type(point.get(axis)) in (int, float) and math.isfinite(point[axis])
                for axis in ("y", "x")
            ):
                raise ValueError(f"Invalid position for {key}")
            xy = (float(point["y"]), float(point["x"]))
            groups[xy, node.get("parent") or ""].append(key)

    pending = []
    for (xy, parent), ids in sorted(groups.items()):
        # _push used a stable reverse sort followed by stack pop. Preserve its
        # order for siblings with one common predecessor. Container seeds came
        # from an unordered set and cannot use this shortcut.
        by_source = defaultdict(list)
        for key in ids:
            for source in incoming[key]:
                by_source[source].append(key)
        ambiguous = False
        rank = {}
        for source, siblings in by_source.items():
            if len(siblings) < 2:
                continue
            if source == parent or any(len(incoming[k]) != 1 for k in siblings):
                ambiguous = True
            else:
                for key in siblings:
                    rank[key] = -incoming[key][source]
        suggested = sorted(ids, key=lambda key: (rank.get(key, 0), key))
        if ambiguous:
            signature = json.dumps(
                [
                    channel,
                    parent,
                    xy,
                    sorted(ids),
                    [list(incoming[k].items()) for k in sorted(ids)],
                ]
            )
            token = hashlib.sha256(signature.encode()).hexdigest()
            chosen = decisions.get(token)
            if (
                not isinstance(chosen, list)
                or not all(isinstance(k, str) for k in chosen)
                or sorted(chosen) != sorted(ids)
            ):
                conflicts[token] = {"parent": parent or None, "suggested": suggested}
            else:
                suggested = chosen
        pending.extend(suggested)
    start = max(orders.values(), default=-1) + 1
    if pending and start + len(pending) - 1 > MAX_ORDER:
        # Compact only when appending is impossible, preserving explicit ties by id.
        orders = {
            k: i for i, k in enumerate(sorted(orders, key=lambda k: (orders[k], k)))
        }
        start = len(orders)
    orders.update({key: start + i for i, key in enumerate(pending)})
    if len(orders) != len(nodes):
        raise ValueError("Duplicate node id")
    return orders


def read_decisions(path):
    decisions = json.loads(Path(path).read_text()) if path else {}
    if not isinstance(decisions, dict):
        raise ValueError("CHANNEL_ORDER_FILE must contain a JSON object")
    return decisions


def scan(conn, decisions, *, apply=False):
    count = 0
    blocked = 0
    for table, field, channel, key in TABLES:
        # Modify only the relevant JSONB keys in PostgreSQL. In particular, never
        # round-trip arbitrary numeric config or note content through Python floats.
        query = sa.text(f"""SELECT {channel}, {key}, {field} FROM {table}
            WHERE {field} IS NOT NULL AND {field} != 'null'::jsonb
            ORDER BY {channel}, {key}""").execution_options(yield_per=100)
        update = sa.text(f"""UPDATE {table} SET {field} = jsonb_set(
            {field} - 'layout', '{{nodes}}', COALESCE((
                SELECT jsonb_agg((item - 'position') || jsonb_build_object(
                    'execution_order', CAST(:orders AS jsonb) -> (item->>'id')) ORDER BY idx)
                FROM jsonb_array_elements({field}->'nodes') WITH ORDINALITY AS n(item, idx)
            ), '[]'::jsonb)) WHERE {channel}=:channel AND {key}=:key""")
        with conn.execute(query) as rows:
            for owner, number, graph in rows:
                count += 1
                conflicts = {}
                try:
                    orders = priorities(graph, owner, decisions, conflicts)
                except (
                    KeyError,
                    ValueError,
                    TypeError,
                    AttributeError,
                    OverflowError,
                ) as exc:
                    raise RuntimeError(
                        f"Invalid graph at {table}/{owner}/{number}"
                    ) from exc
                if conflicts:
                    blocked += 1
                    print(
                        json.dumps(
                            dict(
                                table=table,
                                channel=owner,
                                key=number,
                                conflicts=conflicts,
                            )
                        )
                    )
                elif apply and (
                    "layout" in graph
                    or any(
                        "position" in n or "execution_order" not in n
                        for n in graph["nodes"]
                    )
                ):
                    conn.execute(
                        update,
                        dict(channel=owner, key=number, orders=json.dumps(orders)),
                    )
    print(f"Channel order: {count} graphs checked, {blocked} unresolved")
    if blocked:
        raise RuntimeError(
            "Resolve ambiguous node priorities using CHANNEL_ORDER_FILE and retry"
        )


def upgrade():
    decisions = read_decisions(os.environ.get("CHANNEL_ORDER_FILE"))
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "LOCK TABLE channels, channel_versions, channel_runs IN SHARE ROW EXCLUSIVE MODE"
        )
    )
    scan(conn, decisions, apply=True)


def downgrade():
    raise RuntimeError("Node geometry was discarded. Restore the pre-upgrade backup.")


if __name__ == "__main__":
    from backend.core.config import get_settings

    with sa.create_engine(
        get_settings().database_url, hide_parameters=True
    ).connect() as connection:
        connection.execute(sa.text("SET TRANSACTION READ ONLY"))
        scan(connection, read_decisions(os.environ.get("CHANNEL_ORDER_FILE")))
