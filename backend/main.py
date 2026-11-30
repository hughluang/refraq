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

from backend.admin.deps import resolve_user_permissions
from backend.admin.role_store import get_role_store
from backend.admin.roles import SUPER_ADMIN_KEY, seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import UserRecord, ensure_system_user, get_user_store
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
from backend.core.http_runtime import apply_http_runtime
from backend.core.load_shed import LoadSheddingMiddleware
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
from backend.metadata.mirrors.router import router as mirrors_router
from backend.metadata.mirrors.composition import compose_diagnostics, compose_mirrors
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
from backend.tags.routers.tags import router as tags_router
from backend.channel.routers.channels import router as channels_router
from backend.channel.routers.runs import router as channel_runs_router
from backend.channel.routers.variables import router as channel_variables_router
from backend.channel.routers.webhooks import router as webhooks_router
from backend.channel.routers.email_accounts import router as email_accounts_router
from backend.channel.routers.http_accounts import router as http_accounts_router
from backend.channel.routers.hooks import router as inbound_hooks_router
from backend.channel.routers.inbound_credentials import router as inbound_credentials_router
from backend.channel.entity_refs import entity_channel_link_counts
from backend.channel.recovery import PERSISTENT_FAILURE_STREAK
from backend.channel.store import get_channel_store
from backend.channel.subchannel import direct_callees
from backend.channel.subject_displays import channel_subject_displays
from backend.channel.write_targets import incompatible_writers
from backend.entity.channel_links import bind_channel_link_port
from backend.entity.lifecycle import entity_list_status
from backend.entity.publish_confirmation import bind_write_target_port
from backend.entity.service import (
    _definition as _entity_definition,
    _visible_ids as _visible_entity_ids,
)
from backend.entity.store import get_entity_store
from backend.entity.subject_displays import entity_subject_displays
from backend.tags.domains import (
    DomainPanoramaPayload,
    bind_domain_panorama_port,
    bind_domain_usage_port,
)
from backend.tags.subjects import bind_subject_display_port
from backend.metadata.catalog_embed_jobs.schedule import ensure_catalog_embed_schedule
from backend.entity.embed_jobs.schedule import ensure_entity_embed_schedule
from backend.worker.api import ensure_system_schedules
from backend.worker.parameters import assemble_system_parameters


# Composition injects the Scheduled Task name adapter so jobs never imports worker.
bind_schedule_name_store(get_schedule_store)
bind_catalog_embed_jobs(CatalogEmbedJobs())
bind_entity_embed_jobs(EntityEmbedJobs())
# Composition injects Dictionary codes so admin never imports entity.
bind_dictionary_codes(DictionaryActiveCodes())
# Composition injects Source Access so admin never imports metadata.
bind_user_source_access(explained_sources_for_user)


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


class _EntityChannelLinks:
    def counts_for_entities(
        self, entity_ids: list[str]
    ) -> dict[str, tuple[int, int]]:
        return entity_channel_link_counts(entity_ids)


bind_channel_link_port(_EntityChannelLinks())


class _DomainUsage:
    def domain_usage(self, domain_id: str) -> tuple[int, int]:
        return (
            get_entity_store().count_by_domain(domain_id),
            get_channel_store().count_by_domain(domain_id),
        )

    def domain_counts_for_user(
        self, user: object
    ) -> tuple[dict[str, tuple[int, int]], tuple[int, int]]:
        assert isinstance(user, UserRecord)
        perms = resolve_user_permissions(user, get_role_store())
        ent_by_dom: dict[str, int] = {}
        ch_by_dom: dict[str, int] = {}
        uncat_ent = 0
        uncat_ch = 0

        if "entity:read" in perms:
            all_entities = get_entity_store().list_all_entities()
            visible = _visible_entity_ids(user, [e.id for e in all_entities])
            for e in all_entities:
                if e.id not in visible:
                    continue
                if e.domain_id is None:
                    uncat_ent += 1
                else:
                    ent_by_dom[e.domain_id] = ent_by_dom.get(e.domain_id, 0) + 1

        if "channel:read" in perms:
            for ch in get_channel_store().list_all_channels():
                if ch.domain_id is None:
                    uncat_ch += 1
                else:
                    ch_by_dom[ch.domain_id] = ch_by_dom.get(ch.domain_id, 0) + 1

        all_dids = set(ent_by_dom) | set(ch_by_dom)
        combined = {
            did: (ent_by_dom.get(did, 0), ch_by_dom.get(did, 0)) for did in all_dids
        }
        return combined, (uncat_ent, uncat_ch)


