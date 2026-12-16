"""Write diagnostics for the published Channel version in a selected window."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from itertools import takewhile
from typing import Any

from backend.channel.stats_store import RunFact, run_outcome_key, truncate_day, truncate_hour
from backend.core.time import format_instant

_RECENT_RUNS = 5


def matched_runs(
    facts: tuple[RunFact, ...], versions: dict[str, int | None]
) -> dict[str, list[RunFact]]:
    """Group once per fleet. Older hour rollups have no version or run boundaries."""
    grouped: dict[str, list[RunFact]] = defaultdict(list)
    for fact in facts:
        if (
            fact.version is not None
            and fact.version == versions.get(fact.channel_id)
            and fact.target == "published"
            and fact.trigger_kind == "schedule"
            and run_outcome_key(fact.status, fact.outcome) == "succeeded"
            and fact.rows_updated + fact.rows_unchanged > 0
        ):
            grouped[fact.channel_id].append(fact)
    for runs in grouped.values():
        runs.sort(key=lambda run: (run.finished_at, run.job_id), reverse=True)
    return grouped


def _counts(updated: int, unchanged: int) -> dict[str, int | float | None]:
    matched = updated + unchanged
    return {
        "updated": updated,
        "unchanged": unchanged,
        "matched": matched,
        "update_ratio": updated / matched if matched else None,
    }


def write_summary(version: int | None, runs: list[RunFact]) -> dict[str, Any]:
    return {
        "version": version,
        "runs": len(runs),
        "full_update_streak": sum(1 for _ in takewhile(lambda r: r.rows_unchanged == 0, runs)),
        **_counts(sum(r.rows_updated for r in runs), sum(r.rows_unchanged for r in runs)),
    }


def write_trend(runs: list[RunFact], window: str) -> list[dict[str, Any]]:
    bucket = truncate_hour if window == "24h" else truncate_day
    totals: dict[datetime, tuple[int, int]] = {}
    for run in runs:
        start = bucket(run.finished_at)
        updated, unchanged = totals.get(start, (0, 0))
        totals[start] = updated + run.rows_updated, unchanged + run.rows_unchanged
    return [
        {"bucket_start": format_instant(start), **_counts(*counts)}
        for start, counts in sorted(totals.items())
    ]


def recent_writes(
    runs: list[RunFact], retained_job_ids: Callable[[list[str]], set[str]]
) -> list[dict[str, Any]]:
    latest = runs[:_RECENT_RUNS]
    if not latest:
        return []
    retained = retained_job_ids([run.job_id for run in latest])
    return [
        {
            "job_id": run.job_id,
            "finished_at": format_instant(run.finished_at),
            "evidence_href": (
                f"/console/channels/{run.channel_id}/runs/{run.job_id}"
                if run.job_id in retained else None
            ),
            **_counts(run.rows_updated, run.rows_unchanged),
        }
        for run in latest
    ]
