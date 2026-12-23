import json
import logging
from pathlib import Path

import pytest

from app.agents import AgentConfigError, AgentOutputError, SpecialistAgent
from app.agents.prompts import format_context, format_transcript
from app.agents.validation import output_schema
from app.llm import LLMClient, LLMPermanentError, ProviderOutput
from app.llm.providers.fake import FakeProvider
from tests.support import load_agent, load_prompt, load_rubric

pytestmark = pytest.mark.anyio

VALID = (Path(__file__).parent / "fixtures" / "valid.json").read_text(encoding="utf-8")


def make_agent(*responses):
    provider = FakeProvider(list(responses))
    return load_agent("communication", LLMClient(provider, timeout_s=5)), provider


def with_unknown_evidence() -> str:
    data = json.loads(VALID)
    data["criteria"][0]["evidence_segment_ids"] = ["S99"]
    return json.dumps(data, ensure_ascii=False)


async def test_evaluate_returns_validated_result_with_versions(transcript):
    agent, _ = make_agent(ProviderOutput(text=VALID, model="fake-model-1", input_tokens=120, output_tokens=40))

    result = await agent.evaluate(transcript)

    assert result.agent == "communication"
    assert [c.criterion_id for c in result.criteria] == ["COM1", "COM2", "COM3"]
    assert [c.score for c in result.criteria] == [5, 4, None]
    assert result.rubric_version == "draft-0.3"
    assert result.prompt_version.startswith("communication@")
    assert (result.provider, result.model) == ("fake", "fake-model-1")
    assert (result.input_tokens, result.output_tokens) == (120, 40)
    assert result.raw_text == VALID
    assert not result.flagged


async def test_request_carries_system_transcript_and_schema(transcript):
    agent, provider = make_agent(VALID)

    await agent.evaluate(transcript)

    (request,) = provider.requests
    assert "- COM1 (Greeting)" in request.system
    assert "[S1] (representative)" not in request.system
    assert request.prompt == format_transcript(transcript)
    assert request.json_schema == output_schema("communication", ("COM1", "COM2", "COM3"))


async def test_flagged_criterion_is_reported(transcript):
    agent, _ = make_agent(with_unknown_evidence())

    result = await agent.evaluate(transcript)

    assert result.flagged
    assert result.flagged_criteria == ("COM1",)


async def test_rejected_output_raises_and_logs_warning(transcript, caplog):
    agent, _ = make_agent("not json")
    caplog.set_level(logging.INFO, logger="app.agents")

    with pytest.raises(AgentOutputError, match="malformed JSON"):
        await agent.evaluate(transcript)

    records = [r for r in caplog.records if r.name == "app.agents"]
    assert [r.levelno for r in records] == [logging.WARNING]
    assert "agent=communication" in records[0].getMessage()
    assert "Selin" not in caplog.text


async def test_success_log_has_no_transcript_or_reason_text(transcript, caplog):
    agent, _ = make_agent(with_unknown_evidence())
    caplog.set_level(logging.INFO, logger="app.agents")

    await agent.evaluate(transcript)

    records = [r for r in caplog.records if r.name == "app.agents"]
    assert [r.getMessage() for r in records] == [
        "agent evaluation agent=communication provider=fake model=fake-model criteria=3 flagged=1"
    ]
    assert "Selin" not in caplog.text and "selamladı" not in caplog.text


async def test_llm_errors_propagate(transcript):
    agent, _ = make_agent(LLMPermanentError("bad request"))

    with pytest.raises(LLMPermanentError):
        await agent.evaluate(transcript)


async def test_unknown_agent_key_is_a_config_error():
    with pytest.raises(AgentConfigError, match="rubric has no agent 'sales'"):
        SpecialistAgent("sales", load_rubric(), load_prompt("communication"), LLMClient(FakeProvider(), timeout_s=5))


async def test_context_goes_to_user_prompt_only(transcript, context):
    agent, provider = make_agent(VALID, VALID)

    plain = await agent.evaluate(transcript)
    with_ctx = await agent.evaluate(transcript, context)

    first, second = provider.requests
    assert first.prompt == format_transcript(transcript)
    assert second.prompt == format_context(context) + "\n\n## Transcript\n" + format_transcript(transcript)
    assert first.system == second.system
    assert plain.prompt_version == with_ctx.prompt_version


async def test_context_not_logged(transcript, context, caplog):
    agent, _ = make_agent(VALID)
    caplog.set_level(logging.DEBUG)

    await agent.evaluate(transcript, context)

    assert "Deniz Manzaral" not in caplog.text and "3230" not in caplog.text and "iadesiz" not in caplog.text


async def test_rejection_log_has_no_model_text(transcript, caplog):
    data = json.loads(VALID)
    data["criteria"].append({"criterion_id": "Selin 0532", "score": 1, "reason": "r", "evidence_segment_ids": ["S1"]})
    agent, _ = make_agent(json.dumps(data, ensure_ascii=False))
    caplog.set_level(logging.DEBUG)

    with pytest.raises(AgentOutputError):
        await agent.evaluate(transcript)

    assert "Selin" not in caplog.text and "0532" not in caplog.text


async def test_subclass_with_one_argument_build_prompt_still_works_without_context(transcript):
    # The SCRUM-60 README told subclasses to override build_prompt(transcript).
    class OneArgAgent(SpecialistAgent):
        def build_prompt(self, transcript):
            return "custom " + format_transcript(transcript)

    agent, provider = make_agent(VALID)
    custom = OneArgAgent(agent.agent, load_rubric(), load_prompt("communication"), agent._llm)

    await custom.evaluate(transcript)

    assert provider.requests[0].prompt.startswith("custom ")
