"""Dispatch an audited whole-Source replacement using the built-in target."""

from backend.core.config import get_settings
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.mirrors.history import History
from backend.metadata.mirrors.recovery import Recovery
from backend.metadata.mirrors.recovery_store import RecoveryRow
from backend.metadata.mirrors.errors import MirrorError


class StandardRecovery:
    def inspect(self, *, session, mirror, now):
        raise MirrorError("MIRROR_READ_UNAVAILABLE", 503)

    def submit(self, **command):
        return dict(operation_id=command["operation_id"], state="accepted",
                    capture_generation=command["capture_generation"], generation_id=command["generation_id"])


def dispatch_recovery(*, settings=None, session_factory, operation_id, source_id, signals=None):
    settings = settings or get_settings()
    if settings.mirror_recovery_retry_delays_seconds is None:
        raise RuntimeBlocked("recovery_retry_budget_required")
    adapters = compose_mirrors(settings)
    if adapters is None:
        raise RuntimeBlocked("recovery_target_unavailable")
    try:
        with session_factory() as session:
            row = session.get(RecoveryRow, operation_id)
            if row is None or row.source_id != source_id:
                raise MirrorError("MIRROR_CONTROL_CONFLICT", 409)
        recovery = Recovery(session_factory=session_factory, runtime=StandardRecovery(),
                            history=History(session_factory=session_factory, target=adapters.history_target),
                            retry_delays=settings.mirror_recovery_retry_delays_seconds)
        return recovery.dispatch(operation_id=operation_id)
    finally:
        adapters.close()
