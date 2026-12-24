"""When a draft has no score, why it needs a review, and how much of it was assessed (SoW UC06, UC08)."""

import json

import pytest

from tests.evaluation.test_run import ALL_AGENTS, COM, PK, answer, five_agents, precheck_answer, run
from tests.support import company_settings, sample_ota_api

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


FIVES = {key: answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items()}


async def test_a_call_without_a_type_gets_no_score_and_no_specialist():
    result, provider = await run(five_agents(), precheck_answer(None))

    assert (result["call_type"], result["detected_call_type"]) == (None, None)
    assert (result["overall_score"], result["coverage"], result["agents"]) == (None, None, [])
    assert result["review_required"] is True
    assert result["review_reasons"] == [{"code": "call_type_not_identified"}]
    assert result["failed_agents"] == []
    assert len(provider.requests) == 1  # only the precheck
    assert [trace["agent"] for trace in result["agent_traces"]] == ["precheck"]


async def test_the_type_a_person_selected_is_evaluated_and_kept_apart_from_the_answer_of_the_ai():
    answers = [text for key, text in FIVES.items() if key != "sales"]

    result, _ = await run(
        five_agents(sales={"call_types": ["booking"]}), precheck_answer(None), *answers, call_type="cancellation"
    )

    assert (result["call_type"], result["detected_call_type"]) == ("cancellation", None)
    assert "sales" not in [agent["agent"] for agent in result["agents"]]
    assert result["overall_score"] == 100.0
    assert (result["review_required"], result["review_reasons"]) == (False, [])
    [procedure] = [item for item in result["tool_calls"] if item["tool"] == "get_procedure"]
    assert procedure["args"] == {"call_type": "cancellation"}


async def test_the_selected_type_is_used_even_when_the_ai_now_finds_another_one():
    result, _ = await run(five_agents(), precheck_answer("enquiry"), *FIVES.values(), call_type="booking")
    assert (result["call_type"], result["detected_call_type"]) == ("booking", "enquiry")


async def test_a_type_the_ai_found_is_also_reported_as_found():
    result, _ = await run(five_agents(), precheck_answer("booking"), *FIVES.values())
    assert (result["call_type"], result["detected_call_type"]) == ("booking", "booking")
    assert (result["coverage"], result["review_reasons"], result["review_required"]) == (100.0, [], False)


async def test_an_agent_without_a_result_is_one_reason_and_its_criteria_are_not_repeated():
    data = five_agents(sales={"criteria": [
        {**company_settings()["agents"][0]["criteria"][0], "criterion_id": "SAL1", "mandatory": True}
    ]})
    answers = [text for key, text in FIVES.items() if key != "sales"]

    result, _ = await run(data, precheck_answer(), *answers, fail={"sales": "not json"})

    assert result["review_reasons"] == [{"code": "agent_without_result", "agent": "sales"}]
    assert result["coverage"] == 80.0


async def test_a_final_check_without_a_result_is_a_reason():
    result, _ = await run(five_agents(), precheck_answer(), *FIVES.values(), final="not json")
    assert result["review_reasons"] == [{"code": "agent_without_result", "agent": "final_check"}]


async def test_a_mandatory_criterion_without_a_score_is_a_reason():
    name = company_settings()["agents"][0]["criteria"][0]["name"]

    result, _ = await run(company_settings(), precheck_answer(), answer("communication", COM1=None, COM2=5, COM3=5), PK)

    assert result["review_reasons"] == [{
        "code": "mandatory_not_assessed", "agent": "communication", "criterion_id": "COM1", "criterion_name": name,
    }]
    assert result["coverage"] == 80.0


async def test_an_invalid_result_is_named_once_even_for_a_mandatory_criterion():
    result, _ = await run(company_settings(), precheck_answer(), answer("communication", COM1=5, COM2=9, COM3=5), PK)

    [reason] = result["review_reasons"]
    assert (reason["code"], reason["agent"], reason["criterion_id"]) == ("invalid_result", "communication", "COM2")


async def test_an_optional_criterion_without_a_score_only_lowers_the_coverage():
    data = company_settings()
    data["agents"][1]["criteria"][1]["weight"] = 5  # PK2: 5 of 9

    result, _ = await run(data, precheck_answer(), COM, answer("product_knowledge", PK1=5, PK2=None))

    assert result["coverage"] == 44.44
    assert (result["review_required"], result["review_reasons"]) == (False, [])


def without_product_data(path, headers):
    """The list of the products answers, but no single product, availability or hotel does."""
    return sample_ota_api(path, headers) if path == "/v1/products" else (404, {})


async def test_company_data_that_could_not_be_read_is_a_reason():
    """Without it the call would look normal: PK1 and PK2 are empty, but not mandatory."""
    result, _ = await run(company_settings(), precheck_answer(), COM, api=without_product_data)

    assert result["overall_score"] == 100.0
    # No agent of this company uses the hotel, so its failed lookup changes nothing.
    assert result["review_reasons"] == [{"code": "company_data_missing", "tools": ["get_product", "get_availability"]}]
    assert result["review_required"] is True


async def test_a_call_without_a_product_of_the_catalog_has_no_company_data():
    no_product = json.dumps({**json.loads(precheck_answer()), "products": []})

    result, _ = await run(company_settings(), no_product, COM)

    assert result["review_reasons"] == [{"code": "company_data_missing", "tools": ["get_product"]}]


async def test_a_tool_without_an_address_does_not_flag_every_call():
    result, _ = await run(company_settings(), precheck_answer(), COM, PK, tools=("get_product",))
    assert (result["review_required"], result["review_reasons"]) == (False, [])
