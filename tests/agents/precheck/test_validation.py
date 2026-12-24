import json
from datetime import date

import pytest

from app.agents.errors import PrecheckOutputError
from app.agents.precheck.schema import CustomerError, precheck_output_schema
from app.agents.precheck.validation import validate_extraction

SEGMENTS = {"S1", "S2", "S3"}
PRODUCTS = {"RM-DLX-SEA", "RT-BB"}


def _output(**override):
    data = {
        "call_type": "booking",
        "call_type_evidence_segment_ids": ["S1"],
        "products": [
            {"mention": "deniz manzarali oda", "product_id": "RM-DLX-SEA",
             "evidence_segment_ids": ["S2", "S3"]}
        ],
        "stay": {"arrival_date": "2026-11-14", "departure_date": "2026-11-17"},
        "flags": [],
    }
    data.update(override)
    return json.dumps(data)


def _validate(text):
    return validate_extraction(text, segment_ids=SEGMENTS, product_ids=PRODUCTS)


def test_valid_passes_unchanged():
    result = _validate(_output())
    assert result.call_type == "booking"
    assert result.call_type_evidence_segment_ids == ("S1",)
    assert result.products[0].product_id == "RM-DLX-SEA"
    assert result.products[0].evidence_segment_ids == ("S2", "S3")
    assert result.stay.arrival_date == date(2026, 11, 14)
    assert result.stay.departure_date == date(2026, 11, 17)
    assert result.flags == ()


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps({"call_type": "booking", "stay": {}}),
        _output(products={"a": 1}),
        _output(products=["x"]),
        _output(stay="2026-11-14"),
    ],
)
def test_structural_failure_rejected(text):
    with pytest.raises(PrecheckOutputError):
        _validate(text)


def test_unknown_extra_keys_ignored():
    data = json.loads(_output())
    data["surprise"] = 1
    assert _validate(json.dumps(data)).flags == ()


def test_unknown_call_type_flagged():
    result = _validate(_output(call_type="refund"))
    assert result.call_type is None
    assert result.flags == ("call_type: unknown value",)


def test_null_call_type_flagged():
    result = _validate(_output(call_type=None, call_type_evidence_segment_ids=[]))
    assert result.call_type is None
    assert len(result.flags) == 1


def test_unknown_product_id_nulled_and_flagged():
    products = [{"mention": "m", "product_id": "XXX", "evidence_segment_ids": ["S2"]}]
    result = _validate(_output(products=products))
    assert result.products[0].product_id is None
    assert result.flags == ("products[0].product_id: unknown id",)


def test_unknown_evidence_dropped_and_flagged():
    products = [{"mention": "m", "product_id": "RT-BB", "evidence_segment_ids": ["S2", "S99"]}]
    result = _validate(_output(products=products))
    assert result.products[0].evidence_segment_ids == ("S2",)
    assert result.flags == ("products[0].evidence_segment_ids: unknown id",)


def test_product_without_valid_evidence_removed():
    products = [
        {"mention": "gizli oda", "product_id": "RT-BB", "evidence_segment_ids": ["S99"]},
        {"mention": "ok", "product_id": "RM-DLX-SEA", "evidence_segment_ids": ["S1"]},
    ]
    result = _validate(_output(products=products))
    assert [p.mention for p in result.products] == ["ok"]
    assert "products[0]: no valid evidence, removed (mention: gizli oda)" in result.flags


def test_call_type_without_valid_evidence_flagged():
    result = _validate(_output(call_type_evidence_segment_ids=["S99"]))
    assert result.call_type == "booking"
    assert result.call_type_evidence_segment_ids == ()
    assert "call_type: no valid evidence" in result.flags


