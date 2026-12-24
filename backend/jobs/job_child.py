"""Child entry for a supervised Job. The parent already claimed the row."""

from __future__ import annotations

import importlib
import os
import sys

from backend.core.celery_broker import bind_job_producer
from backend.core.config import get_settings
from backend.jobs.store import CLAIMED_ENV
from backend.worker.channel_links import bind_entity_channel_links
from backend.worker.parameters import assemble_system_parameters


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    target, job_id = args[0], args[1]
    module_name, func_name = target.split(":")
    os.environ[CLAIMED_ENV] = "1"
    bind_job_producer(get_settings())
    assemble_system_parameters()
    bind_entity_channel_links()
    fn = getattr(importlib.import_module(module_name), func_name)
    fn(job_id)


if __name__ == "__main__":
    main()
