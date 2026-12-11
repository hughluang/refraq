"""Official product entry: Foundation Upgrade, then serve."""

from __future__ import annotations

import os
import sys

from backend.core.config import get_settings
from backend.core.runtime import get_runtime_capacity, validate_runtime_capacity
from backend.core.upgrade import migrate_with_advisory_lock, run_upgrade

# Re-export for callers/tests that imported migrate from entry.
__all__ = ["main", "migrate_with_advisory_lock", "run_upgrade"]


def main() -> None:
    settings = get_settings()
    if settings.store_backend != "persistent":
        print(
            "REFRAQ_STORE_BACKEND must be persistent for the official entrypoint",
            file=sys.stderr,
        )
        raise SystemExit(1)
    assert settings.database_url
    try:
        run_upgrade(settings.database_url)
    except Exception as exc:  # noqa: BLE001 — entry must exit non-zero with context
        print(f"upgrade failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    cap = get_runtime_capacity()
    try:
        validate_runtime_capacity(cap)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    import uvicorn

    workers = cap.api_workers if cap.role == "api" else 1
    if workers > 1:
        prom_dir = os.environ.get("PROMETHEUS_MULTIPROC_DIR", "/tmp/refraq-prometheus")
        os.environ["PROMETHEUS_MULTIPROC_DIR"] = prom_dir
        os.makedirs(prom_dir, exist_ok=True)
    uvicorn.run(
        "backend.main:app",
        host=settings.refraq_api_host,
        port=settings.refraq_api_port,
        factory=False,
        workers=workers,
        limit_concurrency=cap.uvicorn_limit_concurrency,
        timeout_keep_alive=cap.timeout_keep_alive,
    )


if __name__ == "__main__":
    main()
