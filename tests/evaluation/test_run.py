"""One evaluation from settings to the draft, with a fake LLM and a company API that serves the sample catalog."""

import asyncio
import json
import threading

import pytest

from app.agents import Transcript
from app.companies import CompanyConfigError, build_profile
from app.config import Settings
from app.evaluation import evaluate_call
from app.llm import LLMClient
from app.llm.errors import LLMPermanentError
from app.llm.providers.fake import FakeProvider
from tests.support import company_settings, http_server, sample_ota_api, tool_endpoints, with_agent

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


TRANSCRIPT = Transcript.model_validate({"call_id": "C1", "segments": [
    {"segment_id": "S1", "speaker": "representative", "start": 0, "end": 1, "text": "Deluxe oda 3800 lira."},
    {"segment_id": "S2", "speaker": "customer", "start": 1, "end": 2, "text": "Tamam."},
]})

FINAL = json.dumps({"agent": "final_check", "agents": []})


def precheck_answer(call_type="booking", **more):
    return json.dumps({
        "call_type": call_type,
        "call_type_evidence_segment_ids": ["S1"] if call_type else [],
        "products": [{"mention": "Deluxe", "product_id": "DLX-FLEX", "evidence_segment_ids": ["S1"]}],
        "stay": {"arrival_date": "2026-11-13", "departure_date": "2026-11-14"},
        **more,
    })


def answer(agent, **scores):
    return json.dumps({"agent": agent, "criteria": [
        {"criterion_id": key, "score": value, "reason": "Neden", "evidence_segment_ids": ["S1"]}
        for key, value in scores.items()
    ]})


def agent_answers(*items, final=FINAL):
    by_agent = {"final_check": final}
    for item in items:
        if isinstance(item, str):
            try:
                parsed = json.loads(item)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("agent"), str):
                by_agent[parsed["agent"]] = item
                continue
        raise AssertionError("specialist answers must be JSON with an agent name")
    return by_agent


def request_for(provider, agent):
    for request in provider.requests:
        enum = (request.json_schema or {}).get("properties", {}).get("agent", {}).get("enum")
        if enum == [agent]:
            return request
    raise AssertionError(f"no request for {agent}")


async def run(
    data, precheck, *answers, tools=("get_product", "get_availability", "get_hotel", "get_procedure"),
    api=sample_ota_api, fail=None, final=FINAL, delay_s=0.0, call_type=None, **settings,
):
    """`tools`: the ones the company gave an address for."""
    by_agent = agent_answers(*answers, final=final)
    if fail:
        by_agent.update(fail)
    provider = FakeProvider([precheck], by_agent=by_agent, delay_s=delay_s)
    with http_server(api) as (url, _):
        endpoints = {key: value for key, value in tool_endpoints(url).items() if key in tools}
        result = await evaluate_call(
            call_id="C1",
            profile=build_profile({**data, "tool_endpoints": endpoints}),
            transcript=TRANSCRIPT,
            llm=LLMClient(provider, timeout_s=5),
            correlation_id="corr-1",
            call_type=call_type,
            settings=Settings(
                _env_file=None, precheck_max_tool_rounds=0,
                tool_private_hosts=f"other:1, {url.removeprefix('http://')}", **settings,
            ),
        )
    return result, provider


COM = answer("communication", COM1=5, COM2=5, COM3=5)
PK = answer("product_knowledge", PK1=0, PK2=5)


async def test_precheck_spelling_fixes_reach_the_specialist_and_the_draft():
    transcript = Transcript.model_validate({"call_id": "C1", "segments": [
        {"segment_id": "S1", "speaker": "representative", "start": 0, "end": 1, "text": "Ege Mavi Otell, Nisan burada."},
        {"segment_id": "S2", "speaker": "customer", "start": 1, "end": 2, "text": "Tamam."},
    ]})
    provider = FakeProvider(
        [precheck_answer(transcript_corrections=[{"segment_id": "S1", "text": "Ege Mavi Otel, Nisan burada."}])],
        by_agent=agent_answers(COM, PK),
    )
    with http_server(sample_ota_api) as (url, _):
        result = await evaluate_call(
            call_id="C1",
            profile=build_profile({**company_settings(), "tool_endpoints": tool_endpoints(url)}),
            transcript=transcript,
            llm=LLMClient(provider, timeout_s=5),
            settings=Settings(
                _env_file=None, precheck_max_tool_rounds=0,
                tool_private_hosts=f"other:1, {url.removeprefix('http://')}",
            ),
        )
    assert result["transcript_corrections"][0]["text"] == "Ege Mavi Otel, Nisan burada."
    assert "Ege Mavi Otel, Nisan burada." in request_for(provider, "communication").prompt
    greeting = next(c for a in result["agents"] if a["agent"] == "communication" for c in a["criteria"] if c["criterion_id"] == "COM1")
    politeness = next(c for a in result["agents"] if a["agent"] == "communication" for c in a["criteria"] if c["criterion_id"] == "COM2")
    assert {item["tool"] for item in greeting["tools_used"]} >= {"get_product"}
    assert politeness["tools_used"] == []


