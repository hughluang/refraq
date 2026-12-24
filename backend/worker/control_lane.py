"""In-process control-lane queue routing and consumer for single-worker isolation."""

from __future__ import annotations

import logging
import socket
import threading
from typing import Any

from celery import Celery
from celery.signals import worker_ready, worker_shutdown
from kombu import Connection, Consumer, Exchange, Queue

from backend.core.celery_broker import JOB_QUEUE

__all__ = [
    "CONTROL_QUEUE",
    "CONTROL_TASK_NAMES",
    "CONTROL_TASK_ROUTES",
    "HEAVY_QUEUE",
    "TASK_QUEUES",
    "install_control_lane",
]

logger = logging.getLogger(__name__)

CONTROL_QUEUE = "refraq.control"
HEAVY_QUEUE = JOB_QUEUE

CONTROL_TASK_NAMES: frozenset[str] = frozenset(
    {
        "backend.channel.schedules.fire_scheduled_channel_run",
        "backend.metadata.source_jobs.fire_scheduled_structure",
        "backend.metadata.source_jobs.fire_scheduled_join_detection",
        "backend.metadata.catalog_embed_jobs.schedule.fire_scheduled_catalog_embed",
        "backend.entity.embed_jobs.schedule.fire_scheduled_entity_embed",
        "backend.worker.tasks.deliver_notifications",
        "backend.worker.tasks.reap_stuck_jobs",
        "backend.worker.tasks.sweep_job_admission",
        "backend.worker.tasks.purge_access_logs",
        "backend.worker.tasks.rollup_entity_access_hourly",
        "backend.worker.tasks.purge_change_logs",
        "backend.channel.tasks.purge_run_records",
        "backend.channel.tasks.purge_inbound_rejections",
        "backend.channel.tasks.purge_inbound_dedup",
        "backend.worker.tasks.purge_service_events",
        "backend.worker.tasks.purge_call_usage",
        "backend.worker.tasks.snapshot_entity_volumes",
        "backend.worker.tasks.retire_entity_versions",
        "backend.worker.tasks.analyze_entity_tables",
    }
)

CONTROL_TASK_ROUTES: dict[str, dict[str, str]] = {
    name: {"queue": CONTROL_QUEUE} for name in sorted(CONTROL_TASK_NAMES)
}

TASK_QUEUES: tuple[Queue, ...] = (
    Queue(HEAVY_QUEUE, Exchange(HEAVY_QUEUE), routing_key=HEAVY_QUEUE),
    Queue(CONTROL_QUEUE, Exchange(CONTROL_QUEUE), routing_key=CONTROL_QUEUE),
)

_stop = threading.Event()
_thread: threading.Thread | None = None
_thread_lock = threading.Lock()


def _dispatch_control_message(app: Celery, body: Any, message: Any) -> None:
    headers = getattr(message, "headers", None) or {}
    task_name = headers.get("task")
    task_id = headers.get("id")
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] = {}
    if isinstance(body, (list, tuple)) and len(body) >= 2:
        args = tuple(body[0] or ())
        kwargs = dict(body[1] or {})
    elif isinstance(body, dict) and "task" in body:
        task_name = task_name or body.get("task")
        task_id = task_id or body.get("id")
        args = tuple(body.get("args") or ())
        kwargs = dict(body.get("kwargs") or {})

    try:
        if not isinstance(task_name, str) or task_name not in app.tasks:
            logger.warning("control lane: unknown task %r", task_name)
            return
        task = app.tasks[task_name]
        task.apply(args=args, kwargs=kwargs, task_id=task_id)
    except Exception:
        logger.exception("control lane task failed task=%s id=%s", task_name, task_id)
    finally:
        message.ack()


def _run_control_loop(app: Celery) -> None:
    broker_url = str(app.conf.broker_url or "")
    queue = Queue(CONTROL_QUEUE, Exchange(CONTROL_QUEUE), routing_key=CONTROL_QUEUE)
    while not _stop.is_set():
        try:
            with Connection(broker_url) as conn:
                conn.ensure_connection(max_retries=3)
                with Consumer(
                    conn,
                    queues=[queue],
                    callbacks=[
                        lambda body, msg: _dispatch_control_message(app, body, msg)
                    ],
                    prefetch_count=1,
                ):
                    while not _stop.is_set():
                        try:
                            conn.drain_events(timeout=1.0)
                        except socket.timeout:
                            continue
        except Exception:
            if not _stop.is_set():
                logger.exception("control lane consumer error; reconnecting")
                _stop.wait(timeout=2.0)


def install_control_lane(app: Celery) -> None:
    """Connect worker lifecycle signals to run the in-process control consumer."""

    @worker_ready.connect(weak=False)
    def _on_ready(**_kwargs: object) -> None:
        global _thread
        if app.conf.task_always_eager:
            return
        broker_url = str(app.conf.broker_url or "")
        if not broker_url or broker_url.startswith("memory://"):
            return
        with _thread_lock:
            if _thread is not None and _thread.is_alive():
                return
            _stop.clear()
            _thread = threading.Thread(
                target=_run_control_loop,
                args=(app,),
                name="refraq-control-lane",
                daemon=True,
            )
            _thread.start()

    @worker_shutdown.connect(weak=False)
    def _on_shutdown(**_kwargs: object) -> None:
        global _thread
        _stop.set()
        with _thread_lock:
            t = _thread
            _thread = None
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
