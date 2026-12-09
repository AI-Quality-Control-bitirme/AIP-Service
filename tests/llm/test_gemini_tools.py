"""Gemini adapter tests for tool calls and conversation messages. The SDK client is stubbed."""

import pytest
from google.genai import types

from app.llm import LLMPermanentError, LLMRequest
from app.llm.types import AssistantMessage, ToolCall, ToolResultMessage, ToolSpec
from tests.llm.gemini_stub import make_provider

pytestmark = pytest.mark.anyio

TOOLS = tuple(
    ToolSpec(
        name=name,
        description=f"{name} tool",
        parameters={"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]},
    )
    for name in ("get_product", "get_availability", "get_procedure")
)


def response_with(parts: list[types.Part]) -> types.GenerateContentResponse:
    content = types.Content(role="model", parts=parts)
    return types.GenerateContentResponse(candidates=[types.Candidate(content=content, finish_reason="STOP")])


def call_part(name: str = "get_product", args: dict | None = None, id: str | None = "call-1") -> types.Part:
    return types.Part(function_call=types.FunctionCall(id=id, name=name, args=args or {"x": "1"}))


def request(**kwargs) -> LLMRequest:
    return LLMRequest(system="SYSTEM", prompt="PROMPT", **kwargs)


async def test_tools_declared_and_afc_disabled():
    provider, stub = make_provider(response_with([types.Part(text="ok")]))

    await provider.generate(request(tools=TOOLS))

    config = stub.kwargs["config"]
    assert len(config.tools) == 1
    declarations = config.tools[0].function_declarations
    assert [d.name for d in declarations] == ["get_product", "get_availability", "get_procedure"]
    assert [d.parameters_json_schema for d in declarations] == [t.parameters for t in TOOLS]
    assert [d.description for d in declarations] == [t.description for t in TOOLS]
    assert config.automatic_function_calling.disable is True
    assert config.tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.AUTO


async def test_tool_calls_not_allowed_sets_mode_none():
    provider, stub = make_provider(response_with([types.Part(text="ok")]))

    await provider.generate(request(tools=TOOLS, allow_tool_calls=False))

    assert stub.kwargs["config"].tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.NONE


async def test_no_tools_leaves_tool_config_unset():
    provider, stub = make_provider(response_with([types.Part(text="ok")]))

    await provider.generate(request())

    config = stub.kwargs["config"]
    assert config.tools is None
    assert config.automatic_function_calling is None
    assert config.tool_config is None


async def test_function_call_response_parsed():
    response = response_with([call_part("get_product", {"x": "a"}, "c1")])
    provider, _ = make_provider(response)

    output = await provider.generate(request(tools=TOOLS))

    assert output.text == ""
    assert output.tool_calls == (ToolCall(id="c1", name="get_product", args={"x": "a"}),)
    assert output.provider_state is response.candidates[0].content


async def test_function_call_without_id_or_args():
    provider, _ = make_provider(
        response_with([types.Part(function_call=types.FunctionCall(name="get_product"))])
    )

    output = await provider.generate(request(tools=TOOLS))

    assert output.tool_calls == (ToolCall(id=None, name="get_product", args={}),)


async def test_thought_parts_excluded_from_text():
    provider, _ = make_provider(
        response_with([types.Part(text="thinking...", thought=True), types.Part(text="answer")])
    )

    output = await provider.generate(request())

    assert output.text == "answer"


async def test_no_text_no_calls_is_permanent_error():
    provider, _ = make_provider(response_with([types.Part(text="only thoughts", thought=True)]))

    with pytest.raises(LLMPermanentError, match="no text"):
        await provider.generate(request(tools=TOOLS))


async def test_history_replays_content_and_results():
    model_content = types.Content(role="model", parts=[call_part("get_product", id="c1"), call_part(id="c2")])
    messages = (
        AssistantMessage(tool_calls=(ToolCall(id="c1", name="get_product", args={}),), provider_state=model_content),
        ToolResultMessage(call_id="c1", name="get_product", response={"name": "Deluxe"}),
        ToolResultMessage(call_id="c2", name="get_product", response={"name": "Suite"}),
    )
    provider, stub = make_provider(response_with([types.Part(text="done")]))

    await provider.generate(request(tools=TOOLS, messages=messages))

    contents = stub.kwargs["contents"]
    assert len(contents) == 3
    assert contents[0] == types.Content(role="user", parts=[types.Part.from_text(text="PROMPT")])
    assert contents[1] is model_content
    assert contents[2].role == "user"
    responses = [p.function_response for p in contents[2].parts]
    assert [(r.id, r.name, r.response) for r in responses] == [
        ("c1", "get_product", {"name": "Deluxe"}),
        ("c2", "get_product", {"name": "Suite"}),
    ]


async def test_results_without_ids_keep_order():
    messages = (
        AssistantMessage(provider_state=types.Content(role="model", parts=[call_part(id=None)])),
        ToolResultMessage(call_id=None, name="get_product", response={"n": 1}),
        ToolResultMessage(call_id=None, name="get_availability", response={"n": 2}),
    )
    provider, stub = make_provider(response_with([types.Part(text="done")]))

    await provider.generate(request(tools=TOOLS, messages=messages))

    parts = stub.kwargs["contents"][2].parts
    assert [(p.function_response.id, p.function_response.name) for p in parts] == [
        (None, "get_product"),
        (None, "get_availability"),
    ]


async def test_results_in_separate_rounds_make_separate_contents():
    messages = (
        AssistantMessage(provider_state=types.Content(role="model", parts=[call_part()])),
        ToolResultMessage(call_id="c1", name="get_product", response={}),
        AssistantMessage(provider_state=types.Content(role="model", parts=[call_part(id="c2")])),
        ToolResultMessage(call_id="c2", name="get_product", response={}),
    )
    provider, stub = make_provider(response_with([types.Part(text="done")]))

    await provider.generate(request(tools=TOOLS, messages=messages))

    assert [c.role for c in stub.kwargs["contents"]] == ["user", "model", "user", "model", "user"]


async def test_assistant_without_state_rebuilt_from_calls():
    messages = (
        AssistantMessage(text="let me check", tool_calls=(ToolCall(id="c1", name="get_product", args={"x": "a"}),)),
        ToolResultMessage(call_id="c1", name="get_product", response={"ok": True}),
    )
    provider, stub = make_provider(response_with([types.Part(text="done")]))

    await provider.generate(request(tools=TOOLS, messages=messages))

    rebuilt = stub.kwargs["contents"][1]
    assert rebuilt.role == "model"
    assert rebuilt.parts[0].text == "let me check"
    assert rebuilt.parts[1].function_call == types.FunctionCall(id="c1", name="get_product", args={"x": "a"})
    assert len(rebuilt.parts) == 2


async def test_schema_and_tools_both_set_when_given():
    schema = {"type": "object"}
    provider, stub = make_provider(response_with([types.Part(text="{}")]))

    await provider.generate(request(tools=TOOLS, json_schema=schema))

    config = stub.kwargs["config"]
    assert config.response_json_schema == schema
    assert config.response_mime_type == "application/json"
    assert len(config.tools[0].function_declarations) == 3


async def test_same_tool_twice_without_ids_keeps_order_and_names():
    messages = (
        AssistantMessage(provider_state=types.Content(role="model", parts=[call_part(id=None), call_part(id=None)])),
        ToolResultMessage(call_id=None, name="get_product", response={"n": 1}),
        ToolResultMessage(call_id=None, name="get_product", response={"n": 2}),
    )
    provider, stub = make_provider(response_with([types.Part(text="done")]))

    await provider.generate(request(tools=TOOLS, messages=messages))

    parts = stub.kwargs["contents"][2].parts
    assert [(p.function_response.name, p.function_response.response) for p in parts] == [
        ("get_product", {"n": 1}),
        ("get_product", {"n": 2}),
    ]