async def test_weights_reach_the_score_and_every_criterion():
    data = company_settings()
    data["agents"][1]["criteria"][0]["weight"] = 4

    result, _ = await run(data, precheck_answer(), COM, PK)

    assert result["overall_score"] == 50.0
    assert result["config_version"] == "draft-0.3"
    assert result["tool_calls"]
    assert {item["tool"] for item in result["tool_calls"]} >= {"get_product", "get_availability"}
    assert all(item["audit_id"] and "args" in item for item in result["tool_calls"])
    traces = {item["agent"]: item for item in result["agent_traces"]}
    assert traces["precheck"]["system_prompt"]
    assert traces["precheck"]["user_prompt"]
    assert traces["precheck"]["response"]
    assert traces["precheck"]["tool_calls"]
    assert traces["communication"]["system_prompt"]
    assert traces["communication"]["response"]
    assert traces["product_knowledge"]["user_prompt"]
    assert traces["final_check"]["system_prompt"]
    assert {c["criterion_id"]: c["weight"] for a in result["agents"] for c in a["criteria"]} == {
        "COM1": 1.0, "COM2": 1.0, "COM3": 1.0, "PK1": 4.0, "PK2": 1.0,
    }


async def test_an_agent_the_company_did_not_activate_does_not_run():
    data = company_settings()
    data["agents"] = data["agents"][:1]

    result, provider = await run(data, precheck_answer(), COM)

    assert [agent["agent"] for agent in result["agents"]] == ["communication"]
    assert len(provider.requests) == 3


async def test_no_agent_for_the_call_type_is_an_error_without_a_fallback():
    data = company_settings(agents=[{**a, "call_types": ["booking"]} for a in company_settings()["agents"]])
    with pytest.raises(CompanyConfigError, match="no active agent for call type 'complaint'"):
        await run(data, precheck_answer("complaint"))


async def test_company_name_reaches_the_precheck():
    _, provider = await run(company_settings(company_name="Rezona"), precheck_answer(), COM, PK)
    assert "customer service call of Rezona" in provider.requests[0].system


async def test_an_agent_sees_only_the_data_of_its_tools():
    _, provider = await run(with_agent("product_knowledge", tools=["get_product"]), precheck_answer(), COM, PK)

    prompt = request_for(provider, "product_knowledge").prompt
    assert '"tool": "get_product"' in prompt
    assert '"tool": "get_availability"' not in prompt
    assert '"tool": "get_procedure"' not in prompt
    assert "## Company data" not in request_for(provider, "communication").prompt


async def test_a_tool_gives_company_data_to_an_agent_that_does_not_require_it():
    _, provider = await run(with_agent("communication", tools=["get_procedure"]), precheck_answer(), COM, PK)
    assert '"tool": "get_procedure"' in request_for(provider, "communication").prompt


async def test_without_tools_product_knowledge_is_not_scored():
    result, provider = await run(with_agent("product_knowledge", tools=[]), precheck_answer(), COM)
    assert [c["score"] for c in result["agents"][1]["criteria"]] == [None, None]
    assert len(provider.requests) == 3


async def test_a_company_without_tool_addresses_gets_no_sample_products():
    """Communication needs no company data, so the call is still evaluated."""
    data = company_settings()
    data["agents"] = data["agents"][:1]
    no_products = json.dumps({**json.loads(precheck_answer()), "products": []})

    result, provider = await run(data, no_products, COM, tools=())

    assert result["overall_score"] == 100.0
    assert "DLX-FLEX" not in provider.requests[0].system
    item = provider.requests[0].json_schema["properties"]["products"]["items"]["properties"]
    assert item["product_id"] == {"type": "null"}  # an empty list of choices is not a valid schema