bind_domain_usage_port(_DomainUsage())


class _DomainPanorama:
    def build_panorama(
        self,
        user: object,
        *,
        domain_ids: frozenset[str],
        include_entities: bool,
        include_channels: bool,
    ) -> DomainPanoramaPayload:
        assert isinstance(user, UserRecord)
        ent_store = get_entity_store()
        ch_store = get_channel_store()

        entities_out: list[dict[str, object]] = []
        entity_references_out: list[dict[str, object]] = []
        visible_in_scope_entity_ids: set[str] = set()
        returned_entity_ids: set[str] = set()
        if include_entities:
            candidates = ent_store.list_entity_candidates(
                q=None,
                statuses=frozenset({"not_serving", "serving", "deprecated"}),
                subject_ids=None,
                domain_ids=domain_ids,
            )
            visible_in_scope_entity_ids = set(
                _visible_entity_ids(user, [e.id for e in candidates])
            )
            in_scope_entities = [
                e for e in candidates if e.id in visible_in_scope_entity_ids
            ]

            raw_refs: list[tuple[str, str, str | None, str]] = []
            candidate_outside_entity_ids: set[str] = set()

            for e in in_scope_entities:
                visible, _phys, names = _entity_definition(user, e.id)
                if not visible:
                    continue
                current = ent_store.current_version(e.id)
                if current is None:
                    continue
                for attr in current.attributes:
                    if attr.type != "reference" or not attr.target_entity_id:
                        continue
                    if names is not None and attr.name not in names:
                        continue
                    raw_refs.append(
                        (e.id, attr.name, attr.display_name, attr.target_entity_id)
                    )
                    if attr.target_entity_id not in visible_in_scope_entity_ids:
                        candidate_outside_entity_ids.add(attr.target_entity_id)

            all_entities = ent_store.list_all_entities()
            all_entities_by_id = {e.id: e for e in all_entities}
            outside_inbound_entity_ids: set[str] = set()

            if visible_in_scope_entity_ids:
                for src in all_entities:
                    if src.id in visible_in_scope_entity_ids:
                        continue
                    current = ent_store.current_version(src.id)
                    if current is None:
                        continue
                    inbound_attrs = [
                        attr
                        for attr in current.attributes
                        if attr.type == "reference"
                        and attr.target_entity_id in visible_in_scope_entity_ids
                    ]
                    if not inbound_attrs:
                        continue
                    src_visible, _phys, src_names = _entity_definition(user, src.id)
                    if not src_visible:
                        continue
                    kept_any = False
                    for attr in inbound_attrs:
                        if src_names is not None and attr.name not in src_names:
                            continue
                        assert attr.target_entity_id is not None
                        raw_refs.append(
                            (
                                src.id,
                                attr.name,
                                attr.display_name,
                                attr.target_entity_id,
                            )
                        )
                        kept_any = True
                    if kept_any:
                        outside_inbound_entity_ids.add(src.id)

            existing_outside_outbound = [
                eid
                for eid in candidate_outside_entity_ids
                if eid in all_entities_by_id
            ]
            visible_outside_outbound = (
                set(_visible_entity_ids(user, existing_outside_outbound))
                if existing_outside_outbound
                else set()
            )
            outside_entity_ids = (
                visible_outside_outbound | outside_inbound_entity_ids
            ) - visible_in_scope_entity_ids

            outside_entities = sorted(
                (
                    all_entities_by_id[eid]
                    for eid in outside_entity_ids
                    if eid in all_entities_by_id
                ),
                key=lambda e: (e.name, e.id),
            )
            ordered_entities = [*in_scope_entities, *outside_entities]
            returned_entity_ids = {e.id for e in ordered_entities}

            for e in ordered_entities:
                versions = ent_store.list_all_versions(e.id)
                current = ent_store.current_version(e.id)
                entities_out.append(
                    {
                        "id": e.id,
                        "name": e.name,
                        "table_name": e.table_name,
                        "description": e.description,
                        "domain_id": e.domain_id,
                        "in_domain": e.domain_id in domain_ids,
                        "status": entity_list_status(e, versions),
                        "publish_status": (
                            current.publish_status if current is not None else None
                        ),
                        "version": current.version if current is not None else None,
                        "attribute_count": (
                            len(current.attributes) if current is not None else 0
                        ),
                    }
                )

            seen_refs: set[tuple[str, str, str]] = set()
            for src_id, attr_name, attr_display_name, tgt_id in raw_refs:
                if src_id not in returned_entity_ids or tgt_id not in returned_entity_ids:
                    continue
                key = (src_id, attr_name, tgt_id)
                if key in seen_refs:
                    continue
                seen_refs.add(key)
                entity_references_out.append(
                    {
                        "entity_id": src_id,
                        "attribute_name": attr_name,
                        "attribute_display_name": attr_display_name,
                        "target_entity_id": tgt_id,
                    }
                )
            entity_references_out.sort(
                key=lambda r: (str(r["entity_id"]), str(r["attribute_name"]))
            )

        channels_out: list[dict[str, object]] = []
        edges_out: list[dict[str, str]] = []
        channel_calls_out: list[dict[str, str]] = []
        if include_channels:
            in_domain_channels, _ = ch_store.list_channels(
                q=None,
                active=None,
                subject_ids=None,
                domain_ids=domain_ids,
                limit=500,
                offset=0,
            )
            in_domain_channel_ids = {c.id for c in in_domain_channels}
            channel_map = {c.id: c for c in in_domain_channels}

            # Also pull external channels linked to visible entities in this domain
            if visible_in_scope_entity_ids:
                pub_refs = ch_store.list_entity_refs(
                    scope="published", entity_ids=list(visible_in_scope_entity_ids)
                )
                draft_refs = ch_store.list_entity_refs(
                    scope="draft", entity_ids=list(visible_in_scope_entity_ids)
                )
                for ref in [*pub_refs, *draft_refs]:
                    if ref.channel_id not in channel_map:
                        ch = ch_store.get(ref.channel_id)
                        if ch is not None:
                            channel_map[ch.id] = ch

            def _effective_graph(ch: object) -> object:
                pub_num = getattr(ch, "published_version_number", None)
                cid = getattr(ch, "id")
                if pub_num is not None:
                    ver = ch_store.get_version(cid, pub_num)
                    if ver is not None:
                        return ver.graph
                return getattr(ch, "draft_graph", None)

            raw_calls: set[tuple[str, str]] = set()
            call_outside_map: dict[str, object] = {}

            for ch in in_domain_channels:
                for target_cid in direct_callees(_effective_graph(ch)):  # type: ignore[arg-type]
                    if target_cid in in_domain_channel_ids:
                        raw_calls.add((ch.id, target_cid))
                    else:
                        target_ch = channel_map.get(target_cid) or ch_store.get(target_cid)
                        if target_ch is not None:
                            raw_calls.add((ch.id, target_cid))
                            if target_cid not in channel_map:
                                call_outside_map[target_cid] = target_ch

            for ch in ch_store.list_all_channels():
                if ch.id in in_domain_channel_ids:
                    continue
                callees = direct_callees(_effective_graph(ch))  # type: ignore[arg-type]
                for target_cid in callees:
                    if target_cid in in_domain_channel_ids:
                        raw_calls.add((ch.id, target_cid))
                        if ch.id not in channel_map:
                            call_outside_map[ch.id] = ch

            call_only_outside = sorted(
                call_outside_map.values(),
                key=lambda c: (getattr(c, "name"), getattr(c, "id")),
            )
            ordered_channels = [*channel_map.values(), *call_only_outside]
            returned_channel_ids = {getattr(c, "id") for c in ordered_channels}

            latest_map = ch_store.latest_versions(list(returned_channel_ids))
            for ch in ordered_channels:
                cid = getattr(ch, "id")
                latest = latest_map.get(cid)
                eff_trigger = (
                    (latest[2] if latest is not None else None)
                    or ch.published_trigger_type  # type: ignore[attr-defined]
                    or ch.draft_trigger_type  # type: ignore[attr-defined]
                )
                channels_out.append(
                    {
                        "id": cid,
                        "name": ch.name,  # type: ignore[attr-defined]
                        "description": ch.description,  # type: ignore[attr-defined]
                        "active": ch.active,  # type: ignore[attr-defined]
                        "domain_id": ch.domain_id,  # type: ignore[attr-defined]
                        "in_domain": ch.domain_id in domain_ids,  # type: ignore[attr-defined]
                        "effective_trigger_type": eff_trigger,
                        "published_version_number": ch.published_version_number,  # type: ignore[attr-defined]
                        "draft_ahead": ch.draft_ahead,  # type: ignore[attr-defined]
                        "failure_streak": ch.failure_streak,  # type: ignore[attr-defined]
                        "persistently_failing": (
                            ch.failure_streak >= PERSISTENT_FAILURE_STREAK  # type: ignore[attr-defined]
                        ),
                    }
                )

            channel_calls_out = [
                {"channel_id": src_cid, "target_channel_id": tgt_cid}
                for src_cid, tgt_cid in sorted(raw_calls)
                if src_cid in returned_channel_ids and tgt_cid in returned_channel_ids
            ]

            # Edges stay between nodes this response already decided to draw.
            # A one-hop neighbor can be an end. A further entity is not added
            # just because a returned channel reads or writes it.
            if returned_entity_ids and returned_channel_ids:
                all_cids = list(returned_channel_ids)
                pub_refs = ch_store.list_entity_refs(
                    scope="published", channel_ids=all_cids
                )
                draft_refs = ch_store.list_entity_refs(
                    scope="draft", channel_ids=all_cids
                )
                seen_edges: set[tuple[str, str, str]] = set()
                for ch in ordered_channels:
                    cid = getattr(ch, "id")
                    use_refs = (
                        pub_refs
                        if getattr(ch, "published_version_number") is not None
                        else draft_refs
                    )
                    for ref in use_refs:
                        if ref.channel_id != cid:
                            continue
                        if ref.entity_id not in returned_entity_ids:
                            continue
                        key = (ref.channel_id, ref.entity_id, ref.role)
                        if key in seen_edges:
                            continue
                        seen_edges.add(key)
                        edges_out.append(
                            {
                                "channel_id": ref.channel_id,
                                "entity_id": ref.entity_id,
                                "role": ref.role,
                            }
                        )

        return {
            "entities": entities_out,
            "channels": channels_out,
            "edges": edges_out,
            "entity_references": entity_references_out,
            "channel_calls": channel_calls_out,
        }


