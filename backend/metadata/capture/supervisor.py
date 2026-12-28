"""Discover Sources from Management and reconcile independently per Source."""

from contextlib import closing
import os

from backend.core.db import get_session_factory, session_scope
from backend.metadata.capture.credential_store import CredentialStore, credential_volume
from backend.metadata.capture.recovery_dispatch import dispatch_recovery
from backend.metadata.capture.runtime import HEARTBEAT_SECONDS, INSTANCE, CaptureRuntime, state_directory
from backend.metadata.capture.runtime_store import CommandJournal, RuntimeBlocked
from backend.metadata.capture.setup_store import configured, heartbeat_runtime, runtime_sources
from backend.metadata.mirrors.recovery_store import RecoveryRow


def connect_gid():
    raw = os.environ.get("REFRAQ_CONNECT_GID", "").strip()
    if raw:
        return int(raw)
    if os.environ.get("REFRAQ_ENV", "dev") == "prod":
        return 19042
    return os.getgid() or 19042


def supervise(args, stopping):
    directory = state_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    credentials = CredentialStore(credential_volume(), connect_gid())
    with (
        closing(CommandJournal(directory)) as journal,
        closing(CaptureRuntime(
            journal=journal, instance=INSTANCE, directory=directory, credentials=credentials,
        )) as runtime,
    ):
        if not journal.directory.is_absolute():
            raise RuntimeBlocked("private_state_directory_required")
        while not stopping.is_set():
            heartbeat_runtime(valid_seconds=HEARTBEAT_SECONDS, credential_store=runtime.credentials.probe())
            if not configured():
                runtime.close()
                if args.once or args.dispatch_recovery:
                    return 0
                stopping.wait(5)
                continue
            assigned = runtime_sources()
            if args.dispatch_recovery:
                with session_scope() as session:
                    operation = session.get(RecoveryRow, args.dispatch_recovery)
                    if not operation or operation.source_id not in assigned:
                        return 2
                    assigned = [operation.source_id]
            blocked = False
            for sid in assigned:
                heartbeat_runtime(valid_seconds=HEARTBEAT_SECONDS, credential_store=runtime.credentials.probe())
                try:
                    if args.dispatch_recovery:
                        dispatch_recovery(session_factory=get_session_factory(), operation_id=args.dispatch_recovery,
                                          source_id=sid)
                    runtime.poll_once(sid)
                except Exception:
                    print("capture_source_blocked", flush=True)
                    blocked = True
            for sid in set(runtime.live) - set(assigned):
                runtime._drop(sid)
            if args.once or args.dispatch_recovery:
                return 2 if blocked else 0
            stopping.wait(5)
    return 0
