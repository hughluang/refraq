"""Check all Entity inputs to a materialized read, including subject attributes."""

from __future__ import annotations

import hashlib
import json

from backend.admin.principal import ResourceSurface, recheck_delegated_read
from backend.admin.user_store import UserRecord
from backend.entity.access.context import context_attrs
from backend.entity.access.enforce import DataAccess, decide_sql_read
from backend.entity.large_queries.models import LargeQuery
from backend.entity.large_queries.registry import QueryUnavailable


def fingerprint(decisions: tuple[DataAccess, ...]) -> str:
    facts = []
    for access in decisions:
        shape = access.outcome.shape
        assert shape is not None  # decide_sql_read requires a bound view.
        facts.append(
            (
                access.head.entity_id,
                access.head.version_id,
                access.revision,
                sorted(access.outcome.grant_ids),
                shape.view_name,
                sorted(access.person.role_ids),
                sorted(access.person.group_ids),
                context_attrs(access.policy, access.person),
            )
        )
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def check_access(row: LargeQuery, user: UserRecord) -> None:
    if user.id != row.user_id:
        raise QueryUnavailable()
    decisions = tuple(decide_sql_read(name, user) for name in row.entities)
    if fingerprint(decisions) != row.access_hash:
        raise QueryUnavailable("Access or Entity version changed. Submit a new query.")


def credential_user(row: LargeQuery, token_id: str) -> UserRecord:
    return recheck_delegated_read(
        user_id=row.user_id,
        token_id=token_id,
        client_id=row.client_id,
        surface=ResourceSurface.ENTITY_MCP,
        permission="entity:data_read",
    )


def recheck(row: LargeQuery, token_id: str) -> None:
    check_access(row, credential_user(row, token_id))
