import pytest

from app.llm import (
    AssistantMessage,
    LLMClient,
    LLMTransientError,
    ProviderOutput,
    ToolCall,
    ToolResultMessage,
    ToolSpec,
)
from app.llm.providers.fake import FakeProvider

pytestmark = pytest.mark.anyio


class NoSleep:
    async def __call__(self, seconds: float) -> None:
        pass


def make_client(fake: FakeProvider) -> LLMClient:
    return LLMClient(fake, timeout_s=5, sleep=NoSleep())


def tool_output(*calls: ToolCall, state=None) -> ProviderOutput:
    return ProviderOutput(
        text="", model="fake-model", input_tokens=3, output_tokens=2, tool_calls=calls, provider_state=state
    )


CALL = ToolCall(name="get_product", args={"product_id": "DLX-NRF"})
SPEC = ToolSpec(name="get_product", description="Get a product.", parameters={"type": "object"})


async def test_converse_passes_messages_and_tools():
    fake = FakeProvider(["done"])
    messages = (
        AssistantMessage(tool_calls=(CALL,)),
        ToolResultMessage(call_id=None, name="get_product", response={"ok": True}),
    )

    await make_client(fake).converse("sys", "prompt", messages=messages, tools=[SPEC], allow_tool_calls=False)

    request = fake.requests[0]
    assert request.messages == messages
    assert request.tools == (SPEC,)
    assert request.allow_tool_calls is False
    assert (request.system, request.prompt) == ("sys", "prompt")


async def test_tool_call_response_with_empty_text():
    fake = FakeProvider([tool_output(CALL)])

    response = await make_client(fake).converse("sys", "prompt", tools=[SPEC])

    assert response.text == ""
    assert response.tool_calls == (CALL,)


async def test_retry_resends_same_request():
    fake = FakeProvider([LLMTransientError("503"), tool_output(CALL)])

    response = await make_client(fake).converse("sys", "prompt", tools=[SPEC])

    assert response.retries == 1
    assert len(fake.requests) == 2
    assert fake.requests[0] == fake.requests[1]


async def test_generate_unchanged():
    fake = FakeProvider(["hello"])

    response = await make_client(fake).generate("sys", "prompt")

    assert response.text == "hello"
    assert response.tool_calls == ()
    assert response.provider_state is None
    request = fake.requests[0]
    assert (request.messages, request.tools, request.allow_tool_calls) == ((), (), True)


async def test_log_counts_tool_calls_without_args(caplog):
    caplog.set_level("DEBUG")
    fake = FakeProvider([tool_output(CALL, CALL)])

    await make_client(fake).converse("secret system", "secret prompt", tools=[SPEC])

    assert "tool_calls=2" in caplog.text
    assert "DLX-NRF" not in caplog.text
    assert "secret" not in caplog.text


async def test_provider_state_kept_by_reference_and_round_trips():
    class Opaque:
        pass

    state = Opaque()
    fake = FakeProvider([tool_output(CALL, state=state)])

    response = await make_client(fake).converse("sys", "prompt")
    message = response.as_message()

    assert response.provider_state is state
    assert isinstance(message, AssistantMessage)
    assert message.provider_state is state
    assert message.tool_calls == (CALL,)
    assert message.text == ""


def test_message_roles_stay_apart():
    assistant = AssistantMessage(text="x")
    result = ToolResultMessage(call_id="1", name="t", response={})
    assert assistant.role == "assistant"
    assert result.role == "tool"
