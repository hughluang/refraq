"""Source maintainers own their connection. Only Settings owns site trust and target."""

from fastapi import APIRouter, Depends, Query, Request

from backend.admin.deps import (
    get_actor_token_id,
    get_current_principal,
    require_any_permission,
    require_permission,
)
from backend.admin.user_store import UserRecord
from backend.core.admission import await_admitted
from backend.core.config import get_settings
from backend.metadata.capture import ca_library
from backend.metadata.capture.setup_config import SitePatch, SourcePatch
from backend.metadata.capture.setup_store import (
    audit,
    site_setup,
    snapshot,
    transaction,
)
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.mirrors.errors import reject
from backend.metadata.source_access import source_ids_for
from backend.metadata.sources.service import require_source_permission
from backend.metadata.sources.store import get_source_store

router = APIRouter(tags=["mirrors"])


def _maintainer(source_id: str, user: UserRecord = Depends(require_permission("sources:write"))):
    record = require_source_permission(user.id, source_id, "sources:write")
    if not record.engine:
        reject("SOURCE_ACCESS_REQUIRED", 422)
    return user


@router.get("/sources/{source_id}/mirror-setup")
def read_setup(source_id: str, user=Depends(_maintainer)):
    return snapshot(source_id)


@router.patch("/sources/{source_id}/mirror-setup")
def save_setup(source_id: str, payload: SourcePatch, request: Request, user=Depends(_maintainer)):
    return snapshot(source_id, patch=payload, actor=(user.id, get_actor_token_id(request)))


@router.post("/sources/{source_id}/mirror-runtime-check", status_code=202)
def start_check(source_id: str, request: Request, user=Depends(_maintainer)):
    return snapshot(source_id, check=True, actor=(user.id, get_actor_token_id(request)))["status"]


@router.get("/sources/{source_id}/mirror-runtime-check")
def read_check(source_id: str, user=Depends(_maintainer)):
    return snapshot(source_id, status_only=True)


@router.get("/mirror-setup/site")
def read_site(user=Depends(require_any_permission("settings:read", "settings:write"))):
    return site_setup()


@router.patch("/mirror-setup/site")
def save_site(payload: SitePatch, request: Request, user=Depends(require_permission("settings:write"))):
    return site_setup(payload, actor=(user.id, get_actor_token_id(request)))


@router.post("/mirror-setup/site/check")
async def check_site(payload: SitePatch, request: Request, user=Depends(require_permission("settings:write"))):
    def run():
        _, config = site_setup(payload, preview=True)
        if not config.get("target"):
            reject("MIRROR_ENDPOINT_REQUIRED", 422)
        adapters = compose_mirrors(get_settings(), target=config["target"])
        if not adapters:
            reject("MIRROR_READ_UNAVAILABLE", 503)
        adapters.close()
        with transaction() as session:
            audit(
                session, (user.id, get_actor_token_id(request)), "site", "check", {"revision": payload.revision}
            )
        return {"target": "verified", "trust_configured": len(config.get("trust", {})) == 3}

    return await await_admitted(user.id, run)


@router.get("/mirror-setup")
def source_options(q: str = "", source_id: str | None = None, user=Depends(require_permission("sources:write"))):
    scope = source_ids_for(user.id, "sources:write")
    ids = None if scope.all_sources else scope.source_ids
    if source_id:
        ids = {source_id} if ids is None or source_id in ids else set()
    records, _ = get_source_store().list_sources(visible_ids=ids, query_text=q, limit=20)
    return [{"id": r.id, "name": r.name, "key": r.key} for r in records if r.engine]


def _ca_page(
    q: str = Query("", max_length=128), limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)
):
    return q.strip(), limit, offset


@router.get("/mirror-setup/cas")
def site_cas(page=Depends(_ca_page), user=Depends(require_any_permission("settings:read", "settings:write"))):
    with transaction() as session:
        return ca_library.catalog(session, *page)


@router.get("/sources/{source_id}/mirror-setup/cas")
def source_cas(source_id: str, page=Depends(_ca_page), user=Depends(_maintainer)):
    with transaction() as session:
        return ca_library.catalog(session, *page, selectable=True)


@router.post("/mirror-setup/cas", status_code=201)
def import_ca(
    payload: ca_library.ImportCa, request: Request, user=Depends(require_permission("settings:write"))
):
    with transaction() as session:
        row = ca_library.create(session, payload)
        audit(session, (user.id, get_actor_token_id(request)), row["id"], "ca_import", {"revision": 1})
        return row


@router.patch("/mirror-setup/cas/{ca_id}")
def edit_ca(
    ca_id: str,
    payload: ca_library.EditCa,
    request: Request,
    user=Depends(require_permission("settings:write")),
):
    with transaction() as session:
        row = ca_library.edit(session, ca_id, payload)
        audit(
            session,
            (user.id, get_actor_token_id(request)),
            ca_id,
            "ca_edit",
            {"revision": row["revision"], "enabled": row["enabled"]},
        )
        return row


@router.get("/mirror-setup/cas/{ca_id}/usage")
def ca_usage(
    ca_id: str,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _user=Depends(require_any_permission("settings:read", "settings:write")),
    principal=Depends(get_current_principal),
):
    scope = source_ids_for(principal, "sources:write")
    with transaction() as session:
        return ca_library.usage(session, ca_id, scope, limit, offset)
