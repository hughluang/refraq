"""ORM for platform Scheduled Task rows."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db import Base
from backend.core.time import UtcDateTime

REAPER_SCHEDULE_KEY = "jobs_reap_stuck_running"
REAPER_TASK_NAME = "backend.worker.tasks.reap_stuck_jobs"
ADMISSION_SWEEP_SCHEDULE_KEY = "jobs_admission_sweep"
ADMISSION_SWEEP_TASK_NAME = "backend.worker.tasks.sweep_job_admission"


class ScheduledTaskRow(Base):
    __tablename__ = "scheduled_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cron: Mapped[str | None] = mapped_column(String(128), nullable=True)
    commitment_timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC"
    )
    running_timeout_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    task_name: Mapped[str] = mapped_column(String(256), nullable=False)
    args_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    kwargs_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    undeletable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    store_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    owner_ref: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)
    access_stamp: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
