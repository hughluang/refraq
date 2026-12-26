"""Connect credential helper. Requires Python 3.10+ and a private, dedicated writable directory."""

import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
from urllib.error import HTTPError

REVISION=re.compile(r"refraq_[a-f0-9]{24}_[a-f0-9]{32}")
FILES={"source.ca","source.p12","identity.p12","history.p12","source.properties","history.properties","login.properties"}


class Direct(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):
        return None


def exchange(url,token,payload):
    req=Request(url,data=json.dumps(payload).encode(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
    with build_opener(Direct,ProxyHandler({})).open(req,timeout=15) as response:
        return json.load(response)


def installed(root):
    return {d.name for d in root.iterdir() if REVISION.fullmatch(d.name) and d.is_dir() and not d.is_symlink()}


def synchronize(root,response):
    keep=set(response["keep"])
    for name,files in response["updates"].items():
        if not REVISION.fullmatch(name) or name not in keep or set(files)-FILES or "login.properties" not in files:
            raise ValueError("Invalid credential manifest")
        if name in installed(root):
            continue
        pending=Path(tempfile.mkdtemp(dir=root))
        try:
            for key,value in files.items():
                with (pending/key).open("xb") as out:
                    out.write(base64.b64decode(value,validate=True))
                    out.flush()
                    os.fsync(out.fileno())
            pending.rename(root/name)
        finally:
            if pending.exists():
                shutil.rmtree(pending)
    for name in installed(root)-keep:
        shutil.rmtree(root/name)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",required=True)
    parser.add_argument("--directory",type=Path,required=True)
    args=parser.parse_args()
    url=urlsplit(args.url)
    if url.scheme!="https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        parser.error("HTTPS base URL required")
    os.umask(0o077)
    root=args.directory
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if root.is_symlink() or root.stat().st_uid!=os.geteuid() or root.stat().st_mode & 0o077:
        parser.error("Use a private directory owned by the Connect user")
    base=args.url.rstrip("/")+"/mirror-setup/agent/"
    state=Path.home()/".refraq-cdc"
    if state.resolve().is_relative_to(root.resolve()):
        parser.error("Keep device state outside the Connect mount")
    if state.exists():
        if state.is_symlink() or state.stat().st_mode & 0o077 or state.stat().st_uid!=os.geteuid():
            parser.error("Invalid private device state")
        saved=json.loads(state.read_text())
        if saved["base"]!=base:
            parser.error("Paired to a different site")
        token=saved["token"]
    else:
        token=exchange(base+"pair",getpass.getpass("Pairing code: ").strip(),{})["token"]
        with state.open("x") as out:
            json.dump(dict(base=base,token=token),out)
    while True:
        try:
            synchronize(root,exchange(base+"poll",token,{"installed":sorted(installed(root))}))
        except HTTPError as error:
            if error.code==401:
                synchronize(root,dict(updates={},keep=[]))
                state.unlink()
                raise SystemExit("Pairing revoked")
            print("CDC service unavailable. Retrying.",flush=True)
        except (ValueError,OSError,KeyError):
            print("Synchronization failed. Check the site and credential directory.",flush=True)
        time.sleep(5)


if __name__=="__main__":
    main()
