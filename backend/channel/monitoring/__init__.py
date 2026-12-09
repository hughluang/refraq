"""Published Channel Monitoring deep module.

Callers use ``assess_fleet``, ``assess_channel``, ``evaluate_runs_unhealthy``,
and ``collect_channel_monitoring_signals``. Pillar rules stay inside the package.
"""

from __future__ import annotations

from backend.channel.monitoring.service import (
    assess_channel,
    assess_fleet,
    collect_channel_monitoring_signals,
    evaluate_runs_unhealthy,
)

__all__ = [
    "assess_channel",
    "assess_fleet",
    "collect_channel_monitoring_signals",
    "evaluate_runs_unhealthy",
]
