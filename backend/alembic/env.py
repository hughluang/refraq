"""Alembic environment — URL comes from settings or alembic.ini override."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from backend.core.db import Base
import backend.admin.models  # noqa: F401 — register Foundation tables
import backend.admin.branding.models  # noqa: F401 — register branding tables
import backend.admin.notifications.models  # noqa: F401 — register notification tables
import backend.admin.service_health.store  # noqa: F401 — register service_events table
import backend.jobs.models  # noqa: F401 — register Job tables
import backend.metadata.models  # noqa: F401 — register Source/Catalog tables
import backend.metadata.mirrors.models  # noqa: F401 — register mirror registry
import backend.metadata.mirrors.diagnostic_store  # noqa: F401
import backend.metadata.mirrors.history_models  # noqa: F401 — register history gates
import backend.metadata.mirrors.recovery_store  # noqa: F401 — register recovery journal
import backend.entity.large_queries.models  # noqa: F401
import backend.entity.models  # noqa: F401 — register Business Entity tables
import backend.entity.projection  # noqa: F401 — register Entity embedding table
import backend.entity.embed_jobs.index_state  # noqa: F401 — register Entity index state
import backend.entity.access.models  # noqa: F401 — register Entity access policy tables
import backend.entity.management.models  # noqa: F401 — register Entity Membership tables
import backend.channel.models  # noqa: F401 — register Data Channel tables
import backend.domains.models  # noqa: F401 — register Business Domain tables
import backend.tags.models  # noqa: F401 — register Tag tables
import backend.worker.models  # noqa: F401 — register Scheduled Task tables

config = context.config
if config.config_file_name is not None:
    # A migration entry point must not disable host application loggers.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def get_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url and not url.startswith("driver://"):
        return url
    from backend.core.config import get_settings

    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required to run Alembic")
    return settings.database_url


def run_migrations_offline() -> None:
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        hide_parameters=True,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
