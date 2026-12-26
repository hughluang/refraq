"""Entity Job kind names."""

from __future__ import annotations

KIND_RECONCILE = "entity_reconcile"
KIND_DROP = "entity_table_drop"
KIND_ACCESS_VIEWS = "entity_access_views"
KIND_LARGE_QUERY = "entity_large_query"
KIND_EMBED = "entity_embed"
ENTITY_TABLE_KINDS = (KIND_RECONCILE, KIND_DROP)