@pytest.mark.parametrize(
    "stay",
    [
        {"arrival_date": "14.11.2026", "departure_date": "2026-11-17"},
        {"arrival_date": "2026-02-30", "departure_date": "2026-03-02"},
        {"arrival_date": "2026-11-17", "departure_date": "2026-11-17"},
        {"arrival_date": "2026-11-17", "departure_date": "2026-11-14"},
    ],
)
def test_bad_dates_nulled_and_flagged(stay):
    result = _validate(_output(stay=stay))
    assert result.stay.arrival_date is None
    assert result.stay.departure_date is None
    assert len(result.flags) == 1
    assert result.flags[0].startswith("stay")


def test_missing_departure_uses_the_next_day():
    result = _validate(_output(stay={"arrival_date": "2026-11-14", "departure_date": None}))
    assert result.stay.arrival_date == date(2026, 11, 14)
    assert result.stay.departure_date == date(2026, 11, 15)
    assert result.flags == ("stay: departure missing, next day used",)


def test_missing_arrival_uses_the_previous_day():
    result = _validate(_output(stay={"arrival_date": None, "departure_date": "2026-11-17"}))
    assert result.stay.arrival_date == date(2026, 11, 16)
    assert result.stay.departure_date == date(2026, 11, 17)
    assert result.flags == ("stay: arrival missing, previous day used",)


def test_both_dates_null_no_flag():
    result = _validate(_output(stay={"arrival_date": None, "departure_date": None}))
    assert result.flags == ()


def test_error_message_names_no_content():
    with pytest.raises(PrecheckOutputError) as exc:
        _validate(_output(products=[{"mention": "SECRET-TEXT"}, 1]))
    assert "SECRET-TEXT" not in str(exc.value)


def test_schema_is_flat_and_closed():
    schema = precheck_output_schema(sorted(PRODUCTS))
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text
    assert "additionalProperties\": true" not in text

    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                check(v)
        elif isinstance(node, list):
            for v in node:
                check(v)

    check(schema)
    props = schema["properties"]
    item = props["products"]["items"]["properties"]
    assert {"type": "string", "enum": sorted(PRODUCTS)} in item["product_id"]["anyOf"]
    assert {"type": "null"} in props["call_type"]["anyOf"]
    assert {"type": "string"} in props["stay"]["properties"]["arrival_date"]["anyOf"]


@pytest.mark.parametrize("bad", [["a"], {"a": 1}, 5])
def test_non_string_product_id_flagged(bad):
    products = [{"mention": "m", "product_id": bad, "evidence_segment_ids": ["S2"]}]
    result = _validate(_output(products=products))
    assert result.products[0].product_id is None
    assert result.flags == ("products[0].product_id: unknown id",)


@pytest.mark.parametrize("bad", [["S1"], {"a": 1}, 7])
def test_non_string_evidence_id_flagged(bad):
    result = _validate(_output(call_type_evidence_segment_ids=["S1", bad]))
    assert result.call_type_evidence_segment_ids == ("S1",)
    assert result.flags == ("call_type_evidence_segment_ids: unknown id",)


@pytest.mark.parametrize("bad", [["booking"], {"a": 1}, 3, True])
def test_non_string_call_type_rejected(bad):
    with pytest.raises(PrecheckOutputError, match="call_type must be a string or null"):
        _validate(_output(call_type=bad))


@pytest.mark.parametrize("field", ["product_id", "evidence"])
def test_unknown_values_never_echoed_in_flags(field):
    text = "Ayse Yilmaz 0532 123 45 67"
    item = {"mention": "m", "product_id": "RT-BB", "evidence_segment_ids": ["S2"]}
    if field == "product_id":
        item["product_id"] = text
    else:
        item["evidence_segment_ids"] = ["S2", text]
    result = _validate(_output(products=[item]))
    assert result.flags
    assert not any(text in flag for flag in result.flags)


def test_non_string_mention_flagged():
    products = [{"mention": ["x"], "product_id": "RM-DLX-SEA", "evidence_segment_ids": ["S2"]}]
    result = _validate(_output(products=products))
    assert result.flags == ("products[0].mention: must be a string",)


def _without(key):
    data = json.loads(_output())
    del data[key]
    return json.dumps(data)


