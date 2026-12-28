"""Source-side CDC clock. SQL Server log age uses the source clock, not the runtime clock."""

from datetime import timedelta

from sqlalchemy import text

from backend.core.time import format_instant, utc_now
from backend.metadata.capture.observations import MSSQL_AGENT_SQL
from backend.metadata.capture.standard_profile import source_connection
from backend.metadata.mirrors.progress import STALL_SECONDS

MSSQL_LOG_SQL = """
SELECT DATEDIFF(second, MAX(tran_end_time), SYSDATETIME()) AS age_seconds
FROM cdc.lsn_time_mapping
"""


def observe(source, tls):
    now = utc_now()
    observed_at = format_instant(now)
    if source.engine != "mssql":
        return dict(supported=False, observed_at=observed_at, log_age_seconds=None, log_through=None,
                    agent_running=None, stalled=False, stall_reason=None)
    try:
        with source_connection(source, tls) as connection:
            age = connection.execute(text(MSSQL_LOG_SQL)).scalar()
            status = connection.execute(text(MSSQL_AGENT_SQL)).scalar()
    except Exception:
        return dict(supported=True, observed_at=observed_at, log_age_seconds=None, log_through=None,
                    agent_running=None, stalled=True, stall_reason="clock_unavailable", unavailable=True)
    age_seconds = int(age) if type(age) is int or (isinstance(age, float) and age >= 0) else None
    if age_seconds is not None and age_seconds < 0:
        age_seconds = 0
    agent_running = None if status is None else str(status) == "Running"
    log_through = format_instant(now - timedelta(seconds=age_seconds)) if age_seconds is not None else None
    reason = None
    if agent_running is False:
        reason = "agent_stopped"
    elif age_seconds is not None and age_seconds > STALL_SECONDS:
        reason = "log_idle"
    return dict(supported=True, observed_at=observed_at, log_age_seconds=age_seconds, log_through=log_through,
                agent_running=agent_running, stalled=reason is not None, stall_reason=reason)
