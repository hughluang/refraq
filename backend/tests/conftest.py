"""Pytest defaults: memory Store Backend only (no silent persistent fallback)."""

from __future__ import annotations

import os

# Must run before backend.main / Settings are imported by test modules.
os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
# Explicit broker for Celery app construction in memory/eager tests (no invented default in core).
os.environ.setdefault("CELERY_BROKER_URL", "memory://")
# Celery reads this at app import. Collection order must not leave jobs queued.
os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "1")
# Canonical Console host so OIDC redirect_uri is not taken from request Host.
os.environ.setdefault("REFRAQ_BROWSER_FACING_HOST", "127.0.0.1:3000")

import pytest

from backend.admin.system_parameters import reset_system_parameters
from backend.admin.branding.service import reset_branding_cache
from backend.admin.branding.store import reset_branding_store
from backend.admin.model_services import reset_model_service_store
from backend.admin.subjects import reset_subject_store
from backend.core.config import reset_settings_cache
from backend.core.db import reset_db_singletons
from backend.core.memo import clear_all as clear_memos
from backend.core.bulkhead import reset_peek_bulkhead
from backend.core.runtime import reset_runtime_capacity, set_process_role
from backend.core.redis_client import reset_redis_singleton
from backend.core.time import reset_clock
from backend.admin.audit_store import reset_audit_store
from backend.admin.dashboard import reset_dashboard_store
from backend.admin.service_health import reset_service_event_store
from backend.admin.role_store import reset_role_store
from backend.admin.session_store import reset_session_store
from backend.admin.token_store import reset_token_store
from backend.admin.user_store import reset_user_store
from backend.admin.federation.binding_store import reset_binding_store
from backend.admin.federation.handoff_store import reset_handoff_store
from backend.admin.federation.pending_store import reset_pending_store
from backend.admin.federation.provider_store import reset_provider_store
from backend.admin.federation.protocols.oidc.jwks import reset_jwks_cache
from backend.admin.oauth.runtime_store import reset_oauth_runtime_store
from backend.admin.oauth.store import reset_oauth_client_store
from backend.admin.scim.store import reset_scim_store
from backend.jobs.store import reset_job_store
from backend.metadata.catalog.index_state import reset_catalog_index_store
from backend.metadata.catalog.store import reset_catalog_store
from backend.metadata.source_job_runner import reset_kind_execution_locks_for_tests
from backend.metadata.sources.store import reset_source_store
from backend.metadata.structure_diffs.store import reset_structure_diff_store
from backend.metadata.type_mappings.store import reset_type_mapping_store
from backend.entity.access.enforce import reset_signing_ring
from backend.entity.access.store import reset_access_store
from backend.entity.dictionaries.store import reset_dictionary_store
from backend.entity.locks import reset_entity_table_locks_for_tests
from backend.entity.projection import reset_entity_projection_store
from backend.entity.management.store import reset_entity_membership_store
from backend.entity.store import reset_entity_store
from backend.channel.checkpoints import reset_checkpoint_store
from backend.channel import inbound_dedup, inbound_response
from backend.channel.inbound_paths import reset_inbound_path_store
from backend.channel.inbound_rejections import reset_inbound_rejection_store
from backend.channel.stats_store import reset_stats_store
from backend.channel.store import reset_channel_store
from backend.channel import variables as channel_variables
from backend.entity.table_port import reset_entity_table_port
from backend.entity.entity_db import reset_entity_engine
from backend.worker.schedules import reset_schedule_store

reset_settings_cache()
reset_system_parameters()
reset_clock()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "integration: tests that require local Compose Postgres and Redis",
    )


def reset_inbound_delivery() -> None:
    with inbound_dedup._memory_lock:
        inbound_dedup._events.clear()
        inbound_dedup._hits.clear()
        inbound_response._memory.clear()


def reset_variable_store() -> None:
    with channel_variables._lock:
        channel_variables._memory = None
    channel_variables.get_variable_store.cache_clear()


@pytest.fixture(autouse=True)
def _reset_foundation_singletons() -> None:
    reset_settings_cache()
    reset_system_parameters()
    reset_clock()
    reset_user_store()
    reset_branding_store()
    reset_branding_cache()
    reset_model_service_store()
    reset_subject_store()
    reset_provider_store()
    reset_binding_store()
    reset_pending_store()
    reset_handoff_store()
    reset_jwks_cache()
    reset_oauth_client_store()
    reset_oauth_runtime_store()
    reset_scim_store()
    reset_role_store()
    reset_session_store()
    reset_token_store()
    reset_audit_store()
    reset_dashboard_store()
    reset_service_event_store()
    reset_job_store()
    reset_source_store()
    reset_catalog_store()
    reset_catalog_index_store()
    reset_structure_diff_store()
    reset_type_mapping_store()
    reset_schedule_store()
    reset_entity_store()
    reset_entity_membership_store()
    reset_entity_projection_store()
    reset_channel_store()
    reset_stats_store()
    reset_checkpoint_store()
    reset_inbound_path_store()
    reset_inbound_rejection_store()
    reset_inbound_delivery()
    reset_variable_store()
    reset_access_store()
    reset_signing_ring()
    reset_dictionary_store()
    reset_entity_table_port()
    reset_entity_table_locks_for_tests()
    reset_entity_engine()
    reset_kind_execution_locks_for_tests()
    reset_db_singletons()
    clear_memos()
    set_process_role("api")
    reset_peek_bulkhead()
    reset_runtime_capacity()
    reset_redis_singleton()
    yield
    reset_user_store()
    reset_branding_store()
    reset_branding_cache()
    reset_model_service_store()
    reset_subject_store()
    reset_provider_store()
    reset_binding_store()
    reset_pending_store()
    reset_handoff_store()
    reset_jwks_cache()
    reset_oauth_client_store()
    reset_oauth_runtime_store()
    reset_scim_store()
    reset_role_store()
    reset_session_store()
    reset_token_store()
    reset_audit_store()
    reset_dashboard_store()
    reset_service_event_store()
    reset_job_store()
    reset_source_store()
    reset_catalog_store()
    reset_catalog_index_store()
    reset_structure_diff_store()
    reset_type_mapping_store()
    reset_schedule_store()
    reset_entity_store()
    reset_entity_membership_store()
    reset_entity_projection_store()
    reset_channel_store()
    reset_stats_store()
    reset_checkpoint_store()
    reset_inbound_path_store()
    reset_inbound_rejection_store()
    reset_inbound_delivery()
    reset_variable_store()
    reset_access_store()
    reset_dictionary_store()
    reset_entity_table_port()
    reset_entity_table_locks_for_tests()
    reset_entity_engine()
    reset_kind_execution_locks_for_tests()
    reset_db_singletons()
    clear_memos()
    set_process_role("api")
    reset_peek_bulkhead()
    reset_runtime_capacity()
    reset_redis_singleton()
    reset_system_parameters()
    reset_settings_cache()
    reset_clock()
