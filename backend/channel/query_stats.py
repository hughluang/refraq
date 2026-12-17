"""Aggregate one Dataset Query per cursor, independent of its fetch count."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import TypedDict

SLOW_QUERY_MS = 5000


class QueryMetrics(TypedDict):
    duration_ms: int
    rows_returned: int
    temp_read_bytes: int | None
    temp_written_bytes: int | None


@dataclass(slots=True)
class QueryTotals:
    query_count: int = 0
    query_duration_ms: int = 0
    max_query_duration_ms: int = 0
    slow_query_count: int = 0
    rows_returned: int = 0
    measured_count: int = 0
    temp_read_bytes: int = 0
    temp_written_bytes: int = 0

    def observe(self, metrics: QueryMetrics) -> None:
        duration = metrics["duration_ms"]
        self.query_count += 1
        self.query_duration_ms += duration
        self.max_query_duration_ms = max(self.max_query_duration_ms, duration)
        self.slow_query_count += int(duration >= SLOW_QUERY_MS)
        self.rows_returned += metrics["rows_returned"]
        read = metrics["temp_read_bytes"]
        written = metrics["temp_written_bytes"]
        if read is not None and written is not None:
            self.measured_count += 1
            self.temp_read_bytes += read
            self.temp_written_bytes += written

    def merge(self, other: QueryTotals) -> None:
        self.query_count += other.query_count
        self.query_duration_ms += other.query_duration_ms
        self.max_query_duration_ms = max(self.max_query_duration_ms, other.max_query_duration_ms)
        self.slow_query_count += other.slow_query_count
        self.rows_returned += other.rows_returned
        self.measured_count += other.measured_count
        self.temp_read_bytes += other.temp_read_bytes
        self.temp_written_bytes += other.temp_written_bytes

    def public(self) -> dict[str, int | None]:
        result = asdict(self)
        if not self.measured_count:
            result.update(temp_read_bytes=None, temp_written_bytes=None)
        return result


@dataclass(frozen=True, slots=True)
class QueryFact:
    job_id: str
    version: int | None
    finished_at: datetime
    node_id: str
    totals: QueryTotals