async def test_the_time_a_company_api_may_take_is_a_setting():
    release = threading.Event()

    def slow(path, headers):
        release.wait(5)
        return sample_ota_api(path, headers)

    try:
        with pytest.raises(RuntimeError, match="company API unavailable: TimeoutError"):
            await asyncio.wait_for(run(company_settings(), precheck_answer(), api=slow, tool_timeout_s=0.05), 3)
    finally:
        release.set()


ALL_AGENTS = {
    "communication": "COM1", "product_knowledge": "PK1", "sales": "SAL1", "procedure": "PRC1", "problem_resolution": "RES1",
}


def five_agents(**changes):
    """Every agent of the SoW with one criterion. `changes`: settings of an agent by its key."""
    base = company_settings()["agents"][0]
    return company_settings(agents=[{
        **base, "key": key, "title": key, "prompt": f"PROMPT {key}", "tools": [],
        "criteria": [{**base["criteria"][0], "criterion_id": criterion, "mandatory": False}],
        **changes.get(key, {}),
    } for key, criterion in ALL_AGENTS.items()])


async def test_every_selected_agent_gives_a_result():
    answers = [answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items()]

    result, provider = await run(five_agents(), precheck_answer(), *answers)

    assert [agent["agent"] for agent in result["agents"]] == list(ALL_AGENTS)
    assert all(c["score"] == 5 for agent in result["agents"] for c in agent["criteria"])
    assert all(f"PROMPT {key}" in request_for(provider, key).system for key in ALL_AGENTS)


async def test_an_agent_the_company_left_out_for_the_call_type_is_not_asked():
    answers = [answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items() if key != "sales"]

    result, provider = await run(
        five_agents(sales={"call_types": ["booking"]}), precheck_answer("cancellation"), *answers
    )

    assert "sales" not in [agent["agent"] for agent in result["agents"]]
    assert len(provider.requests) == 6


@pytest.mark.parametrize("failure", ["not json", LLMPermanentError("refused")])
async def test_one_failing_agent_does_not_lose_the_others(failure, caplog):
    answers = [answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items() if key != "sales"]

    result, _ = await run(five_agents(), precheck_answer(), *answers, fail={"sales": failure})

    scores = {agent["agent"]: agent["criteria"][0]["score"] for agent in result["agents"]}
    assert scores == {**dict.fromkeys(ALL_AGENTS, 5), "sales": None}
    assert result["overall_score"] == 100.0
    assert result["review_required"] is True
    assert result["failed_agents"] == ["sales"]
    assert "agent=sales" in caplog.text and "correlation_id=corr-1" in caplog.text


async def test_no_result_at_all_is_an_error_not_an_empty_scorecard():
    with pytest.raises(RuntimeError, match="no agent gave a result"):
        await run(five_agents(), precheck_answer(), fail={key: "not json" for key in ALL_AGENTS})


CUSTOMER_ERROR = {"description": "Müşteri giriş tarihini yanlış söyledi.", "evidence_segment_ids": ["S2"]}


async def test_a_customer_error_is_explained_and_does_not_lower_the_score():
    lowered = json.loads(answer("procedure", PRC1=1))
    lowered["criteria"][0]["customer_error_only"] = True
    answers = {key: answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items()}
    answers["procedure"] = json.dumps(lowered)

    result, provider = await run(
        five_agents(), precheck_answer(customer_errors=[CUSTOMER_ERROR]), *answers.values()
    )

    assert result["overall_score"] == 100.0
    assert result["customer_errors"] == [CUSTOMER_ERROR]
    [criterion] = next(a for a in result["agents"] if a["agent"] == "procedure")["criteria"]
    assert (criterion["score"], criterion["customer_error_only"], criterion["reason"]) == (None, True, "Neden")
    for request in provider.requests[1:]:
        assert "## Customer errors" in request.prompt and CUSTOMER_ERROR["description"] in request.prompt


