"""Staging column types: native names, Normalized Types, and PostgreSQL format_type."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.core.staging_types import (
    StagingColumnType,
    canonicalize_native_type,
    classify_temporal_native,
)


def test_canonicalize_drops_parentheses_and_folds_space() -> None:
    assert canonicalize_native_type("  NUMBER(10, 0) ") == "number"
    assert canonicalize_native_type("TIMESTAMP(6) WITH LOCAL TIME ZONE") == (
        "timestamp with local time zone"
    )


def test_native_decimal_keeps_precision_and_scale() -> None:
    bare = StagingColumnType.from_native_type(
        "oracle", "NUMBER", normalized_type="decimal"
    )
    assert bare.postgres_type() == "numeric"
    bounded = StagingColumnType.from_native_type(
        "oracle", "NUMBER(10,0)", normalized_type="decimal"
    )
    assert (bounded.precision, bounded.scale, bounded.temporal_kind) == (10, 0, None)
    assert bounded.postgres_type() == "numeric(10,0)"
    wide = StagingColumnType.from_native_type(
        "oracle", "NUMBER(38)", normalized_type="decimal"
    )
    assert wide.postgres_type() == "numeric(38,0)"


def test_interval_precision_follows_second_or_the_type_itself() -> None:
    assert classify_temporal_native("postgresql", "interval day(2) to second(6)") == (
        "interval_fixed",
        6,
    )
    assert classify_temporal_native("postgresql", "interval(3)") == ("interval", 3)
    assert classify_temporal_native("postgresql", "interval day(2) to second") == (
        "interval_fixed",
        None,
    )
    assert classify_temporal_native("postgresql", "interval year(2) to month") == (
        "interval_calendar",
        None,
    )
    streamed = StagingColumnType.from_native_type(
        "oracle",
        "INTERVAL DAY TO SECOND(6)",
        normalized_type="interval",
    )
    assert (streamed.temporal_kind, streamed.precision) == ("interval_fixed", 6)
    assert streamed.postgres_type() == "interval"


def test_oracle_date_is_a_timestamp_without_time_zone() -> None:
    column = StagingColumnType.from_native_type(
        "oracle", "DATE", normalized_type="timestamp"
    )
    assert column.temporal_kind == "local_datetime"
    assert column.postgres_type() == "timestamp without time zone"
    assert (
        classify_temporal_native("postgresql", "DATE") == ("date", None)
    )
    assert classify_temporal_native("mssql", "timestamp") == (None, None)


def test_normalized_type_builds_the_same_postgres_ddl() -> None:
    assert StagingColumnType("string").postgres_type() == "text"
    assert StagingColumnType("integer").postgres_type() == "bigint"
    assert StagingColumnType("decimal").postgres_type() == "numeric"
    precise = StagingColumnType("decimal", precision=10, scale=2)
    assert precise.postgres_type() == "numeric(10,2)"
    zoned = StagingColumnType(
        "timestamp",
        precision=3,
        with_time_zone=True,
        temporal_kind="timestamp_with_time_zone",
    )
    assert zoned.postgres_type() == "timestamp(3) with time zone"
    with pytest.raises(ValueError):
        StagingColumnType("not-a-type").postgres_type()


def test_format_type_folds_back_without_inventing_local_time_zone() -> None:
    numeric = StagingColumnType.from_postgres_format_type("numeric(10,2)")
    assert numeric.normalized_type == "decimal"
    assert numeric.postgres_type() == "numeric(10,2)"
    assert StagingColumnType.from_postgres_format_type("numeric").postgres_type() == (
        "numeric"
    )
    varying = StagingColumnType.from_postgres_format_type("character varying(40)")
    assert varying.normalized_type == "string"
    stamped = StagingColumnType.from_postgres_format_type(
        "timestamp(3) without time zone"
    )
    assert (stamped.normalized_type, stamped.temporal_kind, stamped.precision) == (
        "timestamp",
        "local_datetime",
        3,
    )
    assert stamped.postgres_type() == "timestamp(3) without time zone"
    local = StagingColumnType.from_postgres_format_type(
        "timestamp with local time zone"
    )
    assert local.temporal_kind is None
    assert local.normalized_type == "unknown"
    assert StagingColumnType.from_postgres_format_type("geometry").normalized_type == (
        "unknown"
    )
    assert StagingColumnType.from_postgres_format_type("jsonb").normalized_type == "json"


def test_local_time_zone_and_fine_precision_conflict_before_sql() -> None:
    local = StagingColumnType.from_native_type(
        "oracle",
        "TIMESTAMP(9) WITH LOCAL TIME ZONE",
        normalized_type="timestamp",
    )
    conflict = local.target_conflict()
    assert conflict is not None
    assert conflict["target_limit"] == (
        "PostgreSQL has no type that preserves TIMESTAMP WITH LOCAL TIME ZONE"
    )
    fine = StagingColumnType(
        "timestamp",
        precision=7,
        temporal_kind="local_datetime",
    )
    limited = fine.target_conflict()
    assert limited is not None
    assert limited["target_limit"] == 6
    fitting = StagingColumnType(
        "timestamp",
        precision=3,
        with_time_zone=True,
        temporal_kind="timestamp_with_time_zone",
    )
    assert fitting.target_conflict() is None
    value = datetime(2020, 1, 2, 3, 4, 5, 123400, tzinfo=timezone.utc)
    digits = fitting.value_conflict(value)
    assert digits is not None
    assert digits["target_limit"] == 3
    assert fitting.value_conflict(
        datetime(2020, 1, 2, 3, 4, 5, 123000, tzinfo=timezone.utc)
    ) is None
