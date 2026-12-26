"""Private execution inputs and immutable result metadata, separate from public Jobs."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db import Base
from backend.core.time import UtcDateTime


class LargeQuery(Base):
    __tablename__ = "entity_large_queries"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "request_hash", name="uq_entity_large_query_request"
        ),
        Index("ix_entity_large_query_expiry", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = mapped_column(String(128))
    token_id: Mapped[str] = mapped_column(String(128))
    client_id: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)
    request_hash: Mapped[str | None] = mapped_column(String(64))
    sql_hash: Mapped[str] = mapped_column(String(64))
    encrypted_sql: Mapped[str | None] = mapped_column(Text)
    access_hash: Mapped[str] = mapped_column(String(64))
    entities: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    manifest: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
