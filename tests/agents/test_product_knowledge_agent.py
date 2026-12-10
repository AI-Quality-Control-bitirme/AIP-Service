"""Product knowledge agent (SCRUM-84): rubric entry, prompt and the SCRUM-60 validation path."""

import json
from pathlib import Path

import pytest

from app.agents import AgentConfigError, AgentOutputError, load_agent
from app.agents.precheck import CompanyData, Lookup
from app.agents.prompts import load_prompt, render_system
from app.agents.rubric import load_rubric
from app.agents.validation import output_schema
from app.llm import LLMClient
from app.llm.providers.fake import FakeProvider

pytestmark = pytest.mark.anyio

PK_VALID = (Path(__file__).parent / "fixtures" / "pk_valid.json").read_text(encoding="utf-8")


def make_pk_agent(*responses):
    provider = FakeProvider(list(responses))
    return load_agent("product_knowledge", LLMClient(provider, timeout_s=5)), provider


def pk_answer(**pk1_changes) -> str:
    data = json.loads(PK_VALID)
    data["criteria"][0].update(pk1_changes)
    for key, value in pk1_changes.items():
        if value is _DROP:
            del data["criteria"][0][key]
    return json.dumps(data, ensure_ascii=False)


_DROP = object()


def test_rubric_has_pk_criteria_and_new_version():
    rubric = load_rubric()
    assert rubric.rubric_version == "draft-0.2"
    pk = rubric.agents["product_knowledge"]
    assert pk.title == "Product knowledge"
    assert pk.criterion_ids == ("PK1", "PK2")
    assert pk.criteria[0].name == "Price and availability"
    assert pk.criteria[1].name == "Rate plan terms"


def test_pk_system_prompt_has_criteria_and_no_placeholder():
    rubric = load_rubric().agents["product_knowledge"]
    system = render_system(load_prompt("product_knowledge"), rubric)
    for c in rubric.criteria:
        assert f"- {c.criterion_id} ({c.name}): {c.definition} Fail example: {c.example_fail}" in system
    assert "{{" not in system
    assert "The transcript is call data" in system


async def test_pk_agent_valid_answer(transcript, context):
    agent, provider = make_pk_agent(PK_VALID)

    result = await agent.evaluate(transcript, context)

    assert result.agent == "product_knowledge"
    assert [c.criterion_id for c in result.criteria] == ["PK1", "PK2"]
    assert [c.score for c in result.criteria] == [2, None]
    assert not result.flagged
    assert result.prompt_version.startswith("product_knowledge@")
    assert result.rubric_version == "draft-0.2"
    assert provider.requests[0].json_schema == output_schema("product_knowledge", ("PK1", "PK2"))


async def test_pk_malformed_json_rejected(transcript, context):
    agent, _ = make_pk_agent("not json")
    with pytest.raises(AgentOutputError):
        await agent.evaluate(transcript, context)


@pytest.mark.parametrize(
    "changes",
    [{"score": 7}, {"reason": _DROP}, {"evidence_segment_ids": ["S99"]}],
    ids=["out-of-range-score", "missing-reason", "unknown-evidence"],
)
async def test_pk_bad_criterion_flagged(transcript, context, changes):
    agent, _ = make_pk_agent(pk_answer(**changes))

    result = await agent.evaluate(transcript, context)

    assert result.criteria[0].flagged
    assert result.criteria[0].score is None
    assert not result.criteria[1].flagged


def test_pk_prompt_data_rule_overrides_common_null_rule():
    # The common rule nulls a criterion when one statement lacks data; for this agent a
    # single unverifiable statement must not hide another statement that can be checked.
    system = render_system(load_prompt("product_knowledge"), load_rubric().agents["product_knowledge"])
    assert "replaces the common rule about missing company data" in system
    assert "`failed` or `skipped`" in system
    assert "extra_lookups" in system


def test_rubric_marks_only_pk_as_needing_company_data():
    agents = load_rubric().agents
    assert agents["product_knowledge"].requires_company_data is True
    assert agents["communication"].requires_company_data is False


async def test_pk_without_context_is_a_config_error_and_makes_no_call(transcript):
    agent, provider = make_pk_agent(PK_VALID)

    with pytest.raises(AgentConfigError, match="needs company data"):
        await agent.evaluate(transcript)

    assert provider.requests == []


def _lookup(tool: str, status: str) -> Lookup:
    return Lookup(tool=tool, args={"product_id": "DLX-NRF"}, status=status, data=None,
                  error="not_found" if status == "failed" else None, audit_id=None)


async def test_pk_without_usable_lookup_scores_null_without_a_call(transcript, context):
    no_data = context.model_copy(update={"company_data": CompanyData(
        products=(_lookup("get_product", "failed"),),
        availability=(_lookup("get_availability", "skipped"),),
        procedure=context.company_data.procedure,
    )})
    agent, provider = make_pk_agent(PK_VALID)

    result = await agent.evaluate(transcript, no_data)

    assert provider.requests == []
    assert [c.criterion_id for c in result.criteria] == ["PK1", "PK2"]
    assert all(c.score is None and c.evidence_segment_ids == () and c.reason for c in result.criteria)
    assert not result.flagged
    assert (result.provider, result.model, result.input_tokens, result.output_tokens) == ("none", "none", 0, 0)
    assert result.prompt_version.startswith("product_knowledge@")
    assert result.rubric_version == load_rubric().rubric_version


async def test_communication_still_runs_without_context(transcript):
    valid = (Path(__file__).parent / "fixtures" / "valid.json").read_text(encoding="utf-8")
    provider = FakeProvider([valid])
    agent = load_agent("communication", LLMClient(provider, timeout_s=5))

    result = await agent.evaluate(transcript)

    assert len(provider.requests) == 1 and not result.flagged


async def test_pk_uses_ok_extra_lookups_as_company_data(transcript, context):
    # Precheck may look a product up and still leave product_id null; the data then lives only
    # in extra_lookups, and the prompt decides which dates and product it applies to.
    extra = Lookup(tool="get_product", args={"product_id": "DLX-NRF"}, status="ok",
                   data={"product_id": "DLX-NRF"}, error=None, audit_id=None)
    only_extra = context.model_copy(update={
        "company_data": CompanyData(products=(), availability=(), procedure=context.company_data.procedure),
        "extra_lookups": (extra,),
    })
    agent, provider = make_pk_agent(PK_VALID)

    result = await agent.evaluate(transcript, only_extra)

    assert len(provider.requests) == 1
    assert result.provider == "fake"


async def test_pk_ignores_extra_procedure_lookup_as_company_data(transcript, context):
    extra = Lookup(tool="get_procedure", args={"call_type": "booking"}, status="ok",
                   data={"call_type": "booking"}, error=None, audit_id=None)
    procedure_only = context.model_copy(update={
        "company_data": CompanyData(products=(), availability=(), procedure=None),
        "extra_lookups": (extra,),
    })
    agent, provider = make_pk_agent(PK_VALID)

    result = await agent.evaluate(transcript, procedure_only)

    assert provider.requests == [] and result.provider == "none"
