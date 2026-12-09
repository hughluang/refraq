"""Closed-form comparisons for Channel Monitoring.

Rates use a Jeffreys baseline and Wilson intervals. Durations use the channel's
own run histogram. No sample-size or streak constant decides a status by itself.
"""

from __future__ import annotations

import math

from backend.admin.service_health.usage import DURATION_BUCKET_BOUNDS_MS

TAIL_UNHEALTHY = 0.0027
COVERAGE_DAY = 1.0


def jeffreys_rate(failures: int, total: int) -> float:
    """Smoothed failure rate. An empty history is one half."""
    return (failures + 0.5) / (total + 1.0)


def wilson_interval(events: int, total: int, z: float) -> tuple[float, float]:
    """Wilson interval for ``events / total``. An empty sample spans the unit interval."""
    if total <= 0:
        return (0.0, 1.0)
    proportion = events / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = proportion + z2 / (2.0 * total)
    margin = z * math.sqrt((proportion * (1.0 - proportion) + z2 / (4.0 * total)) / total)
    lower = max(0.0, (center - margin) / denom)
    upper = min(1.0, (center + margin) / denom)
    return lower, upper


def separated(recent_events: int, recent_total: int, base_events: int, base_total: int, z: float) -> bool:
    """True when the recent rate's lower bound sits above the baseline upper bound."""
    if recent_total <= 0:
        return False
    recent_lower, _recent_upper = wilson_interval(recent_events, recent_total, z)
    _base_lower, base_upper = wilson_interval(base_events, base_total, z)
    return recent_lower > base_upper


def quantile_duration_ms(buckets: tuple[int, ...] | list[int], q: float) -> int | None:
    """Histogram quantile in milliseconds, using each bucket's upper edge."""
    total = sum(int(count) for count in buckets)
    if total <= 0 or q <= 0:
        return None
    target = q * total
    cumulative = 0
    previous = 0
    for count, bound in zip(buckets, DURATION_BUCKET_BOUNDS_MS, strict=False):
        cumulative += int(count)
        upper = previous if bound is None else int(bound)
        if cumulative >= target:
            return upper
        if bound is not None:
            previous = int(bound)
    return previous or None


def runs_unhealthy(
    *,
    streak: int,
    baseline_failures: int,
    baseline_total: int,
    cadence_seconds: int | None,
) -> tuple[bool, dict[str, float]]:
    """Whether an unrecovered terminal streak stands out from this channel's own history.

    ``baseline_*`` excludes the open streak. A daily channel crosses a full missed
    day on the first terminal failure. A channel with no history stays in attention
    until the Jeffreys tail of an all-failure cold start reaches the unhealthy tail.
    """
    if streak < 1:
        return False, {}
    rate = jeffreys_rate(baseline_failures, baseline_total)
    tail = rate**streak
    gap = float(cadence_seconds or 0)
    coverage = (streak * gap) / 86400.0 if gap > 0 else 0.0
    unhealthy = tail <= TAIL_UNHEALTHY or (baseline_total > 0 and coverage >= COVERAGE_DAY)
    return unhealthy, {
        "baseline_rate": rate,
        "tail": tail,
        "coverage": coverage,
        "baseline_failures": float(baseline_failures),
        "baseline_total": float(baseline_total),
        "streak": float(streak),
    }
