"""Attribute Type is one object: clean, physical column, operators, codec, changes."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from psycopg.types.json import Jsonb

from backend.core.time import NaiveDateTimeError
from backend.entity.attribute_type import resolve
from backend.entity.data.head import HeadTarget
from backend.entity.data.values import encode_inbound, encode_inbound_map
from backend.entity.errors import EntityAttributeInvalid, EntityRowInvalid
from backend.entity.records import (
    AttributeRecord,
    BusinessEntityRecord,
    EntityVersionRecord,
)


def _attr(attribute_type: str, **kwargs) -> AttributeRecord:
    return AttributeRecord(name="col", type=attribute_type, **kwargs)


def test_resolve_rejects_unknown_and_blank_types() -> None:
    with pytest.raises(EntityAttributeInvalid, match="is required"):
        resolve("")
    with pytest.raises(EntityAttributeInvalid, match="is required"):
        resolve(None)
    with pytest.raises(EntityAttributeInvalid, match="not in the closed set"):
        resolve("many2one")


def test_clean_enforces_config_for_each_type() -> None:
    string = resolve("string")
    cleaned = string.clean(_attr("string", max_length=32))
    assert cleaned.max_length == 32
    assert cleaned.precision is None
    with pytest.raises(EntityAttributeInvalid, match="requires max_length"):
        string.clean(_attr("string"))
    with pytest.raises(EntityAttributeInvalid, match="65535"):
        string.clean(_attr("string", max_length=65536))
    with pytest.raises(EntityAttributeInvalid, match="must be an integer"):
        string.clean(_attr("string", max_length=True))
    with pytest.raises(EntityAttributeInvalid, match="rejects config"):
        resolve("text").clean(_attr("text", max_length=8))

    decimal = resolve("decimal")
    amount = decimal.clean(_attr("decimal", precision=10, scale=2))
    assert (amount.precision, amount.scale) == (10, 2)
    with pytest.raises(EntityAttributeInvalid, match="precision and scale"):
        decimal.clean(_attr("decimal", precision=10))
    with pytest.raises(EntityAttributeInvalid, match="between 0 and precision"):
        decimal.clean(_attr("decimal", precision=10, scale=12))

    listed = resolve("dictionary").clean(_attr("dictionary", dictionary_id=" cl "))
    assert listed.dictionary_id == "cl"
    with pytest.raises(EntityAttributeInvalid, match="requires dictionary_id"):
        resolve("dictionary").clean(_attr("dictionary"))

    ref = resolve("reference").clean(_attr("reference", target_entity_id=" ent "))
    assert ref.target_entity_id == "ent"
    with pytest.raises(EntityAttributeInvalid, match="requires target_entity_id"):
        resolve("reference").clean(_attr("reference", target_entity_id=""))


def test_stored_fields_ignore_unknown_keys_and_reject_bad_types() -> None:
    ignored = resolve("dictionary").stored_fields({"entries": "ACTIVE"})
    assert ignored == {}
    kept = resolve("dictionary").stored_fields(
        {"dictionary_id": "cl_status", "entries": [{"code": "ACTIVE"}]}
    )
    assert kept == {"dictionary_id": "cl_status"}
    with pytest.raises(TypeError, match="dictionary_id"):
        resolve("dictionary").stored_fields({"dictionary_id": 1})
    with pytest.raises(TypeError, match="integer"):
        resolve("decimal").stored_fields({"precision": True, "scale": 2})


def test_parse_config_uses_http_sentences() -> None:
    with pytest.raises(EntityAttributeInvalid, match="max_length must be an integer"):
        resolve("string").parse_config("sku", {"max_length": True})
    parsed = resolve("reference").parse_config("supplier", {"target_entity_id": " ent "})
    assert parsed == {"target_entity_id": "ent"}
    assert resolve("reference").parse_config("supplier", {"target_entity_id": None}) == {
        "target_entity_id": None
    }


def test_physical_sql_and_dictionary_check_predicate() -> None:
    assert resolve("string").physical_sql(_attr("string", max_length=32)) == "VARCHAR(32)"
    assert (
        resolve("decimal").physical_sql(_attr("decimal", precision=10, scale=2))
        == "NUMERIC(10,2)"
    )
    fixed = {
        "text": "TEXT",
        "integer": "BIGINT",
        "number": "DOUBLE PRECISION",
        "boolean": "BOOLEAN",
        "date": "DATE",
        "timestamp": "TIMESTAMPTZ",
        "time": "TIME",
        "json": "JSONB",
        "dictionary": "VARCHAR(64)",
    }
    for name, sql in fixed.items():
        assert resolve(name).physical_sql(_attr(name)) == sql
        assert resolve(name).physical_template == sql
    assert resolve("reference").physical_template == "VARCHAR | BIGINT"
    assert resolve("reference").physical_bare == "VARCHAR | BIGINT"
    predicate = resolve("dictionary").check_predicate(
        _attr("dictionary", codes=("a", "o'b")),
        column='"status"',
    )
    assert predicate == "\"status\" IS NULL OR \"status\" IN ('a', 'o''b')"
    assert resolve("string").check_predicate(_attr("string"), column='"col"') is None
    with pytest.raises(ValueError, match="no codes"):
        resolve("dictionary").check_predicate(_attr("dictionary"), column='"status"')


def test_operators_and_upsert_key_come_from_the_type() -> None:
    compared = (
        "eq",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "between",
        "in",
        "not_in",
        "is_null",
        "is_not_null",
    )
    assert resolve("integer").operators == compared
    assert resolve("integer").rule_operators == (
        "eq", "ne", "in", "gt", "gte", "lt", "lte", "is_null"
    )
    assert resolve("reference").operators == resolve("integer").operators
    assert resolve("string").operators == (
        "eq",
        "ne",
        "ieq",
        "gt",
        "gte",
        "lt",
        "lte",
        "between",
        "in",
        "not_in",
        "contains",
        "not_contains",
        "starts_with",
        "ends_with",
        "is_null",
        "is_not_null",
    )
    assert resolve("string").rule_operators == ("eq", "ne", "in", "contains", "is_null")
    assert resolve("dictionary").operators == (
        "eq", "ne", "in", "not_in", "is_null", "is_not_null"
    )
    assert resolve("boolean").operators == ("eq", "ne", "is_null", "is_not_null")
    assert resolve("json").sortable is False
    assert resolve("string").sortable is True
    assert resolve("boolean").allows_upsert_key is True
    assert resolve("number").allows_upsert_key is False
    assert resolve("json").allows_upsert_key is False
    assert resolve("reference").reads == frozenset({"target"})
    assert "dictionary" in resolve("dictionary").reads


def test_encode_and_decode_follow_the_row_rules() -> None:
    sku = _attr("string", max_length=3)
    assert resolve("string").encode(sku, "ab") == "ab"
    with pytest.raises(EntityRowInvalid, match="exceeds max_length"):
        resolve("string").encode(sku, "abcd")
    assert resolve("integer").encode(_attr("integer"), 4) == 4
    assert resolve("reference").encode(_attr("reference"), 4) == 4
    with pytest.raises(EntityRowInvalid, match="BIGINT"):
        resolve("integer").encode(_attr("integer"), 2**63)
    amount = resolve("decimal").encode(_attr("decimal", precision=10, scale=2), "1.2")
    assert amount == Decimal("1.20")
    wrapped = resolve("json").encode(_attr("json"), {"a": 1})
    assert isinstance(wrapped, Jsonb)
    assert wrapped.obj == {"a": 1}
    listed = _attr("dictionary")
    assert resolve("dictionary").encode(listed, "open", codes=frozenset({"open"})) == "open"
    with pytest.raises(EntityRowInvalid, match="not writable"):
        resolve("dictionary").encode(listed, "shut", codes=frozenset({"open"}))
    with pytest.raises(EntityRowInvalid, match="head snapshot"):
        resolve("dictionary").encode(
            listed, "shut", codes=frozenset({"open"}), as_filter=True
        )

    assert resolve("decimal").decode(_attr("decimal"), Decimal("1.20")) == "1.20"
    assert resolve("number").decode(_attr("number"), float("nan")) is None
    assert resolve("date").decode(_attr("date"), date(2026, 10, 2)) == "2026-10-02"
    stamped = datetime(2026, 10, 2, 3, 4, tzinfo=timezone.utc)
    assert resolve("timestamp").decode(_attr("timestamp"), stamped) == "2026-10-02T03:04:00Z"
    assert resolve("integer").decode(_attr("integer"), 7) == 7
    assert resolve("json").decode(_attr("json"), {"a": 1}) == {"a": 1}


def test_timestamp_decode_rejects_a_naive_datetime() -> None:
    naive = datetime(2020, 1, 2, 3, 4, 5)  # noqa: DTZ001
    with pytest.raises(NaiveDateTimeError):
        resolve("timestamp").decode(_attr("timestamp"), naive)


def test_timestamp_decode_keeps_a_non_datetime_as_text() -> None:
    assert resolve("timestamp").decode(_attr("timestamp"), 5) == "5"


def _timestamp_target(*attributes: AttributeRecord) -> HeadTarget:
    now = datetime(2020, 1, 2, tzinfo=timezone.utc)
    entity = BusinessEntityRecord(
        id="ent_moment",
        table_name="moments",
        name="Moments",
        description="",
        deprecated_at=None,
        created_at=now,
        updated_at=now,
    )
    head = EntityVersionRecord(
        id="ver_moment",
        entity_id=entity.id,
        version=1,
        attributes=list(attributes),
        materialized_attributes=[],
        publish_status="published",
        latest_reconcile_job_id=None,
        created_at=now,
        updated_at=now,
    )
    return HeadTarget(
        entity=entity,
        head=head,
        attributes=attributes,
        physical_table="moments__v1",
        qualified_table='entity_data."moments__v1"',
        writable=True,
    )


def test_timestamp_blank_is_not_null_and_differs_from_a_missing_field() -> None:
    moment = AttributeRecord(name="moment", type="timestamp", required=True)
    code = AttributeRecord(name="code", type="string", max_length=8)
    target = _timestamp_target(code, moment)
    assert encode_inbound(moment, None, target) is None
    assert encode_inbound_map({"code": "A", "moment": None}, target, partial=True) == {
        "code": "A",
        "moment": None,
    }
    with pytest.raises(EntityRowInvalid, match="RFC 3339") as blank:
        encode_inbound_map({"code": "A", "moment": ""}, target, partial=False)
    with pytest.raises(EntityRowInvalid, match="offset") as bare:
        encode_inbound_map(
            {"code": "A", "moment": "2020-01-02T03:04:05"}, target, partial=False
        )
    with pytest.raises(EntityRowInvalid, match="is required") as missing:
        encode_inbound_map({"code": "A"}, target, partial=False)
    assert blank.value.message != bare.value.message
    assert blank.value.message != missing.value.message


def test_timestamp_accepts_lowercase_z_as_utc() -> None:
    parsed = resolve("timestamp").encode(_attr("timestamp"), "2020-01-02T03:04:05z")
    assert parsed == datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def test_timestamp_fractional_instant_decodes_to_whole_seconds() -> None:
    attr = _attr("timestamp")
    parsed = resolve("timestamp").encode(attr, "2020-01-02T03:04:05.9Z")
    assert parsed == datetime(2020, 1, 2, 3, 4, 5, 900_000, tzinfo=timezone.utc)
    assert resolve("timestamp").decode(attr, parsed) == "2020-01-02T03:04:05Z"


def test_config_changes_classify_width_decimal_codes_and_target() -> None:
    wider = resolve("string").config_changes(
        _attr("string", max_length=8), _attr("string", max_length=16)
    )
    assert wider[0].suffix == "config.max_length"
    assert wider[0].change_class == "non_breaking"
    narrower = resolve("string").config_changes(
        _attr("string", max_length=8), _attr("string", max_length=4)
    )
    assert narrower[0].change_class == "breaking"
    assert resolve("text").config_changes(_attr("text"), _attr("text")) == ()

    decimal = resolve("decimal").config_changes(
        _attr("decimal", precision=10, scale=2),
        _attr("decimal", precision=12, scale=2),
    )
    assert [item.suffix for item in decimal] == ["config.precision"]
    assert decimal[0].change_class == "breaking"

    codes = resolve("dictionary").config_changes(
        _attr("dictionary", dictionary_id="cl", codes=("a",)),
        _attr("dictionary", dictionary_id="cl", codes=("a", "b")),
    )
    assert codes[0].suffix == "config.dictionary"
    assert codes[0].change_class == "non_breaking"
    assert codes[0].new_value["added"] == ["b"]
    assert codes[0].new_value["removed"] == []
    same_codes = resolve("dictionary").config_changes(
        _attr("dictionary", dictionary_id="cl", codes=("a",)),
        _attr("dictionary", dictionary_id="other", codes=("a",)),
    )
    assert same_codes[0].change_class == "unchanged"

    target = resolve("reference").config_changes(
        _attr("reference", target_entity_id="a"),
        _attr("reference", target_entity_id="b"),
    )
    assert target[0].suffix == "config.target_entity_id"
    assert target[0].change_class == "breaking"


def test_exact_numeric_coercion_stays_off_unless_asked() -> None:
    integer = _attr("integer")
    number = _attr("number")
    encode_integer = resolve("integer").encode
    encode_number = resolve("number").encode
    for raw in ("2021", Decimal("2021"), 2021.0, "0.85"):
        with pytest.raises(EntityRowInvalid, match="must be an integer"):
            encode_integer(integer, raw)
    for raw in ("2021", Decimal("2021"), "0.85"):
        with pytest.raises(EntityRowInvalid, match="must be a number"):
            encode_number(number, raw)
    assert encode_number(number, 2021.0) == 2021.0

    accepted = {
        Decimal("2021"): 2021,
        Decimal("2021.00"): 2021,
        Decimal("2E+3"): 2000,
        "2021": 2021,
        "-42": -42,
        "9223372036854775807": 2**63 - 1,
    }
    for raw, expected in accepted.items():
        assert encode_integer(integer, raw, coerce_exact_numeric=True) == expected
    rejected = (
        "2021.5",
        Decimal("2021.5"),
        2021.0,
        True,
        " 2021 ",
        "2_021",
        "nope",
    )
    for raw in rejected:
        with pytest.raises(EntityRowInvalid, match="must be an integer"):
            encode_integer(integer, raw, coerce_exact_numeric=True)
    for raw in ("1e1000000", str(2**63)):
        with pytest.raises(EntityRowInvalid, match="out of BIGINT range"):
            encode_integer(integer, raw, coerce_exact_numeric=True)

    assert encode_number(number, "0.85", coerce_exact_numeric=True) == float(
        Decimal("0.85")
    )
    assert encode_number(number, Decimal("2021"), coerce_exact_numeric=True) == 2021.0
    with pytest.raises(EntityRowInvalid, match="must be finite"):
        encode_number(number, "1e1000000", coerce_exact_numeric=True)
    with pytest.raises(EntityRowInvalid, match="must be finite"):
        encode_number(number, 10**10000)


def test_reference_integer_uses_the_same_exact_numeric_rule() -> None:
    ref = AttributeRecord(
        name="parent",
        type="reference",
        target_entity_id="ent_parent",
        reference_key_type="integer",
    )
    target = _timestamp_target(ref)
    target.head.reference_snapshots = {"parent": {"attribute": "n", "type": "integer"}}
    assert encode_inbound(ref, Decimal("2021"), target, coerce_exact_numeric=True) == 2021
    assert encode_inbound(ref, "2021", target, coerce_exact_numeric=True) == 2021
    with pytest.raises(EntityRowInvalid, match="must be an integer"):
        encode_inbound(ref, Decimal("2021"), target)
    with pytest.raises(EntityRowInvalid, match="must be an integer"):
        encode_inbound(ref, "2021.5", target, coerce_exact_numeric=True)


def test_decimal_keeps_exact_scale_and_rejects_extra_digits() -> None:
    encode = resolve("decimal").encode
    decode = resolve("decimal").decode
    wide_text = "1234567890123456789012345678.1234567890"
    wide = _attr("decimal", precision=38, scale=10)
    wide_value = encode(wide, wide_text)
    assert format(wide_value, "f") == wide_text
    assert wide_value.as_tuple().exponent == -10
    assert decode(wide, wide_value) == wide_text

    full_text = f"{'9' * 500}.{'9' * 500}"
    full = _attr("decimal", precision=1000, scale=500)
    full_value = encode(full, full_text)
    assert format(full_value, "f") == full_text
    assert full_value.as_tuple().exponent == -500
    assert decode(full, full_value) == full_text

    whole = _attr("decimal", precision=18, scale=0)
    assert format(encode(whole, Decimal("2021.00")), "f") == "2021"
    assert encode(whole, "2021.0000").as_tuple().exponent == 0
    assert format(encode(whole, "2E+3"), "f") == "2000"
    cents = _attr("decimal", precision=10, scale=2)
    padded = encode(cents, "1.200")
    assert format(padded, "f") == "1.20"
    assert padded.as_tuple().exponent == -2
    zero = Decimal("0.00").as_tuple()
    assert encode(cents, "-0.000").as_tuple() == zero
    assert encode(cents, "0E+1000").as_tuple() == zero

    rejected = (
        (wide, "0.12345678901"),
        (whole, "2021.5"),
        (_attr("decimal", precision=4, scale=2), "100"),
        (_attr("decimal", precision=4, scale=2), "1234"),
        (_attr("decimal", precision=2, scale=0), "1E+2"),
        (_attr("decimal", precision=4, scale=4), "1"),
        (_attr("decimal", precision=4, scale=4), "1.0000"),
        (cents, "1e10000000"),
        (cents, "1e-10000000"),
        (cents, 10**5000),
    )
    for attr, raw in rejected:
        with pytest.raises(EntityRowInvalid, match="exceeds precision/scale"):
            encode(attr, raw)
    for raw in (" 1.2 ", "1_000.5", "nope", True):
        with pytest.raises(EntityRowInvalid, match="must be a decimal"):
            encode(cents, raw)
    for raw in (Decimal("NaN"), Decimal("Infinity"), float("nan"), float("inf")):
        with pytest.raises(EntityRowInvalid, match="must be finite"):
            encode(cents, raw)
