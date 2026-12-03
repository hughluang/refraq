"""Read-only Data Channel persistent failure signals for Console home."""

from __future__ import annotations

from typing import Any

from backend.admin.permissions import permissions_include
from backend.admin.user_store import UserRecord
from backend.channel.recovery import PERSISTENT_FAILURE_STREAK
from backend.channel.store import get_channel_store

__all__ = ["collect_channel_signals"]


def collect_channel_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    del user
    if not permissions_include(perms, "channel:read"):
        return []
    channels, _total = get_channel_store().list_channels(
        q=None,
        active=True,
        subject_ids=None,
        limit=100,
        offset=0,
    )
    signals: list[dict[str, Any]] = []
    for ch in channels:
        if ch.failure_streak >= PERSISTENT_FAILURE_STREAK:
            signals.append(
                {
                    "id": f"channel_failing:{ch.id}",
                    "domain": "channel",
                    "severity": "danger",
                    "code": "CHANNEL_PERSISTENT_FAILURE",
                    "title": ch.name,
                    "meta": f"streak={ch.failure_streak}",
                    "href": f"/console/channels/{ch.id}",
                    "occurred_at": None,
                }
            )
            if len(signals) >= 5:
                break
    return signals