@pytest.mark.parametrize("key", ["call_type", "call_type_evidence_segment_ids", "products", "stay"])
def test_missing_top_level_key_rejected(key):
    with pytest.raises(PrecheckOutputError, match=key):
        _validate(_without(key))


def test_evidence_not_a_list_rejected():
    with pytest.raises(PrecheckOutputError, match="call_type_evidence_segment_ids"):
        _validate(_output(call_type_evidence_segment_ids="S1"))


@pytest.mark.parametrize("missing", ["arrival_date", "departure_date"])
def test_stay_missing_a_key_rejected(missing):
    stay = {"arrival_date": "2026-11-14", "departure_date": "2026-11-17"}
    del stay[missing]
    with pytest.raises(PrecheckOutputError, match=missing):
        _validate(_output(stay=stay))


def test_null_product_id_is_flagged_and_product_kept():
    result = _validate(
        _output(products=[{"mention": "oda", "product_id": None, "evidence_segment_ids": ["S2"]}])
    )
    assert result.products[0].product_id is None
    assert "products[0].product_id: not matched" in result.flags


ERROR = {"description": "Müşteri önce yanlış giriş tarihi verdi.", "evidence_segment_ids": ["S1"]}


def test_customer_errors_are_explained_with_evidence():
    result = _validate(_output(customer_errors=[ERROR]))
    assert result.customer_errors == (CustomerError(description=ERROR["description"], evidence_segment_ids=("S1",)),)
    assert result.flags == ()


@pytest.mark.parametrize(
    ("bad", "flag"),
    [
        ({**ERROR, "evidence_segment_ids": ["S9"]}, "customer_errors[0]: no valid evidence, removed"),
        ({**ERROR, "description": " "}, "customer_errors[0]: no description, removed"),
        ("Ayse", "customer_errors[0]: must be an object, removed"),
    ],
)
def test_a_customer_error_without_a_description_or_evidence_is_dropped(bad, flag):
    result = _validate(_output(customer_errors=[bad]))
    assert result.customer_errors == ()
    assert flag in result.flags
    assert "Ayse" not in " ".join(result.flags)


def test_customer_errors_of_the_wrong_type_do_not_reject_the_answer():
    result = _validate(_output(customer_errors="none"))
    assert result.customer_errors == () and result.flags == ("customer_errors: must be a list",)


def test_missing_transcript_corrections_are_empty():
    assert _validate(_output()).transcript_corrections == ()


def test_a_spelling_correction_of_a_known_segment_is_kept():
    result = validate_extraction(
        _output(transcript_corrections=[{"segment_id": "S1", "text": "Adempira, Nisan burada."}]),
        segment_ids=SEGMENTS,
        product_ids=PRODUCTS,
        segment_texts={"S1": "Adem Pira, Nisan burada.", "S2": "x", "S3": "y"},
    )
    assert result.transcript_corrections[0].text == "Adempira, Nisan burada."
    assert result.transcript_corrections[0].original == "Adem Pira, Nisan burada."


def test_a_rewrite_that_changes_the_segment_too_much_is_dropped():
    result = validate_extraction(
        _output(transcript_corrections=[{"segment_id": "S1", "text": "Bu tamamen başka bir cümle ve fiyat 9999 lira."}]),
        segment_ids=SEGMENTS,
        product_ids=PRODUCTS,
        segment_texts={"S1": "Alo.", "S2": "x", "S3": "y"},
    )
    assert result.transcript_corrections == ()
    assert "transcript_corrections[0]: rewrite too large, removed" in result.flags


def test_ivr_excluded_from_evidence_and_unknown_ids_ignored():
    result = _validate(_output(ivr_segment_ids=["S1", "S2", "S2", "X"]))
    assert result.ivr_segment_ids == ("S1", "S2")
    assert not result.call_type_evidence_segment_ids
    assert result.products[0].evidence_segment_ids == ("S3",)
    assert _validate(_output()).ivr_segment_ids == ()