async def test_without_a_customer_error_the_agents_get_no_such_section():
    result, provider = await run(company_settings(), precheck_answer(), COM, PK)
    assert result["customer_errors"] == []
    assert "## Customer errors" not in request_for(provider, "communication").prompt


async def test_the_procedure_agent_is_not_scored_without_the_steps_of_the_company():
    """An agent that needs company data waits for its own kind: prices do not help this one."""
    needs_steps = {"procedure": {"requires_company_data": True, "tools": ["get_product", "get_procedure"]}}
    answers = [answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items()]
    without_procedure = [item for item in answers if json.loads(item)["agent"] != "procedure"]

    scored, _ = await run(five_agents(**needs_steps), precheck_answer(), *answers)
    result, provider = await run(five_agents(**needs_steps), precheck_answer(), *without_procedure, tools=("get_product",))

    assert next(a for a in scored["agents"] if a["agent"] == "procedure")["criteria"][0]["score"] == 5
    assert next(a for a in result["agents"] if a["agent"] == "procedure")["criteria"][0]["score"] is None
    assert len(provider.requests) == 6


async def test_the_facilities_reach_only_the_agent_that_has_the_hotel_tool():
    settings = with_agent("product_knowledge", tools=["get_product", "get_hotel"])
    _, provider = await run(settings, precheck_answer(), COM, PK, tools=("get_product", "get_hotel"))
    prompt = request_for(provider, "product_knowledge").prompt
    assert '"tool": "get_hotel"' in prompt and "Açık havuz" in prompt

    _, provider = await run(with_agent("product_knowledge", tools=["get_product"]), precheck_answer(), COM, PK)
    assert "get_hotel" not in request_for(provider, "product_knowledge").prompt


async def test_an_evaluation_with_every_agent_names_no_failed_agent():
    result, _ = await run(
        five_agents(), precheck_answer(), *(answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items())
    )

    assert result["failed_agents"] == []


async def test_specialist_agents_run_together():
    answers = [answer(key, **{criterion: 5}) for key, criterion in ALL_AGENTS.items()]
    _, provider = await run(five_agents(), precheck_answer(), *answers, delay_s=0.05)
    assert provider.max_active >= 2


async def test_final_check_can_change_one_criterion_without_rewriting_the_rest():
    revised = json.dumps({
        "agent": "final_check",
        "agents": [{
            "agent": "communication",
            "criteria": [
                {"criterion_id": "COM1", "score": 2, "reason": "Selamlama eksik.", "evidence_segment_ids": ["S1"], "customer_error_only": False},
            ],
        }],
    })
    result, _ = await run(company_settings(), precheck_answer(), COM, PK, final=revised)
    scores = {
        criterion["criterion_id"]: criterion["score"]
        for agent in result["agents"] if agent["agent"] == "communication"
        for criterion in agent["criteria"]
    }
    assert scores == {"COM1": 2, "COM2": 5, "COM3": 5}
    assert result["failed_agents"] == []
    assert result["agent_traces"][-1]["changed_agents"] == ["communication"]


async def test_final_check_can_change_a_specialist_score():
    revised = json.dumps({
        "agent": "final_check",
        "agents": [{
            "agent": "communication",
            "criteria": [
                {"criterion_id": "COM1", "score": 2, "reason": "Selamlama eksik.", "evidence_segment_ids": ["S1"], "customer_error_only": False},
                {"criterion_id": "COM2", "score": 5, "reason": "Neden", "evidence_segment_ids": ["S1"], "customer_error_only": False},
                {"criterion_id": "COM3", "score": 5, "reason": "Neden", "evidence_segment_ids": ["S1"], "customer_error_only": False},
            ],
        }],
    })
    result, provider = await run(company_settings(), precheck_answer(), COM, PK, final=revised)
    greeting = next(c for a in result["agents"] if a["agent"] == "communication" for c in a["criteria"] if c["criterion_id"] == "COM1")
    assert greeting["score"] == 2
    assert greeting["reason"] == "Selamlama eksik."
    assert result["agent_traces"][-1]["agent"] == "final_check"
    assert result["agent_traces"][-1]["changed_agents"] == ["communication"]
    final_request = request_for(provider, "final_check")
    assert "Specialist findings" in final_request.prompt
    assert "COM1" in final_request.system
    assert "## Evaluation rules" in final_request.system
