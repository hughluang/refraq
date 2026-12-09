"""Bind the Entity channel-link port for processes that execute Entity work.

Entity MCP binds ``NullEntityChannelLinks`` itself and does not call this.
"""

from __future__ import annotations

from backend.channel.entity_refs import ChannelEntityLinks
from backend.entity.channel_links import bind_channel_link_port

__all__ = ["bind_entity_channel_links"]


def bind_entity_channel_links() -> None:
    """Bind the Data Channel adapter that resolves current Entity links."""
    bind_channel_link_port(ChannelEntityLinks())
