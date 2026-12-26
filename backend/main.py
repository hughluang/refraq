"""refraq FastAPI application entry point."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import ensure_system_user, get_user_store
from backend.core.config import Settings, get_settings
from backend.core.errors import (
    CODE_INTERNAL_ERROR,
    CODE_REQUEST_INVALID,
    DETAIL_INTERNAL_ERROR,
    DETAIL_REQUEST_INVALID,
    AppError,
    http_status_problem_code,
    problem_response,
    validation_field_errors,
)
from backend.core.health import router as health_router
from backend.core.bulkhead import reset_peek_bulkhead
from backend.core.http_runtime import apply_http_runtime, loop_heartbeat
from backend.core.load_shed import LoadSheddingMiddleware
from backend.core.telemetry import ServiceTelemetryMiddleware, bind_call_observers
from backend.admin.service_health import observe_call_usage, observe_service_event, service_health_router
from backend.core.request_id import (
    RequestIdMiddleware,
    SCOPE_KEY,
    get_request_id,
    install_request_id_log_filter,
)

# Bind Celery before importing domain routers/tasks that use `@shared_task`.
import backend.worker.app as _celery_runtime  # noqa: F401

from backend.admin.routers.account import router as account_router
from backend.admin.routers.audit import router as audit_router
from backend.admin.routers.auth import router as auth_router_instance
from backend.admin.branding.router import router as branding_router
from backend.admin.host.router import router as host_router
from backend.admin.model_services import (
    bind_catalog_embed_jobs,
    bind_entity_embed_jobs,
    reconcile_embedding_processing_contract,
)
from backend.admin.model_services.router import router as model_services_router
from backend.admin.notifications.configuration import EgressPolicy
from backend.admin.notifications.router import create_router as create_notification_router
from backend.admin.routers.console import router as console_router
from backend.admin.routers.roles import router as roles_router
from backend.admin.system_parameters.router import router as settings_router
from backend.admin.routers.time_zones import router as time_zones_router
from backend.admin.routers.tokens import router as tokens_router
from backend.admin.routers.users import router as users_router
from backend.admin.federation.router import router as federation_router
from backend.admin.oauth.router import router as oauth_router
from backend.admin.scim.router import router as scim_router
from backend.admin.subjects import bind_dictionary_codes
from backend.admin.subjects.router import (
    bind_user_entity_management,
    bind_user_source_access,
    router as subjects_router,
)
from backend.jobs.api import bind_schedule_name_store
from backend.jobs.routers.jobs import router as jobs_mechanism_router
from backend.metadata.catalog_embed_jobs import CatalogEmbedJobs
from backend.entity.embed_jobs import EntityEmbedJobs
from backend.worker.routers.schedules import router as schedules_mechanism_router
from backend.worker.schedules import get_schedule_store
from backend.metadata.routers.mcp import router as metadata_mcp_router
from backend.metadata.routers.catalog import router as metadata_catalog_router
from backend.metadata.routers.query import router as metadata_query_router
from backend.metadata.routers.schedules import router as metadata_schedules_router
from backend.metadata.routers.source_memberships import (
    explained_sources_for_user,
    router as source_memberships_router,
)
from backend.metadata.routers.mirror_setup import router as mirror_setup_router
from backend.metadata.mirrors.router import router as mirrors_router
from backend.metadata.mirrors.composition import compose_diagnostics, reload_site_target
from backend.metadata.mirrors.service import bind_management, resume_pending_deletions
from backend.metadata.mirrors.history import History, bind_history
from backend.metadata.mirrors.recovery import Recovery, bind_recovery
from backend.core.db import get_session_factory, session_scope
from backend.metadata.routers.sources import router as sources_router
from backend.metadata.routers.structure_diffs import router as structure_diffs_router
from backend.metadata.routers.type_mappings import router as type_mappings_router
from backend.metadata.type_mappings.seeds import ensure_product_type_mappings
from backend.entity.entity_db import (
    open_entity_pool_when_persistent,
    reset_entity_engine,
)
from backend.entity.access.reconcile import enqueue_stale_view_jobs
from backend.entity.routers.access import router as entity_access_router
from backend.entity.routers.data import router as entity_data_router
from backend.entity.routers.mcp import router as entity_mcp_router
from backend.entity.dictionaries.active_codes import DictionaryActiveCodes
from backend.entity.routers.dictionaries import router as dictionaries_router
from backend.entity.routers.entities import router as entities_router
from backend.entity.routers.memberships import router as entity_memberships_router
from backend.entity.routers.monitoring import router as entity_monitoring_router
from backend.domains.routers.domains import router as domains_router
from backend.tags.routers.tags import router as tags_router
from backend.channel.routers.channels import router as channels_router
from backend.channel.routers.runs import router as channel_runs_router
from backend.channel.routers.variables import router as channel_variables_router
from backend.channel.routers.webhooks import router as webhooks_router
from backend.channel.routers.email_accounts import router as email_accounts_router
from backend.channel.routers.http_accounts import router as http_accounts_router
from backend.channel.routers.hooks import inbound_runtime, router as inbound_hooks_router
from backend.channel.routers.inbound_credentials import router as inbound_credentials_router
from backend.channel.subject_displays import channel_subject_displays
from backend.channel.write_targets import incompatible_writers
from backend.domain_composition import bind_domain_ports
from backend.dashboard_composition import bind_dashboard_ports
from backend.entity.publish_confirmation import bind_write_target_port
from backend.entity.subject_displays import entity_subject_displays
from backend.tags.subjects import bind_subject_display_port
from backend.metadata.catalog_embed_jobs.schedule import ensure_catalog_embed_schedule
from backend.entity.embed_jobs.schedule import ensure_entity_embed_schedule
from backend.worker.api import ensure_system_schedules
from backend.worker.channel_links import bind_entity_channel_links
from backend.worker.parameters import assemble_system_parameters


# Composition injects the Scheduled Task name adapter so jobs never imports worker.
bind_schedule_name_store(get_schedule_store)
bind_catalog_embed_jobs(CatalogEmbedJobs())
bind_entity_embed_jobs(EntityEmbedJobs())
# Composition injects Dictionary codes so admin never imports entity.
bind_dictionary_codes(DictionaryActiveCodes())
# Composition injects Source Access so admin never imports metadata.
bind_user_source_access(explained_sources_for_user)
from backend.entity.management.authorization import explain_user_entity_management

bind_user_entity_management(explain_user_entity_management)
from backend.admin.subjects import user_group_ids
from backend.admin.user_role_assignment import AssignmentPreviewReaders
from backend.entity.access.assignment_preview import preview_user_access_policies
from backend.entity.access.store import get_access_store
from backend.entity.store import get_entity_store


def _preview_user_access_policies(
    user_id: str, *, role_ids: tuple[str, ...]
) -> dict[str, object]:
    return preview_user_access_policies(
        user_id,
        role_ids=role_ids,
        users=get_user_store(),
        access=get_access_store(),
        entities=get_entity_store(),
        group_ids_of=user_group_ids,
    )


def assignment_preview_readers() -> AssignmentPreviewReaders:
    return AssignmentPreviewReaders(
        entity_management=explain_user_entity_management,
        source_access=explained_sources_for_user,
        access_policy=_preview_user_access_policies,
    )


class _ChannelWriteTargets:
    def incompatible_writers(self, entity_id: str, attributes: object) -> list:
        return incompatible_writers(entity_id, attributes)  # type: ignore[arg-type]


bind_write_target_port(_ChannelWriteTargets())


class _SubjectDisplays:
    def entities(self, user: object, entity_ids: object) -> list:
        return entity_subject_displays(user, entity_ids)  # type: ignore[arg-type]

    def channels(self, channel_ids: object) -> list:
        return channel_subject_displays(channel_ids)  # type: ignore[arg-type]


bind_subject_display_port(_SubjectDisplays())
bind_entity_channel_links()
bind_domain_ports()
bind_dashboard_ports()
bind_call_observers([observe_service_event, observe_call_usage])

settings = get_settings()
logger = logging.getLogger(__name__)
install_request_id_log_filter()


def _bootstrap_site(target_settings: Settings) -> None:
    """Site Bootstrap: empty-store seed only. Does not run Foundation Upgrade."""
    assemble_system_parameters()
    ensure_system_schedules()
    ensure_catalog_embed_schedule()
    ensure_entity_embed_schedule()
    reconcile_embedding_processing_contract()
    if os.getenv("REFRAQ_SKIP_SEED") == "1":
        return
    roles = get_role_store()
    seed_roles(roles)
    ensure_product_type_mappings()
    users = get_user_store()
    humans, _total = users.list_users(limit=1, offset=0, include_system=False)
    if humans:
        ensure_system_user(users)
        return
    super_admin = roles.get_by_key(SUPER_ADMIN_KEY)
    if super_admin is None:
        return
    password_hash = hash_password(target_settings.initial_admin_password)
    users.create_user(
        account=target_settings.initial_admin_account,
        display_name=target_settings.initial_admin_account,
        password_hash=password_hash,
        role_ids=(super_admin.id,),
        status="active",
    )
    ensure_system_user(users)


async def _serve_mirrors(stop: asyncio.Event):
    revision = -1
    adapters = None
    try:
        while not stop.is_set():
            try:
                current, candidate = await asyncio.to_thread(reload_site_target, settings, revision)
                if current != revision:
                    if candidate:
                        sessions = get_session_factory()
                        history = History(session_factory=sessions, target=candidate.history_target)
                        bind_management(target=candidate.deletion)
                        bind_history(history)
                        if settings.mirror_recovery_retry_delays_seconds is not None:
                            bind_recovery(Recovery(session_factory=sessions, history=history,
                                retry_delays=settings.mirror_recovery_retry_delays_seconds))
                        if adapters:
                            adapters.close()
                        adapters = candidate
                    elif adapters:
                        adapters.close()
                        adapters = None
                        bind_history(None)
                        bind_recovery(None)
                        bind_management()
                    revision = current
                if adapters:
                    await asyncio.to_thread(resume_pending_deletions)
            except Exception:
                logger.warning("Mirror target configuration or reconciliation unavailable")
            try:
                await asyncio.wait_for(stop.wait(), timeout=5)
            except TimeoutError:
                pass
    finally:
        if adapters:
            adapters.close()
            bind_management()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    bind_history(None)
    bind_recovery(None)
    stop = asyncio.Event()
    deletion_task = None
    try:
        if settings.store_backend == "persistent":
            deletion_task = asyncio.create_task(_serve_mirrors(stop))
        _bootstrap_site(settings)
        (app.state.mirror_diagnostics, app.state.mirror_diagnostic_scope,
         app.state.mirror_fleet_reads) = compose_diagnostics(settings, transaction=session_scope)
        apply_http_runtime()
        open_entity_pool_when_persistent()
        try:
            enqueue_stale_view_jobs()
        except Exception:
            logger.exception("entity access view reconciliation failed")
        async with loop_heartbeat(), inbound_runtime(app):
            yield
    finally:
        bind_history(None)
        bind_recovery(None)
        if deletion_task is not None:
            stop.set()
            await deletion_task
        reset_entity_engine()
        reset_peek_bulkhead()


from backend.admin.routers.users import get_assignment_preview_readers

app = FastAPI(
    title="refraq Backend",
    version="0.1.2",
    lifespan=lifespan,
    redoc_url=None,
    # Try it out on the web origin must hit Next's `/api/:path*` rewrite.
    # Do not set root_path="/api": FastAPI 0.141.1 would load the schema from
    # /api/openapi.json, which Next does not rewrite (canonical is /openapi.json).
    servers=[{"url": "/api"}],
)


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError) -> object:
    return problem_response(
        status=exc.http_status,
        code=exc.code,
        detail=exc.message,
        details=exc.details or None,
        headers=exc.extra_headers(),
        extra=exc.extra_members(),
    )


@app.exception_handler(RequestValidationError)
async def request_validation_handler(
    _request: Request, exc: RequestValidationError
) -> object:
    return problem_response(
        status=422,
        code=CODE_REQUEST_INVALID,
        detail=DETAIL_REQUEST_INVALID,
        details=validation_field_errors(exc.errors()),
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(_request: Request, exc: StarletteHTTPException) -> object:
    return problem_response(
        status=exc.status_code,
        code=http_status_problem_code(exc.status_code),
        detail=exc.detail,
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> object:
    logger.exception("Unhandled error: %s", exc)
    # FastAPI binds Exception to ServerErrorMiddleware, after RequestIdMiddleware resets ContextVar.
    rid = get_request_id()
    if not rid:
        scoped = request.scope.get(SCOPE_KEY)
        rid = scoped if isinstance(scoped, str) else ""
    return problem_response(
        status=500,
        code=CODE_INTERNAL_ERROR,
        detail=DETAIL_INTERNAL_ERROR,
        request_id=rid,
    )


app.include_router(health_router)
app.include_router(auth_router_instance)
app.include_router(account_router)
app.include_router(time_zones_router)
# Federation's literal /users/pending-federated-identities must precede GET /users/{user_id}.
app.include_router(federation_router)
app.include_router(oauth_router)
app.include_router(scim_router)
app.dependency_overrides[get_assignment_preview_readers] = assignment_preview_readers
app.include_router(users_router)
app.include_router(subjects_router)
app.include_router(roles_router)
app.include_router(console_router)
app.include_router(service_health_router)
app.include_router(settings_router)
app.include_router(
    create_notification_router(policy=EgressPolicy(settings.notification_reviewed_origins))
)
app.include_router(branding_router)
app.include_router(host_router)
app.include_router(model_services_router)
app.include_router(tokens_router)
app.include_router(audit_router)
app.include_router(sources_router)
app.include_router(mirror_setup_router)
app.include_router(mirrors_router)
app.include_router(source_memberships_router)
app.include_router(metadata_catalog_router)
app.include_router(type_mappings_router)
app.include_router(metadata_schedules_router)
app.include_router(structure_diffs_router)
app.include_router(metadata_query_router)
app.include_router(metadata_mcp_router)
app.include_router(entity_mcp_router)
app.include_router(entity_monitoring_router)
app.include_router(entities_router)
app.include_router(entity_memberships_router)
app.include_router(entity_access_router)
app.include_router(entity_data_router)
app.include_router(dictionaries_router)
app.include_router(domains_router)
app.include_router(tags_router)
app.include_router(channels_router)
app.include_router(channel_runs_router)
app.include_router(channel_variables_router)
app.include_router(webhooks_router)
app.include_router(email_accounts_router)
app.include_router(http_accounts_router)
app.include_router(inbound_credentials_router)
app.include_router(inbound_hooks_router)
app.include_router(jobs_mechanism_router)
app.include_router(schedules_mechanism_router)

app.add_middleware(LoadSheddingMiddleware)
app.add_middleware(ServiceTelemetryMiddleware, surface="api")
app.add_middleware(RequestIdMiddleware)