bind_domain_panorama_port(_DomainPanorama())

settings = get_settings()
logger = logging.getLogger(__name__)
install_request_id_log_filter()


def _bootstrap_site(target_settings: Settings) -> None:
    """Site Bootstrap: empty-store seed only. Does not run Foundation Upgrade."""
    assemble_system_parameters()
    ensure_system_schedules()
    ensure_catalog_embed_schedule()
    ensure_entity_embed_schedule()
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
        role_id=super_admin.id,
        status="active",
    )
    ensure_system_user(users)


async def _resume_mirror_deletions(stop: asyncio.Event):
    while not stop.is_set():
        try:
            await asyncio.to_thread(resume_pending_deletions)
        except Exception:
            logger.exception("Pending Mirror deletion reconciliation failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=15)
        except TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    bind_history(None)
    bind_recovery(None)
    adapters = None
    stop = asyncio.Event()
    deletion_task = None
    try:
        adapters = compose_mirrors(settings)
        if adapters is not None:
            bind_management(target=adapters.deletion)
            deletion_task = asyncio.create_task(_resume_mirror_deletions(stop))
            session_factory = get_session_factory()
            history = History(session_factory=session_factory, target=adapters.history_target)
            bind_history(history)
            if settings.mirror_recovery_retry_delays_seconds is not None:
                bind_recovery(Recovery(
                    session_factory=session_factory,
                    history=history,
                    retry_delays=settings.mirror_recovery_retry_delays_seconds,
                ))
        _bootstrap_site(settings)
        (app.state.mirror_diagnostics, app.state.mirror_diagnostic_scope,
         app.state.mirror_fleet_reads) = compose_diagnostics(settings, transaction=session_scope)
        apply_http_runtime()
        open_entity_pool_when_persistent()
        try:
            enqueue_stale_view_jobs()
        except Exception:
            logger.exception("entity access view reconciliation failed")
        yield
    finally:
        bind_history(None)
        bind_recovery(None)
        if deletion_task is not None:
            stop.set()
            await deletion_task
            bind_management()
        if adapters is not None:
            adapters.close()
        reset_entity_engine()
        reset_peek_bulkhead()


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
app.include_router(users_router)
app.include_router(subjects_router)
app.include_router(roles_router)
app.include_router(console_router)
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
app.include_router(mirrors_router)
app.include_router(source_memberships_router)
app.include_router(metadata_catalog_router)
app.include_router(type_mappings_router)
app.include_router(metadata_schedules_router)
app.include_router(structure_diffs_router)
app.include_router(metadata_query_router)
app.include_router(metadata_mcp_router)
app.include_router(entity_mcp_router)
app.include_router(entities_router)
app.include_router(entity_access_router)
app.include_router(entity_data_router)
app.include_router(dictionaries_router)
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
app.add_middleware(RequestIdMiddleware)
