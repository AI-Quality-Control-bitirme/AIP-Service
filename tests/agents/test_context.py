"""AgentContext (SCRUM-84): the narrow view of a precheck result that specialist agents see."""

import json

import pytest
from pydantic import ValidationError

from app.agents.context import AgentContext
from app.agents.precheck import CompanyData, Lookup, PrecheckResult
from app.agents.prompts import format_context


def test_model_has_exactly_five_fields():
    assert set(AgentContext.model_fields) == {"call_type", "products", "stay", "company_data", "extra_lookups"}


def test_from_precheck_copies_the_five_fields(context):
    result = PrecheckResult.model_construct(
        call_type=context.call_type, products=context.products, stay=context.stay,
        company_data=context.company_data, extra_lookups=context.extra_lookups,
        raw_text="SECRET RAW", flags=("x",), tool_calls=(),
    )

    built = AgentContext.from_precheck(result)

    assert built == context
    assert "SECRET RAW" not in built.model_dump_json()


def test_context_is_frozen(context):
    with pytest.raises(ValidationError):
        context.call_type = "enquiry"


def context_json(context) -> dict:
    header, body = format_context(context).split("\n", 1)
    assert header == "## Company data"
    return json.loads(body)


def test_format_context_has_section_and_utf8(context):
    text = format_context(context)
    assert text.startswith("## Company data\n")
    assert "Deniz Manzaralı Deluxe" in text and "\\u" not in text
    assert '"2026-11-14"' in text


def test_failed_or_skipped_lookup_has_no_data(context):
    failed = Lookup(tool="get_availability", args={"product_id": "DLX-NRF"}, status="failed",
                    data={"leak": 1}, error="not_found", audit_id="a")
    data = context_json(context.model_copy(update={"company_data": context.company_data.model_copy(
        update={"availability": (*context.company_data.availability, failed)})}))
    skipped, failed_out = data["company_data"]["availability"]
    assert skipped["status"] == "skipped" and "data" not in skipped
    assert failed_out["status"] == "failed" and "data" not in failed_out
    assert data["company_data"]["products"][0]["data"]["weekend_price_per_night"] == 3230
    assert "audit_id" not in json.dumps(data) and "not_found" not in json.dumps(data)


def test_no_product_and_null_procedure_render(context):
    empty = context.model_copy(update={
        "call_type": None, "products": (),
        "company_data": CompanyData(products=(), availability=(), procedure=None)})
    data = context_json(empty)
    assert data["company_data"] == {"products": [], "availability": [], "procedure": None}
    assert data["call_type"] is None and data["products"] == []


def test_extra_lookups_kept_apart(context):
    extra = Lookup(tool="get_availability", args={"product_id": "DLX-NRF", "arrival_date": "2026-11-21",
                   "departure_date": "2026-11-23"}, status="ok", data={"total_price_one_room": 1},
                   error=None, audit_id="a")
    data = context_json(context.model_copy(update={"extra_lookups": (extra,)}))
    assert data["extra_lookups"][0]["args"]["arrival_date"] == "2026-11-21"
    assert all(entry["args"].get("arrival_date") != "2026-11-21" for entry in data["company_data"]["availability"])
