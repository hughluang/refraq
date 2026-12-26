"""Optional site CDC service and source-scoped preparation."""
from pathlib import Path
from fastapi import Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer
from pydantic import Field
from sqlalchemy import select
from backend.metadata.capture.setup_config import Strict
from backend.metadata.capture.setup_store import read, unseal, enabled, probe_site
from backend.metadata.capture import pairing
from backend.metadata.capture.source_preparation import PreparationRequest, prepare_source
from backend.metadata.models import CatalogObjectRow
from backend.metadata.catalog.store import get_catalog_store
from backend.metadata.mirrors.errors import MirrorError
from backend.metadata.mirrors.service import set_enabled_for_object, read_published_scope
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


@router.get("/mirror-setup/status")
def cdc_status(_user=Depends(require_permission("console:access"))):
    return {"enabled":enabled()}


@router.get("/mirror-setup/site")
def read_site(user=Depends(require_any_permission("settings:read", "settings:write"))):
    return site_setup()


@router.patch("/mirror-setup/site")
async def save_site(payload: SitePatch, request: Request, user=Depends(require_permission("settings:write"))):
    def run():
        cluster=None
        if payload.enabled is True or (payload.enabled is None and enabled()):
            report,cluster=probe_site(payload)
            if not report["ready"]:
                reject("MIRROR_CONTROL_CONFLICT")
        return site_setup(payload, actor=(user.id,get_actor_token_id(request)),verified_cluster=cluster)
    return await await_admitted(user.id,run)


@router.post("/mirror-setup/site/check")
async def check_site(payload: SitePatch, user=Depends(require_permission("settings:write"))):
    return await await_admitted(user.id,lambda:probe_site(payload)[0])


@router.post("/mirror-setup/site/agents")
def pair_agent(request: Request,response:Response,user=Depends(require_permission("settings:write"))):
    response.headers["Cache-Control"]="no-store"
    return pairing.issue((user.id,get_actor_token_id(request)))


@router.delete("/mirror-setup/site/agents",status_code=204)
def revoke_agent(request: Request,user=Depends(require_permission("settings:write"))):
    pairing.issue((user.id,get_actor_token_id(request)),revoke=True)
    return Response(status_code=204)


@router.get("/mirror-setup/site/agents/script")
def script(user=Depends(require_permission("settings:write"))):
    return FileResponse(Path(pairing.__file__).with_name("cdc_agent.py"),filename="cdc_agent.py",media_type="text/plain")


class Poll(Strict):
    installed:list[str]=Field(max_length=10000)


@router.post("/mirror-setup/agent/pair")
def pair_device(response:Response,token=Depends(HTTPBearer())):
    response.headers["Cache-Control"]="no-store"
    return pairing.exchange(token.credentials)


@router.post("/mirror-setup/agent/poll")
def poll(payload: Poll,response:Response,token=Depends(HTTPBearer())):
    response.headers["Cache-Control"]="no-store"
    return pairing.poll(token.credentials,set(payload.installed))


class Batch(Strict):
    object_ids:list[str]=Field(min_length=1,max_length=100)
    enabled:bool


@router.post("/sources/{source_id}/mirror-batch")
def batch(source_id:str,payload:Batch,request:Request,user=Depends(_maintainer),
          _reader=Depends(require_permission("metadata:read"))):
    require_source_permission(user.id,source_id,"metadata:read")
    items=[]
    for object_id in dict.fromkeys(payload.object_ids):
        try:
            result=set_enabled_for_object(object_id,source_id=source_id,enabled=payload.enabled,
                actor_user_id=user.id,actor_token_id=get_actor_token_id(request))
            items.append(dict(object_id=object_id,ok=True,operation_id=result["operation_id"]))
        except MirrorError as error:
            items.append(dict(object_id=object_id,ok=False,code=error.code))
    return {"items":items}


@router.post("/sources/{source_id}/capture-prepare")
async def prepare(source_id:str,payload:PreparationRequest,request:Request,user=Depends(_maintainer),
                  _reader=Depends(require_permission("metadata:read"))):
    def run():
        source=require_source_permission(user.id,source_id,"metadata:read")
        if not enabled() or source.status!="active":
            reject("MIRROR_CONTROL_CONFLICT")
        with transaction() as session:
            data=unseal(read(session,source_id))
            if session is None:
                objects=get_catalog_store().list_objects(source_id,object_type="table",include_absent=False)[0]
                known={f"{obj.schema_name}.{obj.name}" for obj in objects}
            else:
                name=CatalogObjectRow.schema_name+"."+CatalogObjectRow.name
                known=set(session.scalars(select(name).where(CatalogObjectRow.source_id==source_id,
                    CatalogObjectRow.is_present,CatalogObjectRow.object_type=="table",name.in_(payload.tables))))
            if not set(payload.tables)<=known:
                reject("MIRROR_NOT_FOUND",404)
            tables=set(payload.tables)|{t["qualified_table"] for t in read_published_scope(session,source_id) if t["included"]}
            actor=(user.id,get_actor_token_id(request))
            if payload.confirm:
                audit(session,actor,source_id,"prepare_requested",{"count":len(tables)})
        return prepare_source(source,data,payload.model_copy(update={"tables":sorted(tables)}),actor=actor)
    return await await_admitted(user.id,run)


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
