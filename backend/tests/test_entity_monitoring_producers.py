"""Volume and access logs are produced through the deepened interfaces.

Publish creates the physical table and the day-0 snapshot. The recording
table port supplies the row estimate. MCP describe writes the access log.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("REDIS_URL", None)
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.service_health.usage import reset_call_usage_store  # noqa: E402
from backend.admin.principal import mcp_authorization  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.roles import seed_roles  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.core.time import format_instant, utc_now  # noqa: E402
from backend.entity.access.store import get_access_store  # noqa: E402
from backend.entity.channel_links import (  # noqa: E402
    EntityChannelLinkSummary,
    EntityChannelLinkTarget,
    bind_channel_link_port,
)
from backend.entity.ddl import ENTITY_DATA_SCHEMA  # noqa: E402
from backend.entity.mcp.server import mcp  # noqa: E402
from backend.entity.monitoring import assess_entity, viewer_for  # noqa: E402
from backend.entity.monitoring.volume import (  # noqa: E402
    get_volume_store,
    reset_volume_store,
    run_entity_volume_snapshot,
)
from backend.entity.table_port import (  # noqa: E402
    RecordingEntityTablePort,
    bind_entity_table_port,
)
from backend.main import app  # noqa: E402
from backend.tests.test_entity_align import _create, _publish  # noqa: E402
from backend.worker.app import celery_app  # noqa: E402

celery_app.conf.task_always_eager = True
celery_app.conf.task_eager_propagates = True


@pytest.fixture(autouse=True)
def _clear_call_usage() -> None:
    yield
    reset_call_usage_store()


@pytest.fixture()
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_ids=(admin.id,),
        status="active",
    )
    with TestClient(app) as test_client:
        login = test_client.post(
            "/auth/login", json={"account": "admin", "password": "secret"}
        )
        assert login.status_code == 200, login.text
        yield test_client


def _describe(secret: str, table_name: str) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        with mcp_authorization(f"Bearer {secret}"):
            result = await mcp.call_tool(
                "describe_entity", {"table_name": table_name}
            )
        return json.loads(result.content[0].text)

    return asyncio.run(_run())


def test_publish_snapshot_and_mcp_describe_feed_monitoring(
    client: TestClient,
) -> None:
    reset_volume_store()
    port = RecordingEntityTablePort()
    bind_entity_table_port(port)
    entity = _create(client)
    published = _publish(client, entity)
    assert published["job"]["status"] == "succeeded"
    physical = published["job"]["result"]["table_name"]
    assert physical != entity["table_name"]
    with pytest.raises(KeyError):
        port.seed_table_rows(ENTITY_DATA_SCHEMA, entity["table_name"], 40, analyzed=True)

    port.seed_table_rows(ENTITY_DATA_SCHEMA, physical, 40, analyzed=True)
    counted = run_entity_volume_snapshot()
    assert counted["snapshotted"] == 1
    snaps = get_volume_store().list_for_entities(
        [entity["id"]], since_day=utc_now().date()
    )
    assert snaps[-1].row_estimate == 40
    assert snaps[-1].exact is False

    expires = format_instant(utc_now() + timedelta(days=7))
    token = client.post("/tokens", json={"name": "monitor-pat", "expires_at": expires})
    assert token.status_code == 201, token.text
    described = _describe(token.json()["secret"], entity["table_name"])
    assert "error" not in described, described
    logs = get_access_store().logs_for_entity(entity["id"])
    schema_logs = [item for item in logs if item.verb == "schema"]
    assert schema_logs
    assert schema_logs[-1].surface == "entity_mcp"
    assert schema_logs[-1].outcome_code == "ok"

    class _Links:
        def links_for_entities(self, entity_ids, *, user):  # type: ignore[no-untyped-def]
            return {
                entity["id"]: EntityChannelLinkSummary(
                    writes=(
                        EntityChannelLinkTarget(
                            channel_id="ch_1",
                            name="ERP Sync",
                            schedule_interval_seconds=3600,
                        ),
                    )
                )
            }

    bind_channel_link_port(_Links())
    try:
        admin = get_user_store().get_by_account("admin")
        assert admin is not None
        detail = assess_entity(viewer_for(admin), entity["id"], window="24h")
    finally:
        bind_channel_link_port(None)

    assert detail.pillars["volume"].status == "healthy"
    assert detail.pillars["volume"].sli_value == 40
    assert detail.pillars["freshness"].status == "unhealthy"
    assert detail.pillars["freshness"].reason_code == "NEVER_WRITTEN"
    assert detail.pillars["service"].status == "healthy"
    assert detail.pillars["structure"].status == "healthy"
