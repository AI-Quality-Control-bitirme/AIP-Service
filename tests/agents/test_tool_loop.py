import pytest

from app.agents.tool_loop import MAX_CALLS_PER_ROUND, run_tool_loop
from app.llm.client import LLMClient
from app.llm.errors import LLMPermanentError
from app.llm.providers.fake import FakeProvider
from app.llm.types import ProviderOutput, ToolCall, ToolResultMessage
from app.tools.specs import TOOL_DEFS
from app.tools.executor import ToolExecutor
from app.tools.ota_data import load_fixture

pytestmark = pytest.mark.anyio

SCHEMA = {"type": "object"}


def calls_output(*calls: ToolCall, input_tokens: int = 0, output_tokens: int = 0) -> ProviderOutput:
    return ProviderOutput(
        model="fake-model", input_tokens=input_tokens, output_tokens=output_tokens, tool_calls=tuple(calls)
    )


def product_call(index: int = 0) -> ToolCall:
    return ToolCall(id=f"c{index}", name="get_product", args={"product_id": "DLX-NRF"})


def make(responses, **executor_kwargs):
    provider = FakeProvider(responses)
    llm = LLMClient(provider, timeout_s=5, max_retries=0)
    executor = ToolExecutor(load_fixture(), evaluation_id="ev-1", **executor_kwargs)
    return provider, llm, executor


async def run(llm, executor, **kwargs):
    return await run_tool_loop(llm, executor, caller="test", system="sys", prompt="p", json_schema=SCHEMA, **kwargs)


async def test_no_tool_calls_single_request():
    provider, llm, executor = make(["final"])
    result = await run(llm, executor)
    assert result.text == "final"
    assert result.rounds == 1
    assert len(provider.requests) == 1
    assert result.records == ()


async def test_one_tool_round_then_answer():
    provider, llm, executor = make([calls_output(product_call()), "done"])
    result = await run(llm, executor)
    assert result.text == "done"
    assert result.rounds == 2
    assert len(result.records) == 1
    messages = provider.requests[1].messages
    results = [m for m in messages if isinstance(m, ToolResultMessage)]
    assert len(results) == 1
    assert results[0].response["ok"] is True
    assert results[0].call_id == "c0"
    assert results[0].name == "get_product"


async def test_invalid_call_returned_as_error_and_loop_continues():
    bad = ToolCall(id="x", name="book_room", args={})
    provider, llm, executor = make([calls_output(bad), "final"])
    result = await run(llm, executor)
    assert result.text == "final"
    results = [m for m in provider.requests[1].messages if isinstance(m, ToolResultMessage)]
    assert results[0].response["ok"] is False
    assert result.records[0].error_code == "unknown_tool"


async def test_round_limit_forces_final_without_tools():
    provider, llm, executor = make([calls_output(product_call())] * 3 + ["forced"])
    result = await run(llm, executor)
    assert result.text == "forced"
    assert result.rounds == 4
    assert len(provider.requests) == 4
    assert provider.requests[3].allow_tool_calls is False
    assert provider.requests[3].json_schema == SCHEMA


async def test_final_round_ignores_tool_calls():
    provider, llm, executor = make([calls_output(product_call())] * 4)
    result = await run(llm, executor)
    assert result.text == ""
    assert result.rounds == 4
    assert len(result.records) == 3


async def test_per_round_cap():
    calls = [product_call(i) for i in range(10)]
    provider, llm, executor = make([calls_output(*calls), "done"])
    result = await run(llm, executor)
    assert [r.ok for r in result.records].count(True) == MAX_CALLS_PER_ROUND == 8
    assert [r.error_code for r in result.records].count("over_round_cap") == 2
    results = [m for m in provider.requests[1].messages if isinstance(m, ToolResultMessage)]
    assert len(results) == 10
    assert [m.call_id for m in results] == [f"c{i}" for i in range(10)]


async def test_call_without_id_passes_through():
    call = ToolCall(id=None, name="get_product", args={"product_id": "DLX-NRF"})
    provider, llm, executor = make([calls_output(call), "done"])
    await run(llm, executor)
    results = [m for m in provider.requests[1].messages if isinstance(m, ToolResultMessage)]
    assert results[0].call_id is None


async def test_zero_rounds_no_tools_declared():
    provider, llm, executor = make(["final"])
    result = await run(llm, executor, max_tool_rounds=0)
    assert result.rounds == 1
    request = provider.requests[0]
    assert request.tools == ()
    assert request.allow_tool_calls is False
    assert request.json_schema == SCHEMA


async def test_schema_absent_in_tool_rounds_by_default():
    provider, llm, executor = make([calls_output(product_call()), "done"])
    await run(llm, executor, max_tool_rounds=1)
    assert provider.requests[0].json_schema is None
    assert len(provider.requests[0].tools) == len(TOOL_DEFS)
    assert provider.requests[0].allow_tool_calls is True
    assert provider.requests[1].json_schema == SCHEMA


async def test_schema_in_tool_rounds_when_asked():
    provider, llm, executor = make([calls_output(product_call()), "done"])
    await run(llm, executor, schema_in_tool_rounds=True)
    assert provider.requests[0].json_schema == SCHEMA


async def test_records_only_from_this_run():
    provider, llm, executor = make([calls_output(product_call()), "a", calls_output(product_call()), "b"])
    await run(llm, executor)
    second = await run(llm, executor)
    assert len(second.records) == 1
    assert len(executor.records) == 2


async def test_usage_summed():
    ticks = iter([10.0, 20.0])
    responses = [
        calls_output(product_call(), input_tokens=100, output_tokens=10),
        ProviderOutput(text="done", model="fake-model", input_tokens=50, output_tokens=5),
    ]
    provider, llm, executor = make(responses)
    result = await run(llm, executor, clock=lambda: next(ticks))
    usage = result.usage
    assert usage.requests == 2
    assert usage.input_tokens == 150
    assert usage.output_tokens == 15
    assert usage.provider == "fake"
    assert usage.model == "fake-model"
    assert usage.retries == 0
    assert usage.wall_s == 10.0
    assert usage.wall_s >= usage.llm_latency_s


@pytest.mark.parametrize("bad", [-1, 4])
async def test_invalid_max_rounds(bad):
    provider, llm, executor = make(["x"])
    with pytest.raises(ValueError):
        await run(llm, executor, max_tool_rounds=bad)
    assert provider.requests == []


async def test_llm_error_after_a_paid_round_carries_its_usage():
    # A later round failing must not hide the tokens the earlier rounds already cost (AC14).
    responses = [calls_output(product_call(), input_tokens=100, output_tokens=10), LLMPermanentError("boom")]
    provider, llm, executor = make(responses)

    with pytest.raises(LLMPermanentError) as caught:
        await run(llm, executor)

    usage = caught.value.usage
    assert (usage.requests, usage.input_tokens, usage.output_tokens) == (1, 100, 10)
    assert usage.provider == "fake" and usage.model == "fake-model"


async def test_llm_error_on_first_round_has_no_usage():
    provider, llm, executor = make([LLMPermanentError("boom")])

    with pytest.raises(LLMPermanentError) as caught:
        await run(llm, executor)

    assert getattr(caught.value, "usage", None) is None
