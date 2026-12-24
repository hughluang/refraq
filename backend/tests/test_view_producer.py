"""Check producer entry points without inheriting the API's Celery application."""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("role", ["entity_mcp", "job_child"])
@pytest.mark.parametrize("explicit", [False, True])
def test_standalone_view_producer(role, explicit):
    env = dict(os.environ)
    env.pop("CELERY_BROKER_URL", None)
    env.pop("CELERY_TASK_ALWAYS_EAGER", None)
    env.update(
        REFRAQ_STORE_BACKEND="persistent",
        REFRAQ_PROCESS_ROLE=role,
        DATABASE_URL="postgresql+psycopg://invalid.invalid/test",
        REDIS_URL="redis://redis.invalid:6379/0",
        EXPECTED_BROKER="redis://redis.invalid:6379/2",
    )
    if explicit:
        env["CELERY_BROKER_URL"] = env["EXPECTED_BROKER"] = (
            "redis://other.invalid:6379/4"
        )
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from backend.core.config import Settings
Settings.model_config['env_file'] = None
if os.environ['REFRAQ_PROCESS_ROLE'] == 'entity_mcp':
    from backend.entity.mcp.http import create_mcp_http_app
    with patch('backend.entity.mcp.http.assemble_system_parameters'):
        create_mcp_http_app()
else:
    from backend.jobs import job_child
    with patch.object(job_child, 'assemble_system_parameters'), patch.object(job_child, 'bind_entity_channel_links'):
        job_child.main(['builtins:bool', 'job_id'])
from backend.entity.tasks import run_job
assert 'backend.worker.app' not in sys.modules
def check():
    assert run_job.app.conf.broker_url == os.environ['EXPECTED_BROKER']
    assert run_job.app.conf.task_default_queue == 'celery'
check()
with ThreadPoolExecutor(1) as pool:
    pool.submit(check).result()
""",
        ],
        env=env,
        check=True,
        timeout=30,
    )
