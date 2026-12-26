"""Outbound-only Connect file provider. Store only digests of pairing and device tokens."""

import base64
import hashlib
import json
import secrets
from datetime import timedelta

from backend.core.secrets import decrypt_secret, encrypt_secret
from backend.core.time import utc_now
from backend.metadata.capture.setup_store import assert_inactive, audit, read, save, transaction
from backend.metadata.mirrors.errors import reject
from sqlalchemy import select


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def issue(actor, *, revoke=False):
    with transaction() as session:
        site=read(session,"site",lock=True)
        status=dict(site.status)
        if revoke:
            assert_inactive(session)
            for key in ("device","pair","until","agent_until"):
                status.pop(key,None)
            response=None
        else:
            code=secrets.token_urlsafe(32)
            until=utc_now()+timedelta(minutes=10)
            status.update(pair=digest(code),until=until.timestamp())
            response=dict(code=code,expires_at=until)
        site.status=status
        save(session,site)
        audit(session,actor,"site","revoke" if revoke else "pair_code",{})
        return response


def authenticate(status,key,token):
    if not token or len(token)>128 or not secrets.compare_digest(status.get(key,""),digest(token)):
        reject("MIRROR_AGENT_UNAUTHORIZED",401)


def exchange(code):
    with transaction() as session:
        site=read(session,"site",lock=True)
        status=dict(site.status)
        authenticate(status,"pair",code)
        if status.pop("until",0)<=utc_now().timestamp():
            reject("MIRROR_AGENT_UNAUTHORIZED",401)
        status.pop("pair")
        token=secrets.token_urlsafe(40)
        site.status=dict(status,device=digest(token),agent_until=0)
        save(session,site)
        return {"token":token}


def stage(row, directory, name):
    """Publish an immutable revision. Keep the previous one until Connect has switched."""
    files={f.name:base64.b64encode(f.read_bytes()).decode() for f in directory.iterdir() if f.is_file()}
    row.status=dict(row.status,staged=name,files=encrypt_secret(json.dumps(files)))


def poll(token, installed):
    from backend.metadata.capture.setup_store import SetupRow
    from backend.metadata.sources.store import get_source_store
    with transaction() as session:
        site=read(session,"site",lock=True)
        authenticate(site.status,"device",token)
        site.status=dict(site.status,agent_until=utc_now().timestamp()+45)
        if session is None:
            rows=list(get_source_store().mirror_setup.values())
        else:
            rows=session.scalars(select(SetupRow).where(SetupRow.source_id.is_not(None)).order_by(
                SetupRow.scope).with_for_update()).all()
        keep=[]
        updates={}
        for row in rows:
            if not row.source_id:
                continue
            status=row.status
            if status.get("live"):
                keep.append(status["live"])
            name=status.get("staged")
            if not name:
                continue
            keep.append(name)
            if name not in installed and len(updates)<4:
                updates[name]=json.loads(decrypt_secret(status["files"]))
            if (name in installed) != (status.get("device")==site.status["device"] and status.get("installed")==name):
                row.status=dict(status,device=site.status["device"],installed=name if name in installed else None)
                save(session,row)
        save(session,site)
        return dict(keep=keep,updates=updates)
