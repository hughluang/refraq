"""Query costs are diagnostic only. Keep different published versions distinct."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from typing import Any

from backend.channel.query_stats import QueryFact, QueryTotals
from backend.core.time import format_instant


def query_detail(
    channel_id: str,
    facts: list[QueryFact],
    retained_job_ids: Callable[[list[str]], set[str]],
) -> dict[str, Any]:
    summary = QueryTotals()
    nodes: dict[tuple[int | None, str], QueryTotals] = defaultdict(QueryTotals)
    runs: dict[tuple[datetime, str, int | None], QueryTotals] = defaultdict(QueryTotals)
    for fact in facts:
        summary.merge(fact.totals)
        nodes[fact.version, fact.node_id].merge(fact.totals)
        runs[fact.finished_at, fact.job_id, fact.version].merge(fact.totals)
    latest = sorted(runs, reverse=True)[:10]
    retained = retained_job_ids([job for _, job, _ in latest]) if latest else set()
    ranking = sorted(nodes, key=lambda key: (
        -nodes[key].temp_written_bytes, -nodes[key].query_duration_ms, key[1], -(key[0] or 0)
    ))
    return {
        "query_performance": summary.public(),
        "query_nodes": [
            {"version": v, "node_id": node, **nodes[v, node].public()}
            for v, node in ranking
        ],
        "query_runs": [
            {
                "finished_at": format_instant(end),
                "job_id": job,
                "version": version,
                "evidence_href": (
                    f"/console/channels/{channel_id}/runs/{job}" if job in retained else None
                ),
                **runs[end, job, version].public(),
            }
            for end, job, version in latest
        ],
    }
